from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters import BaseAdapter, CommandGateway
from app.auto_mission import AutoGuardMission
from app.config import Settings
from app.db import Database
from app.tracker import ArucoTracker, Pose, TrackerResult
from tests.conftest import fast_sim_settings, wait_until

AVOID = {"id": "planta", "name": "Planta", "type": "avoid", "color": "#ef4444", "points": [[3.8, 2.0], [4.6, 2.0], [4.6, 2.6], [3.8, 2.6]]}
CLEAN = {"id": "sala", "name": "Sala", "type": "clean", "color": "#ff8a3d", "points": [[0.5, 0.5], [3.5, 0.5], [3.5, 2.8], [0.5, 2.8]]}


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


def make_engine(
    tmp_path: Path,
    *,
    auto_dock: bool = True,
    mode: str = "auto_guard",
    waiting_for_marker: bool = False,
    on_pause=None,
):
    settings = Settings(
        cleaning_mode=mode,
        auto_clean_duration_min=0.1,  # 6 s para la prueba
        spot_clean_duration_min=0.1,
        auto_dock_on_complete=auto_dock,
        pause_before_mission=False,
        guard_margin_m=0.20,
        robot_radius_m=0.16,
        avoid_margin_m=0.08,
        lost_timeout_s=1.5,
    )
    db = Database(tmp_path / "auto.db")
    clock = Clock()
    adapter = RecordingAdapter()
    gateway = CommandGateway(adapter, cooldown_seconds=0.05, clock=clock)
    mission_id = db.create_mission(
        {
            "started_at": "2026-01-01T10:00:00+00:00",
            "status": "running",
            "source": "test",
            "zone_ids": ["sala"],
            "zones": [{"id": "sala", "name": "Sala", "color": "#ff8a3d"}],
        }
    )
    engine = AutoGuardMission(
        mission_id=mission_id,
        zones=[CLEAN, AVOID],
        zones_info=[{"id": "sala", "name": "Sala", "color": "#ff8a3d"}],
        settings=settings,
        gateway=gateway,
        db=db,
        source="test",
        started_mono=100.0,
        started_at="2026-01-01T10:00:00+00:00",
        mode=mode,
        waiting_for_marker=waiting_for_marker,
        on_pause=on_pause,
    )
    return engine, gateway, adapter, clock, db, mission_id


