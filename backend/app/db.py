"""Persistencia en SQLite (configuración, zonas, calibración, horarios e historial)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._create_schema()
            # Misiones que quedaron abiertas por un reinicio/caída del servidor.
            self._conn.execute(
                "UPDATE missions SET status='interrupted', ended_at=COALESCE(ended_at, ?), "
                "message=COALESCE(message, 'El servidor se reinició durante la misión') "
                "WHERE ended_at IS NULL",
                (utc_now_iso(),),
            )
            self._conn.commit()

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS kv (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                time TEXT NOT NULL,
                days TEXT NOT NULL,
                zone_ids TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS missions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                status TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'web',
                zone_ids TEXT NOT NULL,
                zones TEXT NOT NULL,
                distance_m REAL NOT NULL DEFAULT 0,
                coverage_m REAL NOT NULL DEFAULT 0,
                planned_distance_m REAL NOT NULL DEFAULT 0,
                duration_s REAL,
                waypoints INTEGER NOT NULL DEFAULT 0,
                message TEXT
            );
            """
        )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ KV
    def get_kv(self, key: str) -> Any | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return None

    def set_kv(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv(key, value, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, payload, now),
            )
            self._conn.commit()

    # -------------------------------------------------------------- horarios
    @staticmethod
    def _schedule_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "name": row["name"],
            "time": row["time"],
            "days": [int(d) for d in json.loads(row["days"] or "[]")],
            "zone_ids": [str(z) for z in json.loads(row["zone_ids"] or "[]")],
            "enabled": bool(row["enabled"]),
            "last_run_at": row["last_run_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_schedules(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM schedules ORDER BY time ASC, id ASC").fetchall()
        return [self._schedule_row(row) for row in rows]

    def get_schedule(self, schedule_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM schedules WHERE id=?", (int(schedule_id),)).fetchone()
        return self._schedule_row(row) if row else None

    def create_schedule(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO schedules(name, time, days, zone_ids, enabled, last_run_at, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    data["name"],
                    data["time"],
                    json.dumps(sorted({int(d) for d in data["days"]})),
                    json.dumps([str(z) for z in data["zone_ids"]]),
                    1 if data.get("enabled", True) else 0,
                    data.get("last_run_at"),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            schedule_id = int(cur.lastrowid)
        schedule = self.get_schedule(schedule_id)
        assert schedule is not None
        return schedule

    def update_schedule(self, schedule_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
        current = self.get_schedule(schedule_id)
        if current is None:
            return None
        merged = {**current, **data}
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE schedules SET name=?, time=?, days=?, zone_ids=?, enabled=?, last_run_at=?, updated_at=? "
                "WHERE id=?",
                (
                    merged["name"],
                    merged["time"],
                    json.dumps(sorted({int(d) for d in merged["days"]})),
                    json.dumps([str(z) for z in merged["zone_ids"]]),
                    1 if merged.get("enabled", True) else 0,
                    merged.get("last_run_at"),
                    now,
                    int(schedule_id),
                ),
            )
            self._conn.commit()
        return self.get_schedule(schedule_id)

    def delete_schedule(self, schedule_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM schedules WHERE id=?", (int(schedule_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def mark_schedule_run(self, schedule_id: int, when_iso: str | None = None) -> None:
        now = when_iso or utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE schedules SET last_run_at=?, updated_at=? WHERE id=?",
                (now, utc_now_iso(), int(schedule_id)),
            )
            self._conn.commit()

    # --------------------------------------------------------------- misiones
    @staticmethod
    def _mission_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "status": row["status"],
            "source": row["source"],
            "zone_ids": json.loads(row["zone_ids"] or "[]"),
            "zones": json.loads(row["zones"] or "[]"),
            "distance_m": round(float(row["distance_m"] or 0.0), 3),
            "coverage_m": round(float(row["coverage_m"] or 0.0), 3),
            "planned_distance_m": round(float(row["planned_distance_m"] or 0.0), 3),
            "duration_s": None if row["duration_s"] is None else round(float(row["duration_s"]), 2),
            "waypoints": int(row["waypoints"] or 0),
            "message": row["message"],
        }

    def create_mission(self, data: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO missions(started_at, status, source, zone_ids, zones, planned_distance_m, waypoints) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    data["started_at"],
                    data.get("status", "running"),
                    data.get("source", "web"),
                    json.dumps(data.get("zone_ids", [])),
                    json.dumps(data.get("zones", []), ensure_ascii=False),
                    float(data.get("planned_distance_m", 0.0)),
                    int(data.get("waypoints", 0)),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def finish_mission(
        self,
        mission_id: int,
        *,
        status: str,
        ended_at: str | None = None,
        distance_m: float = 0.0,
        coverage_m: float = 0.0,
        duration_s: float = 0.0,
        message: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE missions SET status=?, ended_at=?, distance_m=?, coverage_m=?, duration_s=?, message=? "
                "WHERE id=?",
                (
                    status,
                    ended_at or utc_now_iso(),
                    float(distance_m),
                    float(coverage_m),
                    float(duration_s),
                    message,
                    int(mission_id),
                ),
            )
            self._conn.commit()

    def list_missions(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(200, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM missions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._mission_row(row) for row in rows]

    def mission_stats(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed, "
                "COALESCE(SUM(CASE WHEN status='completed' THEN distance_m ELSE 0 END), 0) AS distance, "
                "COALESCE(SUM(CASE WHEN status='completed' THEN duration_s ELSE 0 END), 0) AS duration, "
                "MAX(started_at) AS last_started "
                "FROM missions"
            ).fetchone()
        return {
            "total": int(row["total"] or 0),
            "completed": int(row["completed"] or 0),
            "total_distance_m": round(float(row["distance"] or 0.0), 1),
            "total_duration_s": round(float(row["duration"] or 0.0), 1),
            "last_started_at": row["last_started"],
        }
