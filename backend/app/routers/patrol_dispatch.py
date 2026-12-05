"""巡塘集中派修 API：批量派修、领工许可、安全隔离、完工回执与逐项复核。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.patrol_dispatch import dispatch_service

router = APIRouter(prefix="/api", tags=["巡塘派修"])


class BatchDispatchPayload(BaseModel):
    patrol_id: int | None = None
    anomaly_ids: list[int] = Field(default_factory=list)
    dispatch_key: str = ""
    operator: str = ""
    crew: str = ""
    remark: str = ""


class PermitPayload(BaseModel):
    crew: str = ""
    person: str = ""
    on_site: bool | None = None
    qualified: bool | None = None
    request_key: str = ""
    isolate: bool = False
    isolation_person: str = ""


class IsolationPayload(BaseModel):
    crew: str = ""
    person: str = ""
    point: str = ""
    on_site: bool | None = None
    qualified: bool | None = None


class CompletePayload(BaseModel):
    receipt_no: str = ""
    person: str = ""
    crew: str = ""
    request_key: str = ""


class RecheckPayload(BaseModel):
    record: str = ""
    operator: str = ""
    result: str = ""


# ---------- 查询：集中派修工作台 ----------

@router.get("/patrol/dispatchable")
def dispatchable(patrol_id: int | None = None, date: str | None = None) -> dict[str, Any]:
    """列出可集中派修的巡塘异常项，标注每项是否已有在途维修。"""
    return dispatch_service.dispatchable(patrol_id=patrol_id, date=date)


@router.get("/patrol/anomalies")
def list_anomalies(patrol_id: int | None = None, date: str | None = None) -> dict[str, Any]:
    """巡塘异常项明细（与 dispatchable 共用同一份投影）。"""
    return dispatch_service.dispatchable(patrol_id=patrol_id, date=date)


# ---------- 集中派修 ----------

@router.post("/patrol/dispatch")
def batch_dispatch(payload: BatchDispatchPayload) -> dict[str, Any]:
    """按当班异常现象批量生成巡塘维修派单。

    同一 dispatch_key 重试时直接返回原批次结果，不会重复生成工单。
    同一原异常已有在途维修时只拒绝该项，其余项照常派修。
    """
    return dispatch_service.batch_dispatch(
        patrol_id=payload.patrol_id,
        anomaly_ids=payload.anomaly_ids,
        dispatch_key=payload.dispatch_key,
        operator=payload.operator,
        crew=payload.crew,
        remark=payload.remark,
    )


@router.post("/patrol/anomalies/{anomaly_id}/dispatch")
def dispatch_single(anomaly_id: int, payload: BatchDispatchPayload) -> dict[str, Any]:
    """按单条巡塘异常派修（入口仍以异常为单位）。"""
    return dispatch_service.dispatch_anomaly(
        anomaly_id,
        dispatch_key=payload.dispatch_key,
        operator=payload.operator,
        crew=payload.crew,
    )


# ---------- 领工 / 隔离 / 回执 / 复核 ----------

@router.post("/work_order/{order_id}/permit")
def claim_permit(order_id: int, payload: PermitPayload) -> dict[str, Any]:
    """办理领工许可；同一工单只发一份有效许可，并发提交也只有一份成功。"""
    return dispatch_service.claim(
        order_id,
        crew=payload.crew,
        person=payload.person,
        on_site=payload.on_site,
        qualified=payload.qualified,
        request_key=payload.request_key,
        isolate=payload.isolate,
        isolation_person=payload.isolation_person,
    )


@router.post("/work_order/{order_id}/isolation")
def sign_isolation(order_id: int, payload: IsolationPayload) -> dict[str, Any]:
    """签认设备安全隔离；同一设备的同一隔离部位只能签认一次。"""
    return dispatch_service.sign_isolation(
        order_id,
        crew=payload.crew,
        person=payload.person,
        point=payload.point,
        on_site=payload.on_site,
        qualified=payload.qualified,
    )


@router.post("/work_order/{order_id}/complete")
def complete_work_order(order_id: int, payload: CompletePayload) -> dict[str, Any]:
    """提交完工回执；按工单（异常项）独立留存，不能跨异常复用。"""
    return dispatch_service.complete(
        order_id,
        receipt_no=payload.receipt_no,
        person=payload.person,
        crew=payload.crew,
        request_key=payload.request_key,
    )


@router.post("/patrol/anomalies/{anomaly_id}/recheck")
def recheck_anomaly(anomaly_id: int, payload: RecheckPayload) -> dict[str, Any]:
    """巡塘按异常逐项复核，必须填写独立核实记录。"""
    return dispatch_service.recheck(
        anomaly_id,
        record=payload.record,
        operator=payload.operator,
        result=payload.result,
    )


@router.get("/work_order/{order_id}/brief")
def work_order_brief(order_id: int) -> dict[str, Any]:
    """维修页面说明：同设备多异常时由谁处理进水、如何上报结果。"""
    return dispatch_service.maintenance_brief(work_order_id=order_id)


@router.get("/equip_maint/{device}/brief")
def device_brief(device: str) -> dict[str, Any]:
    """按设备查看巡塘维修派单的处置说明与上报路径。"""
    return dispatch_service.maintenance_brief(device=device)
