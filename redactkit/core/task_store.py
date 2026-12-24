from __future__ import annotations

import json
import sqlite3
import threading
import zlib
from datetime import datetime
from pathlib import Path

from .pipeline import FileTask


class TaskStore:
    """SQLite 任务与复核草稿持久化，重启后恢复队列与已保存的识别计划。"""

    def __init__(self, db_path: Path | None = None):
        if db_path is None:
            from .settings import portable_root
            db_path = portable_root() / "data" / "tasks.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS file_tasks (
                src_path TEXT PRIMARY KEY,
                rel_dir TEXT,
                status TEXT,
                hits INTEGER DEFAULT 0,
                by_type_json TEXT DEFAULT '{}',
                out_path TEXT,
                elapsed REAL DEFAULT 0,
                error TEXT DEFAULT '',
                seals INTEGER DEFAULT 0,
                plan_blob BLOB,
                updated_at TEXT
            )
            """
        )
        self._conn.commit()

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def save_task(self, t: FileTask, plan: dict | None = None) -> None:
        blob = None
        if plan is not None:
            blob = zlib.compress(json.dumps(plan, ensure_ascii=False).encode("utf-8"))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO file_tasks (src_path, rel_dir, status, hits, by_type_json, out_path, elapsed, error, seals, plan_blob, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(src_path) DO UPDATE SET
                    rel_dir=excluded.rel_dir,
                    status=excluded.status,
                    hits=excluded.hits,
                    by_type_json=excluded.by_type_json,
                    out_path=excluded.out_path,
                    elapsed=excluded.elapsed,
                    error=excluded.error,
                    seals=excluded.seals,
                    plan_blob=COALESCE(excluded.plan_blob, file_tasks.plan_blob),
                    updated_at=excluded.updated_at
                """,
                (
                    str(t.src), str(t.rel_dir), t.status, t.hits, json.dumps(t.by_type or {}, ensure_ascii=False),
                    str(t.out_path) if t.out_path else None, t.elapsed, t.error or "", t.seals,
                    blob, datetime.now().isoformat(timespec="seconds"),
                ),
            )
            self._conn.commit()

    def load_tasks(self) -> list[tuple[FileTask, dict | None]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT src_path, rel_dir, status, hits, by_type_json, out_path, elapsed, error, seals, plan_blob FROM file_tasks ORDER BY updated_at ASC"
            ).fetchall()
        out: list[tuple[FileTask, dict | None]] = []
        for r in rows:
            p = Path(r[0])
            if not p.exists():
                continue
            t = FileTask(src=p, rel_dir=Path(r[1] or "."), status=r[2] or "待处理")
            t.hits = int(r[3] or 0)
            try:
                t.by_type = json.loads(r[4] or "{}")
            except Exception:
                t.by_type = {}
            t.out_path = Path(r[5]) if r[5] else None
            t.elapsed = float(r[6] or 0)
            t.error = r[7] or ""
            t.seals = int(r[8] or 0)
            plan = None
            if r[9]:
                try:
                    plan = json.loads(zlib.decompress(r[9]).decode("utf-8"))
                    t.plan = plan
                except Exception:
                    t.plan = None
            out.append((t, plan))
        return out

    def save_plan(self, src_path: str, plan: dict) -> None:
        blob = zlib.compress(json.dumps(plan, ensure_ascii=False).encode("utf-8"))
        with self._lock:
            self._conn.execute("UPDATE file_tasks SET plan_blob=? WHERE src_path=?", (blob, src_path))
            self._conn.commit()

    def delete_tasks(self, src_paths: list[str]) -> None:
        with self._lock:
            for sp in src_paths:
                self._conn.execute("DELETE FROM file_tasks WHERE src_path=?", (sp,))
            self._conn.commit()

    def remove_statuses(self, statuses: tuple[str, ...]) -> None:
        placeholders = ",".join("?" for _ in statuses)
        with self._lock:
            self._conn.execute(f"DELETE FROM file_tasks WHERE status IN ({placeholders})", tuple(statuses))
            self._conn.commit()