def test_auto_guard_only_sends_directional_commands_near_avoid_zone(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mid = make_engine(tmp_path)
    # Lejos de la zona de evitar: no se envía nada.
    clock.t = 100.2
    engine.tick(Pose(2.0, 2.3, 0.0), 100.2)
    assert adapter.calls == []
    # Se acerca por la izquierda de la zona (x=3.8): a 0.44 m exactos salta la guardia.
    clock.t = 100.4
    engine.tick(Pose(3.36, 2.3, 0.0), 100.4)
    assert adapter.calls == ["turn_left"]
    assert gateway.log()[0]["source"] == "guard"
    snap = engine.snapshot(100.5)
    assert snap["mode"] == "auto_guard"
    assert snap["guard_interventions"] == 1
    assert snap["avoid_zones_total"] == 1
    assert "Planta" in snap["message"] and "izquierda" in snap["message"].lower()
    # Ya girada hacia fuera: no sigue enviando giros.
    clock.t = 100.8
    engine.tick(Pose(3.30, 2.3, -35.0), 100.8)
    # Acercarse demasiado (borde a menos de 0.2 m) envía retroceso.
    clock.t = 101.2
    engine.tick(Pose(3.62, 2.3, 0.0), 101.2)
    assert adapter.calls[-1] == "backward"
    assert set(adapter.calls).issubset({"turn_left", "turn_right", "backward"})
    assert "forward" not in adapter.calls
    db.close()


def test_auto_guard_completes_after_duration_and_sends_dock(tmp_path: Path):
    engine, gateway, adapter, clock, db, mission_id = make_engine(tmp_path)
    clock.t = 100.2
    engine.tick(Pose(1.0, 1.0, 0.0), 100.2)
    clock.t = 107.0  # supera los 6 s de duración
    engine.tick(Pose(1.0, 1.0, 0.0), 107.0)
    snap = engine.snapshot(107.1)
    assert snap["state"] == "completed" and snap["active"] is False
    assert snap["progress_pct"] == 100.0 and snap["eta_s"] == 0.0
    assert snap["dock_status"] == "sent"
    assert adapter.calls[-1] == "dock"
    assert "Regresando a la base" in snap["message"]
    row = db.list_missions(limit=1)[0]
    assert row["id"] == mission_id and row["status"] == "completed"
    assert row["duration_s"] == pytest.approx(7.0, abs=0.05)
    db.close()


def test_auto_guard_pause_resume_lost_marker_and_abort(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mid = make_engine(tmp_path)
    clock.t = 100.5
    snap = engine.pause(now_mono=100.5)
    assert snap["state"] == "paused" and adapter.calls[-1] == "pause"
    with pytest.raises(ValueError, match="marcador"):
        engine.resume(pose_available=False)
    clock.t = 101.0
    snap = engine.resume(pose_available=True, now_mono=101.0)
    assert snap["state"] == "running" and adapter.calls[-1] == "auto"
    # Sin marcador durante más de lost_timeout (1.5 s) -> pausa de seguridad.
    clock.t = 102.0
    engine.tick(None, 102.0)
    assert engine.state == "running"
    clock.t = 102.7
    engine.tick(None, 102.7)
    snap = engine.snapshot(102.8)
    assert snap["state"] == "paused" and snap["pause_reason"] == "marker_lost"
    assert adapter.calls[-1] == "pause"
    assert engine.abort("Parada de emergencia", source="emergency", now_mono=103.0) is True
    assert engine.snapshot(103.1)["state"] == "aborted"
    assert adapter.calls[-1] == "pause"
    assert db.list_missions(limit=1)[0]["status"] == "aborted"
    db.close()


def test_spot_mode_uses_spot_scene_on_resume_and_docks_on_complete(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mid = make_engine(tmp_path, mode="spot")
    snap = engine.snapshot(100.1)
    assert snap["mode"] == "spot" and snap["duration_s"] == pytest.approx(6.0, abs=0.05)
    assert "punto" in snap["message"].lower()
    clock.t = 100.5
    engine.pause(now_mono=100.5)
    assert adapter.calls[-1] == "pause"
    clock.t = 101.0
    snap = engine.resume(pose_available=True, now_mono=101.0)
    assert snap["state"] == "running" and adapter.calls[-1] == "spot"
    clock.t = 107.2
    engine.tick(Pose(1.0, 1.0, 0.0), 107.2)
    snap = engine.snapshot(107.3)
    assert snap["state"] == "completed" and snap["dock_status"] == "sent"
    assert adapter.calls[-1] == "dock" and "punto" in snap["message"].lower()
    db.close()


def test_user_cancel_sends_dock_but_emergency_keeps_pause(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mid = make_engine(tmp_path)
    clock.t = 100.4
    assert engine.abort("Misión cancelada", source="user_abort", now_mono=100.4) is True
    snap = engine.snapshot(100.5)
    assert snap["state"] == "aborted" and snap["dock_status"] == "sent"
    assert adapter.calls[-1] == "dock"
    assert "base" in snap["message"].lower()
    db.close()

    engine2, gateway2, adapter2, clock2, db2, _mid2 = make_engine(tmp_path / "em")
    clock2.t = 100.4
    assert engine2.abort("Parada de emergencia", source="emergency", now_mono=100.4) is True
    snap2 = engine2.snapshot(100.5)
    assert snap2["state"] == "aborted" and snap2["dock_status"] is None
    assert adapter2.calls[-1] == "pause"
    db2.close()


def test_direct_mission_emits_pause_alert_callback(tmp_path: Path):
    pauses: list[dict] = []
    engine, gateway, adapter, clock, db, _mid = make_engine(tmp_path, mode="spot", on_pause=pauses.append)
    clock.t = 100.5
    snap = engine.pause(now_mono=100.5)
    assert snap["state"] == "paused"
    assert len(pauses) == 1 and pauses[0]["pause_reason"] == "user"
    assert pauses[0]["mode"] == "spot" and "punto" in pauses[0]["message"].lower()
    clock.t = 101.0
    engine.resume(pose_available=True, now_mono=101.0)
    clock.t = 102.0
    engine.tick(None, 102.0)
    clock.t = 102.7
    engine.tick(None, 102.7)
    assert len(pauses) == 2 and pauses[1]["pause_reason"] == "marker_lost"
    assert pauses[1]["state"] == "paused"
    # Emergency abort is not a pause alert.
    engine.abort("Parada de emergencia", source="emergency", now_mono=103.0)
    assert len(pauses) == 2
    db.close()


def test_direct_mission_started_without_marker_waits_and_completes(tmp_path: Path):
    engine, gateway, adapter, clock, db, _mid = make_engine(tmp_path, waiting_for_marker=True)
    snap = engine.snapshot(100.1)
    assert snap["state"] == "running" and snap["waiting_for_marker"] is True
    assert "esperando marcador" in snap["message"].lower()
    # Pasa más que lost_timeout sin marcador: no se pausa porque nunca se ha visto.
    clock.t = 104.0
    engine.tick(None, 104.0)
    snap = engine.snapshot(104.1)
    assert snap["state"] == "running" and snap["waiting_for_marker"] is True
    assert adapter.calls == []
    # Al agotarse la duración termina y envía dock aunque no haya habido marcador.
    clock.t = 107.5
    engine.tick(None, 107.5)
    snap = engine.snapshot(107.6)
    assert snap["state"] == "completed" and snap["dock_status"] == "sent"
    assert adapter.calls[-1] == "dock"
    db.close()

    # Si se ve el marcador y luego se pierde, sí se aplica la pausa de seguridad.
    engine2, _gw2, adapter2, clock2, db2, _mid2 = make_engine(tmp_path / "seen", waiting_for_marker=True)
    clock2.t = 100.2
    engine2.tick(Pose(1.0, 1.0, 0.0), 100.2)
    snap2 = engine2.snapshot(100.3)
    assert snap2["waiting_for_marker"] is False and "esperando marcador" not in snap2["message"].lower()
    clock2.t = 102.0
    engine2.tick(None, 102.0)
    snap2 = engine2.snapshot(102.1)
    assert snap2["state"] == "paused" and snap2["pause_reason"] == "marker_lost"
    assert adapter2.calls[-1] == "pause"
    db2.close()


def test_controller_can_start_without_marker_and_toggle_requirement(controller, monkeypatch):
    assert wait_until(lambda: controller.get_state()["tracking"]["detected"], timeout=4.0)

    def fake_detect(self, frame, cal, now):
        return TrackerResult(False, None, None, None, None, None)

    monkeypatch.setattr(ArucoTracker, "detect", fake_detect)
    controller.update_settings(
        {
            **fast_sim_settings(),
            "cleaning_mode": "spot",
            "spot_clean_duration_min": 0.05,
            "allow_start_without_marker": True,
            "auto_dock_on_complete": True,
        }
    )
    assert wait_until(
        lambda: not controller.get_state()["reconfiguring"]
        and controller._tracker is not None
        and not controller.get_state()["tracking"]["detected"],
        timeout=4.0,
    )

    mission = controller.start_mission([], source="web")
    assert mission["mode"] == "spot" and mission["state"] == "running"
    assert mission["waiting_for_marker"] is True
    assert wait_until(lambda: controller.get_state()["mission"]["state"] == "completed", timeout=8.0, interval=0.1)
    st = controller.get_state()
    mission_snap = st["mission"]
    assert mission_snap is not None and mission_snap["dock_status"] == "sent"
    log = st["command_log"]
    assert any(e["action"] == "spot" and e["source"] == "mission" for e in log)
    assert any(e["action"] == "dock" and e["source"] == "mission" for e in log)
    assert not any(e["action"] == "pause" and e["source"] == "safety" for e in log)

    # Con la opción desactivada vuelve a exigir el marcador para arrancar.
    controller.update_settings({"cleaning_mode": "spot", "allow_start_without_marker": False})
    assert wait_until(
        lambda: not controller.get_state()["reconfiguring"]
        and controller._tracker is not None
        and not controller.get_state()["tracking"]["detected"],
        timeout=4.0,
    )
    with pytest.raises(ValueError, match="No veo el marcador"):
        controller.start_mission([], source="web")


def test_controller_spot_starts_with_spot_and_completes(controller):
    assert wait_until(lambda: controller.get_state()["tracking"]["detected"], timeout=4.0)
    controller.update_settings(
        {
            **fast_sim_settings(),
            "cleaning_mode": "spot",
            "spot_clean_duration_min": 0.1,
            "guard_margin_m": 0.20,
            "auto_dock_on_complete": True,
        }
    )
    assert wait_until(lambda: controller.get_state()["tracking"]["detected"], timeout=4.0)
    with pytest.raises(ValueError, match="punto"):
        controller.plan_route(["sala"])

    mission = controller.start_mission([], source="web")
    assert mission["mode"] == "spot" and mission["state"] == "running"
    assert mission["duration_s"] == pytest.approx(6.0, abs=0.01)
    st = controller.get_state()
    assert st["route"] is None and controller.get_route_public() is None
    assert st["command_log"][0]["action"] == "spot" and st["command_log"][0]["source"] == "mission"

    assert wait_until(lambda: controller.get_state()["mission"]["state"] == "completed", timeout=12.0, interval=0.1)
    st = controller.get_state()
    mission_snap = st["mission"]
    assert mission_snap is not None and mission_snap["mode"] == "spot"
    assert mission_snap["dock_status"] == "sent"
    log = st["command_log"]
    mission_entries = [e for e in log if e["source"] in ("mission", "guard")]
    assert any(e["action"] == "spot" and e["source"] == "mission" for e in mission_entries)
    assert any(e["action"] == "dock" and e["source"] == "mission" for e in mission_entries)
    assert not any(e["action"] == "forward" for e in mission_entries)


def test_controller_auto_guard_starts_with_auto_and_never_sends_forward(controller):
    assert wait_until(lambda: controller.get_state()["tracking"]["detected"], timeout=4.0)
    controller.update_settings(
        {
            **fast_sim_settings(),
            "cleaning_mode": "auto_guard",
            "auto_clean_duration_min": 0.1,
            "guard_margin_m": 0.20,
            "auto_dock_on_complete": True,
        }
    )
    assert wait_until(lambda: controller.get_state()["tracking"]["detected"], timeout=4.0)
    with pytest.raises(ValueError, match="AUTO supervisado"):
        controller.plan_route(["sala"])

    mission = controller.start_mission(["sala", "comedor"], source="web")
    assert mission["mode"] == "auto_guard" and mission["state"] == "running"
    assert mission["duration_s"] == pytest.approx(6.0, abs=0.01)
    assert mission["guard_interventions"] == 0
    st = controller.get_state()
    assert st["route"] is None and controller.get_route_public() is None
    assert st["command_log"][0]["action"] == "auto" and st["command_log"][0]["source"] == "mission"

    assert wait_until(lambda: controller.get_state()["mission"]["state"] == "completed", timeout=12.0, interval=0.1)
    st = controller.get_state()
    mission_snap = st["mission"]
    assert mission_snap is not None and mission_snap["mode"] == "auto_guard"
    assert mission_snap["dock_status"] == "sent"
    log = st["command_log"]
    mission_entries = [e for e in log if e["source"] in ("mission", "guard")]
    assert any(e["action"] == "auto" and e["source"] == "mission" for e in mission_entries)
    assert any(e["action"] == "dock" and e["source"] == "mission" for e in mission_entries)
    assert not any(e["action"] == "forward" for e in mission_entries)
    guard_entries = [e for e in log if e["source"] == "guard"]
    assert all(e["action"] in ("turn_left", "turn_right", "backward") for e in guard_entries)
    history = controller.list_history()
    assert history["items"][0]["status"] == "completed"
    assert controller.get_state()["route"] is None
