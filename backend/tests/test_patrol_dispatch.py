"""巡塘集中派修链路测试：在途拦截、幂等派修、单张领工、唯一隔离、独立回执与逐项复核。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


class PatrolDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.db_path = str(Path(cls.tempdir.name) / "workbench.sqlite3")
        with patch.dict(os.environ, {"WORKBENCH_DB": cls.db_path}):
            # 进程内 store 是单例；其他测试类可能已创建它。这里把它指向本类
            # 的临时数据库并重新建表，避免沿用已被清理的旧路径。
            from app.seed import SEED_ROWS
            from app.store import store

            store.path = Path(cls.db_path)
            store.path.parent.mkdir(parents=True, exist_ok=True)
            with store.connect() as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS modules "
                    "(name TEXT PRIMARY KEY, records TEXT NOT NULL)"
                )
                db.executemany(
                    "INSERT OR REPLACE INTO modules VALUES (?,?)",
                    [(name, json.dumps(rows, ensure_ascii=False))
                     for name, rows in SEED_ROWS.items()],
                )
            from app.main import app
            cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()

    def setUp(self):
        """每条用例都从示例数据的初始状态开始，避免共享状态导致伪失败。"""
        from app.seed import SEED_ROWS
        from app.store import store

        with store.connect() as db:
            db.execute("DELETE FROM modules")
            db.executemany(
                "INSERT INTO modules VALUES (?,?)",
                [(name, json.dumps(rows, ensure_ascii=False))
                 for name, rows in SEED_ROWS.items()],
            )

    # ---------- helpers ----------
    def anomalies(self):
        return self.client.get("/api/patrol_anomaly").json()["items"]

    def orders(self):
        return self.client.get("/api/work_order").json()["items"]

    def anomaly_by_text(self, text):
        return next(row for row in self.anomalies() if text in str(row["异常现象"]))

    def order_by_item(self, item):
        return next(row for row in self.orders() if row["维修项目"] == item)

    def dispatch(self, ids, key, patrol_id=6):
        return self.client.post("/api/patrol/dispatch", json={
            "patrol_id": patrol_id, "anomaly_ids": ids, "dispatch_key": key,
        }).json()

    def dispatch_box(self, key="setup-box"):
        box = self.anomaly_by_text("接线盒进水")
        return self.dispatch([box["id"]], key)

    def brief(self, device):
        return self.client.get(f"/api/equip_maint/{device}/brief").json()

    # ---------- 派修看板与在途拦截 ----------
    def test_dispatch_board_marks_e8_trip_in_flight(self):
        board = self.client.get("/api/patrol/dispatchable?date=2026-12-05").json()
        self.assertTrue(board["ok"])
        trip = next(i for i in board["items"] if "跳闸" in i["异常现象"])
        self.assertTrue(trip["in_flight"])
        self.assertFalse(trip["can_dispatch"])
        self.assertIn("不能重复派单", trip["blocked_reason"])
        box = next(i for i in board["items"] if "进水" in i["异常现象"])
        e9 = next(i for i in board["items"] if "低压" in i["异常现象"])
        self.assertTrue(box["can_dispatch"])
        self.assertTrue(e9["can_dispatch"])
        self.assertGreaterEqual(board["dispatchable_count"], 2)

    def test_batch_dispatch_multiple_anomalies(self):
        box = self.anomaly_by_text("接线盒进水")
        e9 = self.anomaly_by_text("低压")
        resp = self.dispatch([box["id"], e9["id"]], "batch-A")
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["success_count"], 2)
        self.assertEqual(resp["failed_count"], 0)
        self.assertFalse(resp["partial"])
        # 同一设备 E8 的两个异常项各自生成工单，原巡塘记录不受影响
        e8_orders = [o for o in self.orders() if o["设备编号"] == "E8"]
        self.assertEqual(len(e8_orders), 2)
        patrol = self.client.get("/api/patrol/6").json()
        self.assertIn("接线盒进水", patrol["异常现象"])
        self.assertEqual(patrol["status"], "已确认")

    def test_dispatch_retry_returns_original_result(self):
        box = self.anomaly_by_text("接线盒进水")
        first = self.dispatch([box["id"]], "retry-1")
        before = len(self.orders())
        second = self.dispatch([box["id"]], "retry-1")
        self.assertTrue(second["replayed"])
        self.assertEqual(first["success_count"], second["success_count"])
        self.assertEqual(first["dispatch_key"], second["dispatch_key"])
        self.assertEqual(len(self.orders()), before, "重试不能重复建单")

    def test_same_anomaly_cannot_be_dispatched_twice(self):
        trip = self.anomaly_by_text("跳闸")
        resp = self.dispatch([trip["id"]], "dup-trip")
        self.assertFalse(resp["ok"])
        self.assertEqual(resp["success_count"], 0)
        self.assertIn("不能重复派单", resp["items"][0]["reason"])

    def test_e9_without_in_flight_can_be_dispatched(self):
        e9 = self.anomaly_by_text("低压")
        resp = self.dispatch([e9["id"]], "e9-first")
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["success_count"], 1)
        order = self.order_by_item("低压")
        self.assertTrue(order["工单号"])
        self.assertEqual(resp["items"][0]["work_order_no"], order["工单号"])

    def test_original_patrol_record_keeps_all_sources(self):
        items = [i for i in self.anomalies() if int(i["巡塘记录ID"]) == 6]
        self.assertEqual(len(items), 3, "同一设备的两个异常来源与 E9 必须分别保留")
        devices = {i["设备编号"] for i in items}
        self.assertEqual(devices, {"E8", "E9"})
        self.assertEqual(len([i for i in items if i["设备编号"] == "E8"]), 2)

    # ---------- 领工与隔离 ----------
    def test_box_permit_requires_isolation_first(self):
        self.dispatch_box()
        box_order = self.order_by_item("进水")
        resp = self.client.post(f"/api/work_order/{box_order['id']}/permit", json={
            "crew": "维修一队", "person": "周师傅",
        }).json()
        self.assertFalse(resp["ok"])
        self.assertIn("安全隔离", resp["message"])

    def test_isolation_can_only_be_signed_once_per_device(self):
        self.dispatch_box()
        box_order = self.order_by_item("进水")
        first = self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        }).json()
        self.assertTrue(first["ok"])
        second = self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修二队", "person": "何师傅",
        }).json()
        self.assertFalse(second["ok"])
        self.assertIn("不能重复签认", second["message"])
        signed = self.client.get("/api/equipment_isolation").json()["items"]
        self.assertEqual(len(signed), 1, "同一接线盒只能签认一次")

    def test_trip_crew_can_sign_box_permit_after_isolation(self):
        self.dispatch_box()
        box_order = self.order_by_item("进水")
        # 跳闸维修人（维修一队）已到场且具备隔离资格
        self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        })
        resp = self.client.post(f"/api/work_order/{box_order['id']}/permit", json={
            "crew": "维修一队", "person": "周师傅",
        }).json()
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["permit"]["施工班组"], "维修一队")

    def test_other_crew_can_claim_after_isolation(self):
        self.dispatch_box()
        box_order = self.order_by_item("进水")
        self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        })
        resp = self.client.post(f"/api/work_order/{box_order['id']}/permit", json={
            "crew": "维修二队", "person": "何师傅",
        }).json()
        self.assertTrue(resp["ok"], "也可由另一支具备资格的维修队领取")
        self.assertEqual(resp["permit"]["施工班组"], "维修二队")

    def test_concurrent_claims_issue_single_permit(self):
        self.dispatch_box()
        order = self.order_by_item("进水")
        self.client.post(f"/api/work_order/{order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        })
        results = []

        def claim(crew, person):
            results.append(self.client.post(f"/api/work_order/{order['id']}/permit", json={
                "crew": crew, "person": person,
            }).json())

        threads = [
            threading.Thread(target=claim, args=("维修一队", "周师傅")),
            threading.Thread(target=claim, args=("维修二队", "何师傅")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(1 for r in results if r["ok"]), 1, "两支班组不能各发一份许可")
        permits = self.client.get("/api/work_permit").json()["items"]
        relevant = [p for p in permits if p["工单号"] == order["工单号"]]
        self.assertEqual(len(relevant), 1)

    # ---------- 回执与复核 ----------
    def test_trip_and_box_need_separate_receipts(self):
        self.dispatch_box()
        trip_order = self.order_by_item("跳闸")
        box_order = self.order_by_item("进水")
        self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        })
        self.client.post(f"/api/work_order/{box_order['id']}/permit", json={
            "crew": "维修一队", "person": "周师傅",
        })
        trip = self.client.post(f"/api/work_order/{trip_order['id']}/complete", json={
            "person": "周师傅",
        }).json()
        self.assertTrue(trip["ok"])

        # 只有跳闸回执时，进水项不能复核
        box_anomaly = self.anomaly_by_text("接线盒进水")
        blocked = self.client.post(
            f"/api/patrol/anomalies/{box_anomaly['id']}/recheck",
            json={"record": "跳闸已修复，可结掉进水"},
        ).json()
        self.assertFalse(blocked["ok"])
        self.assertIn("独立完工回执", blocked["message"])

        box = self.client.post(f"/api/work_order/{box_order['id']}/complete", json={
            "person": "周师傅",
        }).json()
        self.assertTrue(box["ok"])
        self.assertNotEqual(trip["receipt"]["回执编号"], box["receipt"]["回执编号"])

        # 进水凭自身回执复核后，跳闸仍待复核（回执不能跨异常复用）
        done = self.client.post(
            f"/api/patrol/anomalies/{box_anomaly['id']}/recheck",
            json={"record": "接线盒已干燥、更换密封圈，绝缘测试合格"},
        ).json()
        self.assertTrue(done["ok"])
        trip_anomaly = self.anomaly_by_text("跳闸")
        state = self.client.get(f"/api/patrol_anomaly/{trip_anomaly['id']}").json()
        self.assertEqual(state["复核状态"], "待复核", "复核进水不能连带结掉跳闸")

    def test_recheck_requires_independent_record(self):
        self.dispatch_box()
        box_order = self.order_by_item("进水")
        self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        })
        self.client.post(f"/api/work_order/{box_order['id']}/permit", json={
            "crew": "维修一队", "person": "周师傅",
        })
        self.client.post(f"/api/work_order/{box_order['id']}/complete", json={"person": "周师傅"})
        box_anomaly = self.anomaly_by_text("接线盒进水")
        resp = self.client.post(
            f"/api/patrol/anomalies/{box_anomaly['id']}/recheck",
            json={"record": ""},
        ).json()
        self.assertFalse(resp["ok"])
        self.assertIn("独立核实记录", resp["message"])

    def test_maint_todo_tracks_dispatch_and_completion(self):
        resp = self.dispatch_box()
        box_order = self.order_by_item("进水")
        todos = self.client.get("/api/maint_todo").json()["items"]
        matched = [t for t in todos if t["关联工单"] == box_order["工单号"]]
        self.assertEqual(len(matched), 1, "派修结果应同步到维修待办")
        self.assertEqual(matched[0]["派修单号"], resp["items"][0]["dispatch_no"])
        self.assertIn(matched[0]["待办状态"], ("待隔离", "待领工"))

        self.client.post(f"/api/work_order/{box_order['id']}/isolation", json={
            "crew": "维修一队", "person": "周师傅",
        })
        self.client.post(f"/api/work_order/{box_order['id']}/permit", json={
            "crew": "维修一队", "person": "周师傅",
        })
        self.client.post(f"/api/work_order/{box_order['id']}/complete", json={"person": "周师傅"})
        todos = self.client.get("/api/maint_todo").json()["items"]
        matched = [t for t in todos if t["关联工单"] == box_order["工单号"]]
        self.assertEqual(matched[0]["待办状态"], "待复核")

    def test_device_brief_explains_ingress_owner(self):
        self.dispatch_box()
        brief = self.brief("E8")
        self.assertTrue(brief["ok"])
        self.assertTrue(brief["coexist"])
        self.assertIn("接线盒进水", brief["handling"])
        self.assertIn("接线盒", brief["reports"]["method"])
        self.assertIn("跳闸", brief["reports"]["warning"])
        self.assertIn("巡塘维修派单", " ".join(brief["guidance"]))


if __name__ == "__main__":
    unittest.main()
