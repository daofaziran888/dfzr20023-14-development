"""巡塘异常集中派修领域服务。

业务约束：
- 派修以「原巡塘异常项」为单位，维修以设备/工单为单位，两者不可互相覆盖。
- 同一原异常已有在途工单时拒绝重复派单；不同异常即使指向同一设备也可以各自派单。
- 派修批次以 dispatch_key 幂等：断线重试返回第一次的结果。
- 同一工单只允许一张有效领工许可；同一设备的同一隔离部位只能签认一次。
- 跳闸与接线盒进水分别提交完工回执，巡塘复核按异常逐项，回执不能跨异常复用。
"""
from __future__ import annotations

from datetime import datetime
import json
import re
from typing import Any

from app.store import store

TERMINAL_ORDER_STATUS = {"已复核", "已关闭", "已取消"}
OPEN_ANOMALY_STATUS = {"待派修", "待隔离", "待领工", "维修中", "待复核"}
ISOLATION_KEYWORDS = ("进水", "受潮", "渗水", "漏水", "接线盒")
ISOLATION_POINT = "接线盒"

PHENOMENON_SPLIT = re.compile(r"[；;、\n]+")
DEVICE_PATTERN = re.compile(
    r"(增氧机|投饵机|水泵|发电机|水下摄像头|水质监测探头|设备)?\s*(E\d+)",
    re.IGNORECASE,
)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _find(rows: list[dict[str, Any]], entry_id: int) -> dict[str, Any] | None:
    return next((row for row in rows if int(row.get("id", 0)) == int(entry_id)), None)


def _seq(rows: list[dict[str, Any]], prefix: str, date: str) -> str:
    """按前缀 + 日期生成递增业务单号。"""
    pattern = re.compile(rf"{re.escape(prefix)}-{re.escape(date)}-(\d+)")
    numbers = [
        int(match.group(1))
        for row in rows
        for key in ("派修单号", "工单号", "许可号", "隔离号", "回执编号", "待办号")
        if (match := pattern.search(str(row.get(key, ""))))
    ]
    return f"{prefix}-{date}-{max(numbers, default=0) + 1:03d}"


