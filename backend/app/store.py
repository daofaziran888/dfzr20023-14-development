"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # An edit context stores (connection, {module: records}) so every read
        # inside the transaction sees the same snapshot, including modules that
        # are written together (dispatch + work order + anomaly status).
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        """Write one module atomically."""
        with self.edit_many(module):
            yield

    @contextmanager
    def edit_many(self, *modules: str):
        """Write several modules in one transaction; all commits or none.

        ``yield`` exposes the mutable snapshot dict, keyed by module, so callers
        can append/update records in place. ``BEGIN IMMEDIATE`` takes the write
        lock before the snapshot is read, so concurrent writers are serialised:
        a second claim waits, sees the first permit already committed, and
        therefore cannot issue a duplicate.
        """
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            snapshots = {module: self.read(db, module) for module in modules}
            token = self.active.set((db, snapshots))
            try:
                yield snapshots
                for module, records in snapshots.items():
                    # Upsert so new domain modules can be created without a seed row.
                    db.execute(
                        "INSERT OR REPLACE INTO modules VALUES (?,?)",
                        (module, json.dumps(records, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def all_module_names(self) -> list[str]:
        """所有已在库中落数据的模块（含模板之外新增的派修模块）。"""
        names = set(SEED_ROWS)
        with closing(self.connect()) as db:
            names.update(
                name for (name,) in db.execute("SELECT name FROM modules ORDER BY name")
            )
        return sorted(names)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, snapshots = active
            if module in snapshots:
                return snapshots[module]
            # A module read but not written still comes from the same
            # transaction connection, keeping the snapshot consistent.
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
