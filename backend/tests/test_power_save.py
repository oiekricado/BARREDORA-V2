from __future__ import annotations

import time
from datetime import datetime as real_datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import app.controller as controller_module
from app.controller import Controller
from app.main import create_app
from tests.conftest import make_env, wait_until


def test_power_save_sleeps_when_idle_and_wakes_on_activity(env):
    ctrl = Controller(env)
    ctrl.start()
    try:
        assert wait_until(lambda: ctrl.get_state()["tracking"]["detected"], timeout=4.0)
        # Sin stream ni snapshot, el bucle no debe codificar JPEG.
        time.sleep(0.2)
        assert ctrl._jpeg_cache == {}
        jpeg = ctrl.snapshot_jpeg(overlay=True, wait=1.0)
        assert jpeg is not None and jpeg[:2] == b"\xff\xd8"
        assert "overlay" in ctrl._jpeg_cache and "raw" not in ctrl._jpeg_cache
        raw = ctrl.snapshot_jpeg(overlay=False, wait=1.0)
        assert raw is not None and raw[:2] == b"\xff\xd8"

        # Con 1 s de inactividad debe hibernar (cámara y detector detenidos).
        ctrl.update_settings({"power_save_enabled": True, "idle_sleep_after_s": 1.0, "schedule_prewake_s": 5.0})
        time.sleep(1.9)
        st = ctrl.get_state()
        assert st["power"]["enabled"] is True
        assert st["power"]["sleeping"] is True
        assert st["camera"]["online"] is False
        assert st["tracking"]["detected"] is False
        assert ctrl.snapshot_jpeg(overlay=False, wait=0) is None
        # get_state no despierta por sí solo; solo la actividad explícita/API.
        assert ctrl.get_state()["power"]["sleeping"] is True

        ctrl.note_activity("test")
        assert wait_until(
            lambda: (not ctrl.get_state()["power"]["sleeping"]) and ctrl.get_state()["tracking"]["detected"],
            timeout=4.0,
        )
        assert ctrl.get_state()["camera"]["online"] is True
    finally:
        ctrl.stop()


def test_power_save_api_health_does_not_wake_but_api_does(tmp_path):
    env = make_env(tmp_path)
    app = create_app(env)
    with TestClient(app) as client:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if client.get("/api/state").json()["tracking"]["detected"]:
                break
            time.sleep(0.05)
        assert client.get("/api/state").json()["tracking"]["detected"] is True

        r = client.put(
            "/api/settings",
            json={"power_save_enabled": True, "idle_sleep_after_s": 1.0, "schedule_prewake_s": 5.0},
        )
        assert r.status_code == 200 and r.json()["power_save_enabled"] is True

        # Dejamos pasar el tiempo sin llamar a la API (solo /health, que no despierta).
        time.sleep(1.9)
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["healthy"] is True and body["status"] == "sleeping"
        assert body["power"]["sleeping"] is True and body["camera"]["online"] is False
        time.sleep(0.3)
        assert client.get("/health").json()["power"]["sleeping"] is True

        # Cualquier llamada a la API autenticada (aquí /api/state) despierta.
        st = client.get("/api/state").json()
        assert st["power"]["sleeping"] is False
        deadline = time.monotonic() + 5
        awakened = None
        while time.monotonic() < deadline:
            awakened = client.get("/api/state").json()
            if awakened["tracking"]["detected"] and awakened["camera"]["online"]:
                break
            time.sleep(0.05)
        assert awakened is not None and awakened["tracking"]["detected"] is True
        assert awakened["camera"]["online"] is True
        assert client.get("/health").json()["status"] == "ok"


def test_scheduler_starts_mission_without_web_while_hibernating(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    ctrl = Controller(env)
    ctrl.start()
    try:
        tz = ZoneInfo("America/Mexico_City")
        fixed_now = real_datetime(2026, 1, 5, 11, 0, 0, tzinfo=tz)  # lunes

        class FakeDateTime(real_datetime):
            @classmethod
            def now(cls, tz=None):  # type: ignore[override]
                return fixed_now.astimezone(tz) if tz is not None else fixed_now

        monkeypatch.setattr(controller_module, "datetime", FakeDateTime)
        # Estrategia Punto sin zonas: el horario debe poder ejecutarse sin web.
        ctrl.update_settings(
            {
                "cleaning_mode": "spot",
                "spot_clean_duration_min": 0.05,
                "auto_dock_on_complete": True,
                "power_save_enabled": True,
                "idle_sleep_after_s": 1.0,
                "schedule_prewake_s": 30.0,
            }
        )
        sched = ctrl.create_schedule(
            {"name": "Punto lunes", "time": "11:00", "days": [0], "zone_ids": [], "enabled": True}
        )
        assert sched["next_run"] is not None
        wait_until(lambda: not ctrl.get_state()["reconfiguring"], timeout=4.0)
        time.sleep(1.9)
        assert ctrl.get_state()["power"]["sleeping"] is True

        # Sin ninguna llamada a la API y aún hibernando, el planificador lanza
        # la misión y despierta la cámara.
        ctrl._scheduler_tick()
        assert wait_until(
            lambda: ctrl.get_state()["mission"] is not None
            and ctrl.get_state()["mission"]["mode"] == "spot",
            timeout=4.0,
        )
        assert wait_until(
            lambda: not ctrl.get_state()["power"]["sleeping"]
            and ctrl.get_state()["camera"]["online"]
            and ctrl.get_state()["tracking"]["detected"],
            timeout=5.0,
        )
        assert wait_until(
            lambda: ctrl.get_state()["mission"]["state"] == "completed",
            timeout=8.0,
        )
        st = ctrl.get_state()
        assert st["mission"]["dock_status"] == "sent"
        assert ctrl.list_schedules()[0]["last_run_at"] is not None
    finally:
        ctrl.stop()


def test_scheduler_prewakes_before_scheduled_time(tmp_path, monkeypatch):
    env = make_env(tmp_path)
    ctrl = Controller(env)
    ctrl.start()
    try:
        # Lunes 11:00; el reloj falso estará a 20 s de esa hora.
        tz = ZoneInfo("America/Mexico_City")
        fixed_now = real_datetime(2026, 1, 5, 10, 59, 40, tzinfo=tz)  # lunes

        class FakeDateTime(real_datetime):
            @classmethod
            def now(cls, tz=None):  # type: ignore[override]
                return fixed_now.astimezone(tz) if tz is not None else fixed_now

        monkeypatch.setattr(controller_module, "datetime", FakeDateTime)
        ctrl.create_schedule(
            {"name": "Lunes 11", "time": "11:00", "days": [0], "zone_ids": ["sala"], "enabled": True}
        )
        # Hibernar con 1 s de inactividad y anticipación de 30 s.
        ctrl.update_settings({"power_save_enabled": True, "idle_sleep_after_s": 1.0, "schedule_prewake_s": 30.0})
        time.sleep(1.9)
        assert ctrl.get_state()["power"]["sleeping"] is True

        # A 20 s del horario, el planificador debe solicitar el despertar.
        ctrl._scheduler_tick()
        assert wait_until(
            lambda: (not ctrl.get_state()["power"]["sleeping"]) and ctrl.get_state()["tracking"]["detected"],
            timeout=4.0,
        )
        assert ctrl._wake_until > time.monotonic() + 100.0
        assert ctrl.get_state()["power"]["wake_reason"] == "schedule_prewake"
    finally:
        ctrl.stop()