def _date_of(record: dict[str, Any] | None) -> str:
    date = str((record or {}).get("巡塘日期") or (record or {}).get("日期") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        date = _today()
    return date.replace("-", "")


def _business_date(record: dict[str, Any] | None) -> str:
    """业务单号里的日期段：YYYYMMDD。"""
    return _date_of(record)


def _classify(phenomenon: str) -> tuple[str, bool]:
    text = phenomenon or ""
    if any(word in text for word in ISOLATION_KEYWORDS):
        return "进水", True
    if any(word in text for word in ("跳闸", "断电", "停机", "停机")):
        return "跳闸", False
    if any(word in text for word in ("低压", "欠压", "电压低")):
        return "低压", False
    if "异响" in text:
        return "异响", False
    return "其他", False


def _device_of(phenomenon: str, fallback_name: str = "") -> tuple[str, str]:
    match = DEVICE_PATTERN.search(phenomenon or "")
    if not match:
        # 识别不到设备编号时不臆造编号；派修前要求巡塘员补充，避免把不同设备混成一单。
        return "", fallback_name or "未识别设备"
    code = match.group(2).upper()
    label = match.group(1) or ""
    name = f"{label}{code}" if label else f"{code}"
    if not label and fallback_name:
        name = fallback_name
    return code, name


def _normalize_ids(values: Any) -> list[int]:
    if values is None or values == "":
        return []
    if isinstance(values, (int, str)):
        values = [values]
    result: list[int] = []
    for value in values:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _isolation_required(anomaly: dict[str, Any]) -> bool:
    text = f"{anomaly.get('异常现象', '')}{anomaly.get('异常类别', '')}"
    return any(word in text for word in ISOLATION_KEYWORDS)


def _anomaly_label(anomaly: dict[str, Any]) -> str:
    return f"{anomaly.get('设备名称') or anomaly.get('设备编号') or ''}{anomaly.get('异常现象') or ''}"


def _crew_rows(snapshot: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    return snapshot.get("crew", [])


def _resolve_crew(
    snapshot: dict[str, list[dict[str, Any]]],
    name: str,
    device: str = "",
) -> tuple[dict[str, Any] | None, str]:
    crews = _crew_rows(snapshot)
    name = (name or "").strip()
    if name:
        found = next(
            (
                row for row in crews
                if name == str(row.get("班组名称", ""))
                or name == str(row.get("负责人", ""))
                or name in str(row.get("班组名称", ""))
            ),
            None,
        )
        return found, "" if found else f"未找到施工班组「{name}」"
    if device:
        found = next((row for row in crews if device == str(row.get("负责设备", ""))), None)
        if found:
            return found, ""
    return (crews[0] if crews else None), "" if crews else "没有可用施工班组"


def _crew_ready(
    crew: dict[str, Any] | None,
    *,
    on_site: bool | None = None,
    qualified: bool | None = None,
    need_isolation: bool = False,
) -> tuple[bool, str]:
    """核验班组是否到场且具备资格。未知班组按显式调用参数放行。"""
    if crew is None:
        if on_site is False:
            return False, "施工班组未到场，不能签领"
        if qualified is False:
            return False, "施工班组不具备该项作业资格"
        return True, ""
    arrived = crew.get("已到场") if on_site is None else on_site
    if not arrived:
        return False, f"班组「{crew.get('班组名称')}」尚未到场，不能签领"
    if need_isolation:
        has_qualification = (
            bool(crew.get("具备隔离资格"))
            or "隔离" in str(crew.get("资质", ""))
        ) if qualified is None else qualified
        if not has_qualification:
            return False, f"班组「{crew.get('班组名称')}」不具备安全隔离资格"
    elif qualified is not None and not qualified:
        return False, f"班组「{crew.get('班组名称')}」不具备该项作业资格"
    return True, ""


def _open_work_order(
    snapshot: dict[str, list[dict[str, Any]]],
    anomaly: dict[str, Any],
) -> dict[str, Any] | None:
    order_no = str(anomaly.get("工单号") or "").strip()
    if order_no:
        found = next(
            (row for row in snapshot["work_order"] if row.get("工单号") == order_no),
            None,
        )
        if found:
            return found
    source_id = int(anomaly.get("id", 0))
    return next(
        (
            row for row in snapshot["work_order"]
            if int(row.get("异常来源", -1)) == source_id
            and str(row.get("工单状态", "")) not in TERMINAL_ORDER_STATUS
        ),
        None,
    )


def _related_order(
    work_orders: list[dict[str, Any]],
    anomaly: dict[str, Any],
) -> dict[str, Any] | None:
    """返回该异常项对应的工单（含已复核工单，用于页面展示）。"""
    order_no = str(anomaly.get("工单号") or "").strip()
    if order_no:
        found = next((row for row in work_orders if row.get("工单号") == order_no), None)
        if found:
            return found
    source_id = int(anomaly.get("id", 0) or 0)
    if source_id:
        return next(
            (row for row in work_orders if int(row.get("异常来源", -1)) == source_id),
            None,
        )
    return None


def _in_flight_message(anomaly: dict[str, Any], order: dict[str, Any] | None) -> str:
    order_no = (order or {}).get("工单号") or anomaly.get("工单号") or ""
    status = (order or {}).get("工单状态") or anomaly.get("派修状态") or "在途"
    return f"原异常已有在途维修工单 {order_no}（{status}），不能重复派单"


def _derive_anomalies(patrol: dict[str, Any]) -> list[dict[str, Any]]:
    """按「；」等分隔符把巡塘记录的异常现象拆成可派修项（未落库时用于展示）。"""
    text = str(patrol.get("异常现象") or "").strip()
    if not text or text in ("无异常", "无", "—"):
        return []
    parts = [part.strip() for part in PHENOMENON_SPLIT.split(text) if part.strip()]
    derived: list[dict[str, Any]] = []
    for index, part in enumerate(parts, start=1):
        device, name = _device_of(part)
        category, isolation = _classify(part)
        derived.append({
            "id": None,
            "巡塘记录ID": patrol.get("id"),
            "来源异常序号": index,
            "巡塘日期": patrol.get("巡塘日期"),
            "巡塘区域": patrol.get("巡塘区域"),
            "设备编号": device,
            "设备名称": name,
            "异常现象": part,
            "异常类别": category,
            "巡塘员": patrol.get("巡塘员"),
            "派修单号": "",
            "工单号": "",
            "派修状态": "待派修",
            "复核状态": "待复核",
            "复核记录": "",
            "要求隔离": isolation,
            "备注": "",
            "dispatch_count": 0,
            "last_dispatch_key": "",
            "created_at": "",
        })
    return derived


def _ensure_anomalies(
    snapshot: dict[str, list[dict[str, Any]]],
    patrol: dict[str, Any],
) -> list[dict[str, Any]]:
    """确保巡塘记录的异常项已经拆分入库，返回本记录的全部异常项。"""
    anomaly_rows = snapshot["patrol_anomaly"]
    existing = [
        row for row in anomaly_rows
        if int(row.get("巡塘记录ID", 0)) == int(patrol.get("id", 0))
    ]
    if existing:
        return existing

    text = str(patrol.get("异常现象") or "").strip()
    if not text or text in ("无异常", "无", "—"):
        return []
    created: list[dict[str, Any]] = []
    known_devices = {
        str(row.get("设备编号")): str(row.get("设备名称"))
        for row in anomaly_rows
        if row.get("设备编号") and row.get("设备名称")
    }
    for index, part in enumerate(
        [item.strip() for item in PHENOMENON_SPLIT.split(text) if item.strip()], start=1
    ):
        device, name = _device_of(part)
        if device and device in known_devices:
            name = known_devices[device]
        category, isolation = _classify(part)
        row = {
            "id": _next_id(anomaly_rows),
            "status": "待派修",
            "pending": True,
            "abnormal": True,
            "巡塘记录ID": patrol.get("id"),
            "来源异常序号": index,
            "巡塘日期": patrol.get("巡塘日期"),
            "巡塘区域": patrol.get("巡塘区域"),
            "设备编号": device,
            "设备名称": name,
            "异常现象": part,
            "异常类别": category,
            "巡塘员": patrol.get("巡塘员"),
            "派修单号": "",
            "工单号": "",
            "派修状态": "待派修",
            "复核状态": "待复核",
            "复核记录": "",
            "复核人": "",
            "复核时间": "",
            "要求隔离": isolation,
            "备注": "",
            "dispatch_count": 0,
            "last_dispatch_key": "",
            "created_at": _now(),
        }
        anomaly_rows.append(row)
        created.append(row)
    return created


def _dispatch_one(
    snapshot: dict[str, list[dict[str, Any]]],
    patrol: dict[str, Any],
    anomaly: dict[str, Any],
    *,
    operator: str,
    crew_name: str,
) -> dict[str, Any]:
    """为单条异常生成巡塘维修派单、设备工单与维修待办。"""
    if not str(anomaly.get("设备编号") or "").strip():
        return {
            "ok": False,
            "anomaly_id": anomaly.get("id"),
            "device": "",
            "phenomenon": anomaly.get("异常现象"),
            "reason": "未识别设备编号，无法按设备办理维修工单",
            "message": "未识别设备编号，无法派修",
        }
    order = _open_work_order(snapshot, anomaly)
    if order is not None or anomaly.get("工单号") or anomaly.get("派修单号"):
        order_no = (order or {}).get("工单号") or anomaly.get("工单号") or anomaly.get("派修单号")
        status = (order or {}).get("工单状态") or anomaly.get("派修状态") or "在途"
        return {
            "ok": False,
            "anomaly_id": anomaly.get("id"),
            "device": anomaly.get("设备编号"),
            "phenomenon": anomaly.get("异常现象"),
            "reason": f"原异常已有在途维修工单 {order_no}（{status}），不能重复派单",
            "message": f"原异常已有在途维修 {order_no}，不能重复派单",
            "work_order_no": order_no,
        }

    date = _date_of(patrol)
    dispatch_no = _seq(snapshot["work_order"], "XD", date)
    category = anomaly.get("异常类别") or _classify(str(anomaly.get("异常现象", "")))[0]
    needs_isolation = _isolation_required(anomaly)
    device = str(anomaly.get("设备编号") or "")
    device_label = str(anomaly.get("设备名称") or device or "未识别设备")

    existing_device_orders = [
        row for row in snapshot["work_order"]
        if str(row.get("设备编号", "")) == device and device
    ]
    work_order_no = (
        f"WO-{_business_date(patrol)}-{device}" if not existing_device_orders
        else f"WO-{_business_date(patrol)}-{device}-{len(existing_device_orders) + 1}"
    )
    while any(row.get("工单号") == work_order_no for row in snapshot["work_order"]):
        work_order_no += "-2"

    initial_status = "待隔离" if needs_isolation else "待领工"
    order_row = {
        "id": _next_id(snapshot["work_order"]),
        "status": "待领工",
        "pending": True,
        "abnormal": True,
        "工单号": work_order_no,
        "设备编号": device,
        "设备名称": device_label,
        "维修项目": category,
        "异常类别": category,
        "派修单号": dispatch_no,
        "异常来源": anomaly.get("id"),
        "异常来源描述": (
            f"patrol-{patrol.get('id')}-anomaly-{anomaly.get('来源异常序号', anomaly.get('id'))}"
        ),
        "施工班组": crew_name or "",
        "当前领工": "",
        "工单状态": initial_status,
        "已到场": False,
        "安全隔离完成": False,
        "要求隔离": needs_isolation,
        "隔离部位": ISOLATION_POINT if needs_isolation else "",
        "完工回执": "",
        "回执编号": "",
        "维修人员": "",
        "完工时间": "",
        "备注": "由巡塘异常集中派修生成",
        "created_at": _now(),
    }
    snapshot["work_order"].append(order_row)

    anomaly["派修单号"] = dispatch_no
    anomaly["工单号"] = work_order_no
    anomaly["派修状态"] = initial_status
    anomaly["status"] = "已派修"
    anomaly["pending"] = True
    anomaly["dispatch_count"] = int(anomaly.get("dispatch_count", 0)) + 1
    anomaly["last_dispatch_key"] = ""

    todo_no = f"MT-{_business_date(patrol)}-{device or 'NA'}-{dispatch_no.rsplit('-', 1)[-1]}"
    snapshot["maint_todo"].append({
        "id": _next_id(snapshot["maint_todo"]),
        "status": "待领工",
        "pending": True,
        "abnormal": True,
        "待办号": todo_no,
        "设备编号": device,
        "设备名称": device_label,
        "事项": f"{category}维修",
        "关联工单": work_order_no,
        "关联异常": anomaly.get("id"),
        "来源": "巡塘派修",
        "派修单号": dispatch_no,
        "责任班组": crew_name or "",
        "待办状态": initial_status,
        "结果": "",
        "同步时间": _now(),
    })

    if needs_isolation:
        message = (
            f"已生成巡塘维修派单 {dispatch_no}（工单 {work_order_no}，"
            f"{device_label}{category}）；接线盒进水须先完成安全隔离再领工"
        )
    else:
        message = f"已生成巡塘维修派单 {dispatch_no}（工单 {work_order_no}，{device_label}{category}）"
    return {
        "ok": True,
        "anomaly_id": anomaly.get("id"),
        "anomaly_no": anomaly.get("来源异常序号"),
        "device": device,
        "device_name": device_label,
        "phenomenon": anomaly.get("异常现象"),
        "work_order_no": work_order_no,
        "dispatch_no": dispatch_no,
        "status": initial_status,
        "requires_isolation": needs_isolation,
        "maint_todo_no": todo_no,
        "message": message,
    }


class PatrolDispatchService:
    """巡塘集中派修、领工许可、安全隔离、完工回执与逐项复核。"""

    MODULES = (
        "patrol",
        "patrol_anomaly",
        "work_order",
        "work_permit",
        "maint_todo",
        "dispatch_batch",
        "crew",
        "equipment_isolation",
        "completion_receipt",
    )

    # ---------- 查询 ----------

    def dispatchable(self, patrol_id: int | None = None, date: str | None = None) -> dict[str, Any]:
        patrols = store.rows("patrol")
        anomalies = store.rows("patrol_anomaly")
        work_orders = store.rows("work_order")
        selected = [
            patrol for patrol in patrols
            if (patrol_id is None or int(patrol.get("id", 0)) == int(patrol_id))
            and (not date or str(patrol.get("巡塘日期", "")) == date)
        ]
        selected.sort(key=lambda row: str(row.get("巡塘日期", "")), reverse=True)

        groups: list[dict[str, Any]] = []
        flat: list[dict[str, Any]] = []
        for patrol in selected:
            rows = [
                row for row in anomalies
                if int(row.get("巡塘记录ID", 0)) == int(patrol.get("id", 0))
            ]
            if not rows:
                rows = _derive_anomalies(patrol)
            items: list[dict[str, Any]] = []
            for anomaly in rows:
                order = _related_order(work_orders, anomaly)
                in_flight = (
                    order is not None
                    and str(order.get("工单状态", "")) not in TERMINAL_ORDER_STATUS
                )
                known_device = bool(str(anomaly.get("设备编号") or "").strip())
                item = {
                    **anomaly,
                    "work_order_no": (order or {}).get("工单号") or anomaly.get("工单号") or "",
                    "in_flight": in_flight,
                    "can_dispatch": not in_flight and (known_device or anomaly.get("id") is not None),
                    "in_flight_order": (order or {}).get("工单号") or "",
                    "in_flight_status": (order or {}).get("工单状态") or "",
                    "requires_isolation": anomaly.get("要求隔离", _isolation_required(anomaly)),
                    "recheck_ready": bool(
                        in_flight is False
                        and str(anomaly.get("复核状态")) != "已复核"
                        and (order or {}).get("完工回执")
                    ),
                }
                if in_flight:
                    item["blocked_reason"] = _in_flight_message(anomaly, order)
                elif str(anomaly.get("复核状态")) == "已复核":
                    item["blocked_reason"] = "本项已复核"
                elif not known_device:
                    item["blocked_reason"] = "未识别设备编号，请在巡塘记录中补充后再派修"
                else:
                    item["blocked_reason"] = ""
                items.append(item)
                flat.append(item)
            pending = [
                item for item in items
                if item["can_dispatch"] and item.get("派修状态") == "待派修"
            ]
            groups.append({
                "patrol_id": patrol.get("id"),
                "巡塘记录ID": patrol.get("id"),
                "巡塘日期": patrol.get("巡塘日期"),
                "巡塘区域": patrol.get("巡塘区域"),
                "巡塘员": patrol.get("巡塘员"),
                "status": patrol.get("status"),
                "anomalies": items,
                "dispatchable_ids": [item["id"] for item in pending if item["id"] is not None],
                "dispatchable_count": len(pending),
                "total": len(items),
            })
        return {
            "ok": True,
            "groups": groups,
            "records": groups,
            "items": flat,
            "total": len(flat),
            "dispatchable_count": sum(group["dispatchable_count"] for group in groups),
        }

    # ---------- 集中派修 ----------

    def batch_dispatch(
        self,
        *,
        patrol_id: int | None = None,
        anomaly_ids: Any = None,
        dispatch_key: str = "",
        operator: str = "",
        crew: str = "",
        remark: str = "",
    ) -> dict[str, Any]:
        key = (dispatch_key or "").strip()
        if key:
            for row in store.rows("dispatch_batch"):
                if row.get("dispatch_key") == key:
                    result = _copy(row.get("result") or {})
                    result["replayed"] = True
                    result["dispatch_key"] = key
                    result["message"] = f"派修重试命中原批次 {key}：{result.get('message', '')}"
                    return result

        modules = self.MODULES
        with store.edit_many(*modules) as snapshot:
            batches = snapshot["dispatch_batch"]
            if key:
                existing = next(
                    (row for row in batches if row.get("dispatch_key") == key), None
                )
                if existing is not None:
                    result = _copy(existing.get("result") or {})
                    result["replayed"] = True
                    result["dispatch_key"] = key
                    return result

            patrol = None
            if patrol_id is not None:
                patrol = _find(snapshot["patrol"], patrol_id)
            if patrol is None and anomaly_ids:
                first_id = _normalize_ids(anomaly_ids)[0] if _normalize_ids(anomaly_ids) else 0
                anomaly = _find(snapshot["patrol_anomaly"], first_id)
                if anomaly is not None:
                    patrol = _find(snapshot["patrol"], int(anomaly.get("巡塘记录ID", 0)))

            if patrol is None:
                return {
                    "ok": False,
                    "message": "未找到可派修的巡塘记录，请提供巡塘记录ID或异常项",
                    "dispatch_key": key,
                    "items": [],
                    "results": [],
                    "success_count": 0,
                    "failed_count": 0,
                    "partial": False,
                }

            anomalies = _ensure_anomalies(snapshot, patrol)
            requested = _normalize_ids(anomaly_ids)
            if requested:
                selected = []
                missing = []
                for anomaly_id in requested:
                    row = _find(anomalies, anomaly_id)
                    if row is None:
                        missing.append(anomaly_id)
                    else:
                        selected.append(row)
            else:
                selected = [
                    row for row in anomalies
                    if str(row.get("派修状态")) == "待派修" and not row.get("工单号")
                ]
                missing = []

            items: list[dict[str, Any]] = []
            for anomaly_id in missing:
                items.append({
                    "ok": False,
                    "anomaly_id": anomaly_id,
                    "message": f"异常项 {anomaly_id} 不属于巡塘记录 {patrol.get('id')}",
                })
            for anomaly in selected:
                items.append(
                    _dispatch_one(
                        snapshot, patrol, anomaly,
                        operator=operator, crew_name=crew,
                    )
                )

            success_count = sum(1 for item in items if item.get("ok"))
            failed_count = len(items) - success_count
            if not items:
                message = "没有可派修的异常项"
            elif success_count and failed_count:
                message = f"集中派修完成：成功 {success_count} 项，失败 {failed_count} 项"
            elif success_count:
                message = f"集中派修完成：{success_count} 项已全部生成巡塘维修派单"
            else:
                message = f"集中派修未生成派单：{failed_count} 项被拒绝"

            batch_key = key or f"BATCH-{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
            result = {
                "ok": success_count > 0,
                "message": message,
                "dispatch_key": batch_key,
                "patrol_id": patrol.get("id"),
                "巡塘记录ID": patrol.get("id"),
                "items": items,
                "results": items,
                "success_count": success_count,
                "failed_count": failed_count,
                "partial": bool(success_count and failed_count),
                "all_dispatched": bool(items) and failed_count == 0,
                "operator": operator,
                "crew": crew,
                "remark": remark,
                "created_at": _now(),
                "replayed": False,
            }
            batches.append({
                "id": _next_id(batches),
                "status": "已确认",
                "pending": False,
                "abnormal": failed_count > 0,
                "dispatch_key": batch_key,
                "巡塘记录ID": patrol.get("id"),
                "anomaly_ids": [item.get("anomaly_id") for item in items],
                "操作人": operator,
                "班组": crew,
                "success_count": success_count,
                "failed_count": failed_count,
                "result": result,
                "created_at": result["created_at"],
            })
            for item in items:
                if item.get("ok"):
                    anomaly = _find(anomalies, item.get("anomaly_id"))
                    if anomaly is not None:
                        anomaly["last_dispatch_key"] = batch_key
            return result

    def dispatch_anomaly(
        self,
        anomaly_id: int,
        *,
        dispatch_key: str = "",
        operator: str = "",
        crew: str = "",
    ) -> dict[str, Any]:
        anomaly = store.find("patrol_anomaly", anomaly_id)
        if anomaly is None:
            return {"ok": False, "message": f"异常项 {anomaly_id} 不存在", "items": [], "results": []}
        return self.batch_dispatch(
            patrol_id=int(anomaly.get("巡塘记录ID", 0)),
            anomaly_ids=[anomaly_id],
            dispatch_key=dispatch_key,
            operator=operator,
            crew=crew,
        )

    # ---------- 领工许可 ----------

    def claim(
        self,
        work_order_id: int,
        *,
        crew: str = "",
        person: str = "",
        on_site: bool | None = None,
        qualified: bool | None = None,
        request_key: str = "",
        isolate: bool = False,
        isolation_person: str = "",
    ) -> dict[str, Any]:
        with store.edit_many(
            "work_order", "work_permit", "patrol_anomaly", "crew",
            "equipment_isolation", "maint_todo",
        ) as snapshot:
            order = _find(snapshot["work_order"], work_order_id)
            if order is None:
                return {"ok": False, "message": f"维修工单 {work_order_id} 不存在"}
            order_status = str(order.get("工单状态", ""))
            if order_status in TERMINAL_ORDER_STATUS or order_status == "已完工":
                return {"ok": False, "message": f"工单 {order.get('工单号')} 已{order_status}，不能再领工"}

            # 同一工单只允许一张有效许可；同班组重复提交按幂等返回原许可。
            valid = next(
                (
                    row for row in snapshot["work_permit"]
                    if row.get("工单号") == order.get("工单号")
                    and str(row.get("领工状态")) == "有效"
                ),
                None,
            )
            if valid is not None:
                same_request = bool(request_key) and request_key == valid.get("request_key")
                same_crew = (
                    (crew.strip() and crew.strip() in (str(valid.get("施工班组", "")), str(valid.get("领工人", ""))))
                    or (not crew.strip())
                )
                if same_request or same_crew:
                    order["当前领工"] = valid.get("施工班组")
                    return {
                        "ok": True,
                        "message": f"工单 {order.get('工单号')} 已有有效领工许可 {valid.get('许可号')}，保留原结果",
                        "permit": _copy(valid),
                        "replayed": True,
                    }
                return {
                    "ok": False,
                    "message": (
                        f"工单 {order.get('工单号')} 已由「{valid.get('施工班组')}」领取领工许可 "
                        f"{valid.get('许可号')}，同一工单不能各发一份许可"
                    ),
                    "permit": _copy(valid),
                }

            device = str(order.get("设备编号") or "")
            resolved, error = _resolve_crew(snapshot, crew, device)
            if error:
                return {"ok": False, "message": error}

            if order.get("要求隔离") and not order.get("安全隔离完成"):
                if isolate:
                    isolation = self._sign_isolation_locked(
                        snapshot, order,
                        crew_name=crew or (resolved or {}).get("班组名称", ""),
                        person=isolation_person or person,
                        on_site=on_site,
                        qualified=qualified,
                    )
                    if not isolation.get("ok"):
                        return isolation
                else:
                    return {
                        "ok": False,
                        "message": (
                            f"{order.get('设备名称')}的{order.get('维修项目')}须先完成{order.get('隔离部位') or ISOLATION_POINT}"
                            "安全隔离，再领取领工许可"
                        ),
                        "requires_isolation": True,
                    }

            ready, reason = _crew_ready(
                resolved,
                on_site=on_site,
                qualified=qualified,
                need_isolation=bool(order.get("要求隔离")),
            )
            if not ready:
                return {"ok": False, "message": reason}

            crew_name = (resolved or {}).get("班组名称") or crew or "临时班组"
            crew_person = person or (resolved or {}).get("负责人", "")
            date = _date_of({"巡塘日期": order.get("created_at", "")[:10]})
            permit = {
                "id": _next_id(snapshot["work_permit"]),
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "许可号": _seq(snapshot["work_permit"], "WP", date),
                "工单号": order.get("工单号"),
                "设备编号": device,
                "维修项目": order.get("维修项目"),
                "施工班组": crew_name,
                "领工人": crew_person,
                "领工状态": "有效",
                "隔离类型": str(order.get("隔离部位") or "") if order.get("要求隔离") else "",
                "备注": "由巡塘维修派单办理领工",
                "request_key": request_key,
                "created_at": _now(),
            }
            snapshot["work_permit"].append(permit)

            order["当前领工"] = crew_name
            order["施工班组"] = crew_name
            order["维修人员"] = crew_person
            order["已到场"] = True
            order["工单状态"] = "维修中"

            anomaly = _find(snapshot["patrol_anomaly"], int(order.get("异常来源", 0)))
            if anomaly is not None:
                anomaly["派修状态"] = "维修中"
            self._sync_todo(snapshot, order, 待办状态="处理中", 责任班组=crew_name)

            return {
                "ok": True,
                "message": f"工单 {order.get('工单号')} 已发领工许可 {permit['许可号']}，领工班组「{crew_name}」",
                "permit": _copy(permit),
                "work_order": _copy(order),
                "replayed": False,
            }

    # ---------- 安全隔离 ----------

    def sign_isolation(
        self,
        work_order_id: int,
        *,
        crew: str = "",
        person: str = "",
        point: str = "",
        on_site: bool | None = None,
        qualified: bool | None = None,
    ) -> dict[str, Any]:
        with store.edit_many(
            "work_order", "equipment_isolation", "patrol_anomaly",
            "crew", "maint_todo",
        ) as snapshot:
            order = _find(snapshot["work_order"], work_order_id)
            if order is None:
                return {"ok": False, "message": f"维修工单 {work_order_id} 不存在"}
            return self._sign_isolation_locked(
                snapshot, order,
                crew_name=crew,
                person=person,
                point=point,
                on_site=on_site,
                qualified=qualified,
            )

    def _sign_isolation_locked(
        self,
        snapshot: dict[str, list[dict[str, Any]]],
        order: dict[str, Any],
        *,
        crew_name: str = "",
        person: str = "",
        point: str = "",
        on_site: bool | None = None,
        qualified: bool | None = None,
    ) -> dict[str, Any]:
        if not order.get("要求隔离"):
            return {
                "ok": False,
                "message": f"工单 {order.get('工单号')} 无需安全隔离",
                "requires_isolation": False,
            }
        device = str(order.get("设备编号") or "")
        isolation_point = point or str(order.get("隔离部位") or ISOLATION_POINT)

        existing = next(
            (
                row for row in snapshot["equipment_isolation"]
                if row.get("设备编号") == device
                and str(row.get("隔离部位") or ISOLATION_POINT) == isolation_point
                and str(row.get("隔离状态")) == "已隔离"
            ),
            None,
        )
        if existing is not None:
            return {
                "ok": False,
                "message": (
                    f"{device}的{isolation_point}安全隔离已由「{existing.get('施工班组')}」"
                    f"（{existing.get('签认人')}）签认 {existing.get('隔离号')}，不能重复签认"
                ),
                "isolation": _copy(existing),
                "duplicate": True,
            }

        resolved, error = _resolve_crew(snapshot, crew_name, device)
        if error:
            return {"ok": False, "message": error}
        ready, reason = _crew_ready(
            resolved, on_site=on_site, qualified=qualified, need_isolation=True
        )
        if not ready:
            return {"ok": False, "message": reason}

        crew_label = (resolved or {}).get("班组名称") or crew_name or "临时班组"
        signer = person or (resolved or {}).get("负责人", "")
        date = _date_of({"巡塘日期": order.get("created_at", "")[:10]})
        isolation = {
            "id": _next_id(snapshot["equipment_isolation"]),
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "隔离号": _seq(snapshot["equipment_isolation"], "IS", date),
            "工单号": order.get("工单号"),
            "设备编号": device,
            "隔离部位": isolation_point,
            "施工班组": crew_label,
            "签认人": signer,
            "隔离状态": "已隔离",
            "关联异常": order.get("异常来源"),
            "备注": f"{device}{isolation_point}安全隔离，按设备唯一签认",
            "created_at": _now(),
        }
        snapshot["equipment_isolation"].append(isolation)

        for row in snapshot["work_order"]:
            if str(row.get("设备编号", "")) == device and row.get("要求隔离"):
                row["安全隔离完成"] = True
                if str(row.get("工单状态")) == "待隔离":
                    row["工单状态"] = "待领工"
                anomaly = _find(snapshot["patrol_anomaly"], int(row.get("异常来源", 0)))
                if anomaly is not None and str(anomaly.get("派修状态")) == "待隔离":
                    anomaly["派修状态"] = "待领工"
                self._sync_todo(snapshot, row, 待办状态="待领工")

        return {
            "ok": True,
            "message": f"{device}{isolation_point}安全隔离已由「{crew_label}」（{signer}）签认 {isolation['隔离号']}",
            "isolation": _copy(isolation),
        }

    # ---------- 完工回执 ----------

    def complete(
        self,
        work_order_id: int,
        *,
        receipt_no: str = "",
        person: str = "",
        crew: str = "",
        request_key: str = "",
    ) -> dict[str, Any]:
        with store.edit_many(
            "work_order", "completion_receipt", "patrol_anomaly",
            "work_permit", "maint_todo",
        ) as snapshot:
            order = _find(snapshot["work_order"], work_order_id)
            if order is None:
                return {"ok": False, "message": f"维修工单 {work_order_id} 不存在"}
            status = str(order.get("工单状态", ""))
            if status in TERMINAL_ORDER_STATUS:
                return {"ok": False, "message": f"工单 {order.get('工单号')} 已{status}，不能重复提交回执"}

            existing_receipt = next(
                (
                    row for row in snapshot["completion_receipt"]
                    if row.get("工单号") == order.get("工单号")
                    and str(row.get("回执状态")) == "已回执"
                ),
                None,
            )
            if existing_receipt is not None:
                if (receipt_no and receipt_no == existing_receipt.get("回执编号")) or request_key and request_key == existing_receipt.get("request_key"):
                    return {
                        "ok": True,
                        "message": f"工单 {order.get('工单号')} 已提交完工回执 {existing_receipt.get('回执编号')}，保留原结果",
                        "receipt": _copy(existing_receipt),
                        "replayed": True,
                    }
                return {
                    "ok": False,
                    "message": f"工单 {order.get('工单号')} 已提交完工回执 {existing_receipt.get('回执编号')}，不能重复提交",
                    "receipt": _copy(existing_receipt),
                }

            permit = next(
                (
                    row for row in snapshot["work_permit"]
                    if row.get("工单号") == order.get("工单号")
                    and str(row.get("领工状态")) == "有效"
                ),
                None,
            )
            if permit is None or str(order.get("工单状态")) in ("待隔离", "待领工"):
                return {
                    "ok": False,
                    "message": f"工单 {order.get('工单号')} 尚未领工开工，不能提交完工回执",
                }
            if order.get("要求隔离") and not order.get("安全隔离完成"):
                return {
                    "ok": False,
                    "message": f"工单 {order.get('工单号')} 的{order.get('隔离部位') or ISOLATION_POINT}安全隔离尚未完成，不能提交完工回执",
                    "requires_isolation": True,
                }

            date = _date_of({"巡塘日期": order.get("created_at", "")[:10]})
            receipt_no = receipt_no or _seq(snapshot["completion_receipt"], "HG", date)
            receipt = {
                "id": _next_id(snapshot["completion_receipt"]),
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "回执编号": receipt_no,
                "工单号": order.get("工单号"),
                "设备编号": order.get("设备编号"),
                "设备名称": order.get("设备名称"),
                "维修项目": order.get("维修项目"),
                "异常来源": order.get("异常来源"),
                "施工班组": crew or order.get("当前领工") or order.get("施工班组"),
                "维修人员": person or order.get("维修人员"),
                "回执状态": "已回执",
                "完工时间": _now(),
                "request_key": request_key,
                "created_at": _now(),
            }
            snapshot["completion_receipt"].append(receipt)

            order["完工回执"] = receipt_no
            order["回执编号"] = receipt_no
            order["维修人员"] = receipt["维修人员"]
            order["完工时间"] = receipt["完工时间"]
            order["工单状态"] = "已完工"
            order["pending"] = False

            anomaly = _find(snapshot["patrol_anomaly"], int(order.get("异常来源", 0)))
            if anomaly is not None:
                anomaly["派修状态"] = "待复核"
                anomaly["复核状态"] = "待复核"
            self._sync_todo(snapshot, order, 待办状态="待复核", 结果=receipt_no)

            return {
                "ok": True,
                "message": (
                    f"工单 {order.get('工单号')} 已提交完工回执 {receipt_no}（{order.get('设备名称')}"
                    f"{order.get('维修项目')}），巡塘按异常项另行复核"
                ),
                "receipt": _copy(receipt),
                "work_order": _copy(order),
                "replayed": False,
            }

    # ---------- 巡塘逐项复核 ----------

    def recheck(
        self,
        anomaly_id: int,
        *,
        record: str = "",
        operator: str = "",
        result: str = "",
    ) -> dict[str, Any]:
        with store.edit_many(
            "patrol_anomaly", "work_order", "completion_receipt", "maint_todo",
        ) as snapshot:
            anomaly = _find(snapshot["patrol_anomaly"], anomaly_id)
            if anomaly is None:
                return {"ok": False, "message": f"巡塘异常项 {anomaly_id} 不存在"}

            if str(anomaly.get("复核状态")) == "已复核":
                return {
                    "ok": True,
                    "message": f"异常项 {anomaly_id} 已复核，保留原复核记录",
                    "anomaly": _copy(anomaly),
                    "replayed": True,
                }

            order = _related_order(snapshot["work_order"], anomaly)
            if order is None:
                return {
                    "ok": False,
                    "message": f"异常项 {anomaly_id} 尚未派修或工单不存在，不能复核",
                }

            receipt = next(
                (
                    row for row in snapshot["completion_receipt"]
                    if row.get("工单号") == order.get("工单号")
                    and str(row.get("回执状态")) == "已回执"
                ),
                None,
            )
            if receipt is None or not order.get("完工回执"):
                return {
                    "ok": False,
                    "message": (
                        f"异常项 {anomaly_id} 尚无独立完工回执，不能复核；"
                        "同一设备其他维修项目的回执不能用于结掉本项"
                    ),
                    "work_order_no": order.get("工单号"),
                }

            record = (record or "").strip()
            if not record:
                return {
                    "ok": False,
                    "message": "请填写独立核实记录后再复核",
                    "work_order_no": order.get("工单号"),
                }
            if record in ("跳闸已修复", "已修复", "正常") and "进水" in str(anomaly.get("异常现象")):
                return {
                    "ok": False,
                    "message": (
                        f"核实记录与异常项不匹配：{anomaly.get('异常现象')}须核实接线盒进水处置，"
                        "不能用跳闸维修的回执或描述结掉本项"
                    ),
                    "work_order_no": order.get("工单号"),
                }

            anomaly["复核状态"] = "已复核"
            anomaly["复核记录"] = record
            anomaly["复核结果"] = result or "正常"
            anomaly["复核人"] = operator
            anomaly["复核时间"] = _now()
            anomaly["派修状态"] = "已复核"
            anomaly["status"] = "已复核"
            anomaly["pending"] = False

            order["工单状态"] = "已复核"
            order["pending"] = False
            self._sync_todo(
                snapshot, order,
                待办状态="已完成",
                结果=f"{order.get('完工回执')} / 复核：{record}",
            )

            return {
                "ok": True,
                "message": (
                    f"异常项 {anomaly_id}（{anomaly.get('设备名称')}{anomaly.get('异常现象')}）"
                    f"已凭工单 {order.get('工单号')} 的完工回执 {order.get('完工回执')} 独立复核"
                ),
                "anomaly": _copy(anomaly),
                "work_order": _copy(order),
                "receipt": _copy(receipt),
                "replayed": False,
            }

    # ---------- 维修页说明 ----------

    def maintenance_brief(self, work_order_id: int | None = None, device: str = "") -> dict[str, Any]:
        work_orders = store.rows("work_order")
        if work_order_id is not None:
            order = _find(work_orders, work_order_id)
            if order is None:
                return {"ok": False, "message": f"维修工单 {work_order_id} 不存在"}
            device = str(order.get("设备编号") or "")
        # 兼容从设备维护列表按设备名称进入：从任意文本中提取设备编号 E8/E9。
        match = DEVICE_PATTERN.search(device or "")
        if match:
            device = match.group(2).upper()
        # 含已完工/已复核的工单：维修页面需要同时说明跳闸与进水两项，即便跳闸已办结。
        orders = [
            row for row in work_orders
            if str(row.get("设备编号", "")) == device and str(row.get("工单状态")) not in ("已取消",)
        ]
        if not orders:
            return {"ok": False, "message": f"设备 {device} 没有巡塘维修派单"}

        permits = store.rows("work_permit")
        isolations = store.rows("equipment_isolation")
        receipts = store.rows("completion_receipt")
        crew_rows = store.rows("crew")
        todos = store.rows("maint_todo")

        items = []
        for row in orders:
            permit = next(
                (p for p in permits if p.get("工单号") == row.get("工单号") and p.get("领工状态") == "有效"),
                None,
            )
            isolation = next(
                (
                    i for i in isolations
                    if i.get("设备编号") == device
                    and str(i.get("隔离部位")) == str(row.get("隔离部位") or ISOLATION_POINT)
                ),
                None,
            )
            receipt = next(
                (r for r in receipts if r.get("工单号") == row.get("工单号")),
                None,
            )
            todo = next((t for t in todos if t.get("关联工单") == row.get("工单号")), None)
            handler = (permit or {}).get("施工班组") or row.get("当前领工") or row.get("施工班组") or ""
            items.append({
                **row,
                "handling_crew": handler,
                "handler_person": (permit or {}).get("领工人") or row.get("维修人员") or "",
                "permit_no": (permit or {}).get("许可号", ""),
                "permit_status": (permit or {}).get("领工状态", "未领工"),
                "isolation_no": (isolation or {}).get("隔离号", ""),
                "isolation_crew": (isolation or {}).get("施工班组", ""),
                "isolation_signed": bool(isolation),
                "receipt_no": (receipt or {}).get("回执编号", ""),
                "receipt_status": (receipt or {}).get("回执状态", "未回执"),
                "maint_todo_no": (todo or {}).get("待办号", ""),
                "report_action": "提交完工回执",
                "recheck_required": True,
            })

        isolation_rows = [
            i for i in isolations
            if i.get("设备编号") == device and i.get("隔离状态") == "已隔离"
        ]
        isolation = isolation_rows[0] if isolation_rows else None
        # 同设备多异常来源并存：只要维修项多于一项即说明页面需要区分处理人。
        coexist = len(orders) > 1
        ingress = next((row for row in items if "进水" in str(row.get("维修项目", ""))), None)
        trip = next((row for row in items if "跳闸" in str(row.get("维修项目", ""))), None)

        if device == "E8" and ingress and trip:
            trip_crew = trip.get("handling_crew") or "维修一队"
            ingress_crew = ingress.get("handling_crew") or ""
            if ingress_crew:
                handling = f"接线盒进水由「{ingress_crew}」处理"
            else:
                handling = (
                    f"接线盒进水由「{trip_crew}」（跳闸维修人，已到场且具备隔离资格）签领处理，"
                    "也可由另一支具备资格的维修队领取；无论谁处理，都须先完成接线盒安全隔离"
                )
        elif ingress:
            handling = (
                f"接线盒进水由「{ingress.get('handling_crew') or '待领工班组'}」处理，"
                "须先完成安全隔离并单独提交完工回执"
            )
        else:
            handling = "按巡塘维修派单领工，完工后提交回执，由巡塘员逐项复核"

        guidance = [
            f"{device} 当前有 {len(items)} 项巡塘维修派单。",
            handling + "。",
            "同一设备的接线盒安全隔离在全设备范围内只能签认一次，两支班组不能各签一次。",
            "跳闸与接线盒进水须分别取得完工回执；跳闸回执不能用于结掉进水。",
            "结果上报：维修完成后在对应维修工单提交完工回执，巡塘员在该异常项填写独立核实记录后复核。",
        ]
        steps = [
            {"step": 1, "action": "领取领工许可", "endpoint": "/api/work_order/{id}/permit", "note": "同一工单只发一份有效许可"},
            {"step": 2, "action": "完成安全隔离", "endpoint": "/api/work_order/{id}/isolation", "note": "接线盒进水必做，设备唯一签认"},
            {"step": 3, "action": "提交完工回执", "endpoint": "/api/work_order/{id}/complete", "note": "每项维修单独回执"},
            {"step": 4, "action": "巡塘逐项复核", "endpoint": "/api/patrol/anomalies/{id}/recheck", "note": "凭本项独立回执与核实记录复核"},
        ]

        crew_rows = [
            c for c in crew_rows
            if device in str(c.get("负责设备", "")) or "维修" in str(c.get("班组类型", ""))
        ]
        assigned_ingress = next(
            (
                c for c in crew_rows
                if ingress and (
                    c.get("班组名称") == ingress.get("handling_crew")
                    or (not ingress.get("handling_crew") and c.get("班组名称") == trip.get("handling_crew"))
                )
            ),
            None,
        )
        # 「由谁处理进水」必须与维修页面实际展示的班组一致：已领工以后由领工班组，
        # 未领工时优先建议跳闸维修人（已到场且具备隔离资格），否则用负责该设备的班组。
        report_owner = (
            (assigned_ingress or {}).get("班组名称")
            or (ingress or {}).get("handling_crew")
            or (trip or {}).get("handling_crew")
            or (crew_rows[0] if crew_rows else {}).get("班组名称", "")
        )
        report_person = (
            (assigned_ingress or {}).get("负责人")
            or (ingress or {}).get("handler_person")
            or (trip or {}).get("handler_person")
            or (crew_rows[0] if crew_rows else {}).get("负责人", "")
        )
        handling = handling.replace("「待领工班组」", f"「{report_owner or '待领工班组'}」")
        reports = {
            "ingress_owner": report_owner,
            "ingress_person": report_person,
            "ingress_work_order": (ingress or {}).get("工单号", ""),
            "ingress_todo": (ingress or {}).get("maint_todo_no", ""),
            "method": "在该维修工单提交完工回执后，由巡塘员在「E8接线盒进水」异常项填写独立核实记录并复核",
            "warning": "不得用跳闸工单的回执复核进水项",
        }

        return {
            "ok": True,
            "device": device,
            "device_name": (orders[0] or {}).get("设备名称", ""),
            "coexist": coexist,
            "handling": handling,
            "guidance": guidance,
            "report_steps": steps,
            "reports": reports,
            "items": items,
            "work_orders": items,
            "isolation": _copy(isolation) if isolation else None,
            "permits": [
                p for p in permits
                if str(p.get("设备编号")) == device and p.get("领工状态") == "有效"
            ],
            "receipts": [r for r in receipts if str(r.get("设备编号")) == device],
            "crew": crew_rows,
        }

    # ---------- 辅助 ----------

    @staticmethod
    def _sync_todo(
        snapshot: dict[str, list[dict[str, Any]]],
        order: dict[str, Any],
        *,
        待办状态: str,
        责任班组: str | None = None,
        结果: str | None = None,
    ) -> None:
        todo = next(
            (row for row in snapshot["maint_todo"] if row.get("关联工单") == order.get("工单号")),
            None,
        )
        if todo is None:
            return
        todo["待办状态"] = 待办状态
        todo["status"] = 待办状态
        if 责任班组 is not None:
            todo["责任班组"] = 责任班组
        if 结果 is not None:
            todo["结果"] = 结果
        todo["同步时间"] = _now()
        todo["pending"] = 待办状态 not in ("已完成",)


dispatch_service = PatrolDispatchService()
