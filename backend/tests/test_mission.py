from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters import BaseAdapter, CommandGateway
from app.config import Settings
from app.db import Database
from app.mission import MissionEngine
from app.tracker import Pose


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class RecordingAdapter(BaseAdapter):
    name = "rec"
    label = "Recording"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.ready = True

    def send(self, action: str, repeat: int = 1) -> None:
        self.calls.append(action)


def make_route() -> dict:
    return {
        "id": "r1",
        "zone_ids": ["z1"],
        "included_zone_ids": ["z1"],
        "zones": [{"id": "z1", "name": "Zona", "color": "#ff8a3d", "area_m2": 1.0}],
        "skipped_zones": [],
        "start": {"x": 1.0, "y": 1.0},
        "floor": {"width_m": 4.0, "height_m": 3.0},
        "waypoints": [
            {"x": 2.0, "y": 1.0, "kind": "lane"},
            {"x": 2.0, "y": 2.0, "kind": "lane"},
        ],
        "cumulative_m": [0.0, 1.0, 2.0],
        "lane_segments": [
            {"x1": 1.0, "y1": 1.0, "x2": 2.0, "y2": 1.0, "zone_id": "z1", "lane": 0, "length_m": 1.0},
            {"x1": 2.0, "y1": 1.0, "x2": 2.0, "y2": 2.0, "zone_id": "z1", "lane": 1, "length_m": 1.0},
        ],
        "connectors": [],
        "stats": {
            "distance_m": 2.0,
            "coverage_distance_m": 2.0,
            "travel_distance_m": 0.0,
            "lanes": 2,
            "zones": 1,
            "estimated_seconds": 10,
            "area_m2": 1.0,
        },
    }


def build_engine(
    tmp_path: Path,
    *,
    settings: Settings | None = None,
    waiting_for_marker: bool = False,
    on_pause=None,
):
    db = Database(tmp_path / "test.db")
    clock = Clock()
    adapter = RecordingAdapter()
    gateway = CommandGateway(adapter, cooldown_seconds=0.2, clock=clock)
    cfg = settings or Settings(auto_dock_on_complete=True, pause_before_mission=False)
    mission_id = db.create_mission(
        {
            "started_at": "2026-01-01T10:00:00+00:00",
            "status": "running",
            "source": "test",
            "zone_ids": ["z1"],
            "zones": make_route()["zones"],
            "planned_distance_m": 2.0,
            "waypoints": 2,
        }
    )
    engine = MissionEngine(
        mission_id=mission_id,
        route=make_route(),
        settings=cfg,
        gateway=gateway,
        db=db,
        source="test",
        started_mono=100.0,
        started_at="2026-01-01T10:00:00+00:00",
        waiting_for_marker=waiting_for_marker,
        on_pause=on_pause,
    )
    return engine, gateway, adapter, clock, db, mission_id


def tick(engine: MissionEngine, gateway: CommandGateway, clock: Clock, pose: Pose | None, now: float) -> None:
    clock.t = now
    engine.tick(pose, now)


def test_mission_follows_waypoints_turns_and_completes_with_dock(tmp_path: Path):
    engine, gateway, adapter, clock, db, mission_id = build_engine(tmp_path)
    tick(engine, gateway, clock, Pose(1.0, 1.0, 0.0), 100.1)
    assert adapter.calls == ["forward"]
    snap = engine.snapshot(100.2)
    assert snap["state"] == "running" and snap["target"] == {"x": 2.0, "y": 1.0}

    tick(engine, gateway, clock, Pose(1.5, 1.0, 0.0), 100.5)
    assert adapter.calls[-1] == "forward"
    snap = engine.snapshot(100.6)
    assert 20.0 < snap["progress_pct"] < 35.0
    assert snap["lanes_done"] == 0

    # Llega al primer waypoint: avanza y gira a la derecha hacia el segundo.
    tick(engine, gateway, clock, Pose(1.95, 1.0, 0.0), 100.9)
    snap = engine.snapshot(101.0)
    assert snap["waypoint_index"] == 1
    assert snap["lanes_done"] == 1
    assert snap["coverage_done_m"] == 1.0
    assert adapter.calls[-1] == "turn_right"

    tick(engine, gateway, clock, Pose(1.95, 1.0, 90.0), 101.3)
    assert adapter.calls[-1] == "forward"

    tick(engine, gateway, clock, Pose(1.98, 1.5, 90.0), 101.5)
    assert adapter.calls[-1] == "forward"

    tick(engine, gateway, clock, Pose(2.0, 1.95, 90.0), 101.7)
    snap = engine.snapshot(101.8)
    assert snap["state"] == "completed"
    assert snap["active"] is False
    assert snap["progress_pct"] == 100.0 and snap["coverage_pct"] == 100.0
    assert snap["lanes_done"] == 2 and snap["waypoints_total"] == 2
    assert adapter.calls[-1] == "dock"
    assert snap["dock_status"] == "sent"
    assert "Regresando a la base" in snap["message"]
    assert snap["ended_at"] is not None

    # No se envían más comandos tras completar.
    count = len(adapter.calls)
    tick(engine, gateway, clock, Pose(2.0, 1.95, 90.0), 102.0)
    assert len(adapter.calls) == count

    history = db.list_missions()
    assert history[0]["id"] == mission_id
    assert history[0]["status"] == "completed"
    assert history[0]["waypoints"] == 2
    assert history[0]["distance_m"] > 1.8
    assert history[0]["duration_s"] == pytest.approx(1.8, abs=0.25)
    db.close()


def test_mission_pauses_when_marker_lost_and_can_resume(tmp_path: Path):
    engine, gateway, adapter, clock, db, mission_id = build_engine(tmp_path)
    tick(engine, gateway, clock, None, 100.2)
    snap = engine.snapshot(100.3)
    assert snap["state"] == "running"  # aún dentro del timeout (1.5 s)
    assert "pause" not in adapter.calls

    tick(engine, gateway, clock, None, 101.8)
    snap = engine.snapshot(101.9)
    assert snap["state"] == "paused"
    assert snap["pause_reason"] == "marker_lost"
    assert adapter.calls[-1] == "pause"

    with pytest.raises(ValueError, match="marcador"):
        engine.resume(pose_available=False)
    snap = engine.resume(pose_available=True, now_mono=102.0)
    assert snap["state"] == "running" and snap["pause_reason"] is None
    # Mientras está en pausa no se envían movimientos.
    engine.tick(None, 102.1)
    assert adapter.calls[-1] == "pause"
    clock.t = 102.2
    engine.tick(Pose(1.0, 1.0, 0.0), 102.2)
    assert adapter.calls[-1] == "forward"
    db.close()


def test_mission_pause_abort_and_emergency_commands(tmp_path: Path):
    engine, gateway, adapter, clock, db, mission_id = build_engine(tmp_path)
    tick(engine, gateway, clock, Pose(1.0, 1.0, 0.0), 100.1)
    snap = engine.pause(now_mono=100.3)
    assert snap["state"] == "paused" and snap["active"] is True
    assert adapter.calls[-1] == "pause"
    with pytest.raises(ValueError):
        engine.pause()

    assert engine.abort("Parada de emergencia", source="emergency", now_mono=100.8) is True
    snap = engine.snapshot(100.9)
    assert snap["state"] == "aborted" and snap["active"] is False
    assert snap["message"] == "Parada de emergencia"
    assert adapter.calls[-1] == "pause"
    assert engine.abort("otra vez") is False
    history = db.list_missions(limit=1)[0]
    assert history["status"] == "aborted"
    db.close()


def test_route_mission_emits_pause_alert_callback(tmp_path: Path):
    pauses: list[dict] = []
    engine, gateway, adapter, clock, db, _mission_id = build_engine(tmp_path, on_pause=pauses.append)
    tick(engine, gateway, clock, Pose(1.0, 1.0, 0.0), 100.1)
    snap = engine.pause(now_mono=100.3)
    assert snap["state"] == "paused" and len(pauses) == 1
    assert pauses[0]["pause_reason"] == "user" and pauses[0]["mode"] == "route"
    engine.resume(pose_available=True, now_mono=100.5)
    tick(engine, gateway, clock, Pose(1.0, 1.0, 0.0), 100.6)
    tick(engine, gateway, clock, None, 102.2)
    assert len(pauses) == 2 and pauses[1]["pause_reason"] == "marker_lost"
    db.close()


def test_mission_started_without_marker_waits_then_drives_when_seen(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mission_id = build_engine(tmp_path, waiting_for_marker=True)
    assert engine.snapshot(100.1)["waiting_for_marker"] is True
    tick(engine, gateway, clock, None, 102.0)  # supera lost_timeout sin haberlo visto
    snap = engine.snapshot(102.1)
    assert snap["state"] == "running" and snap["waiting_for_marker"] is True
    assert adapter.calls == []
    tick(engine, gateway, clock, Pose(2.0, 1.0, 0.0), 103.0)
    snap = engine.snapshot(103.1)
    assert snap["waiting_for_marker"] is False
    assert adapter.calls and adapter.calls[-1] in ("forward", "turn_left", "turn_right")
    db.close()


def test_mission_user_cancel_sends_dock_instead_of_pause(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mission_id = build_engine(tmp_path)
    tick(engine, gateway, clock, Pose(1.0, 1.0, 0.0), 100.1)
    assert engine.abort("Misión cancelada", source="user_abort", now_mono=100.5) is True
    snap = engine.snapshot(100.6)
    assert snap["state"] == "aborted" and snap["dock_status"] == "sent"
    assert adapter.calls[-1] == "dock"
    assert "base" in snap["message"].lower()
    db.close()


def test_mission_without_auto_dock_does_not_send_dock(tmp_path: Path):
    settings = Settings(auto_dock_on_complete=False, pause_before_mission=False)
    engine, gateway, adapter, clock, db, _mission_id = build_engine(tmp_path, settings=settings)
    tick(engine, gateway, clock, Pose(1.0, 1.0, 0.0), 100.1)
    tick(engine, gateway, clock, Pose(1.95, 1.0, 0.0), 100.4)
    tick(engine, gateway, clock, Pose(2.0, 1.95, 0.0), 100.8)
    snap = engine.snapshot(100.9)
    assert snap["state"] == "completed"
    assert snap["dock_status"] == "not_requested"
    assert "dock" not in adapter.calls
    db.close()
