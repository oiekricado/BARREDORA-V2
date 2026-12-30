from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import fast_sim_settings, make_env, wait_until


def wait_state(client: TestClient, predicate, timeout: float = 8.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get("/api/state").json()
        if predicate(last):
            return last
        time.sleep(0.05)
    raise AssertionError(f"No se cumplió la condición. Último estado: {last}")


@pytest.fixture
def client(env):
    app = create_app(env)
    with TestClient(app) as c:
        yield c


def test_bootstrap_snapshot_and_marker_sheet(client: TestClient):
    st = wait_state(client, lambda s: s["tracking"]["detected"])
    assert st["camera"]["is_sim"] is True and st["camera"]["online"] is True
    assert st["tracking"]["pose"]["x"] == pytest.approx(0.45, abs=0.04)

    boot = client.get("/api/bootstrap").json()
    assert set(["version", "auth_required", "settings", "state", "calibration", "zones", "route", "schedules", "history"]).issubset(boot)
    assert boot["auth_required"] is False
    cal = boot["calibration"]["calibration"]
    assert cal["width_m"] == 5.0 and cal["height_m"] == 3.0
    assert len(cal["homography_floor_to_pixel"]) == 3
    assert [z["id"] for z in boot["zones"]] == ["sala", "comedor", "planta"]
    assert boot["settings"]["camera_source"] == "sim"
    assert boot["settings"]["ha_token"] == "" and boot["settings"]["ha_token_set"] is False
    assert boot["route"] is None

    snap = client.get("/api/snapshot?overlay=1")
    assert snap.status_code == 200 and snap.headers["content-type"] == "image/jpeg"
    assert snap.content[:2] == b"\xff\xd8" and len(snap.content) > 10_000
    raw = client.get("/api/snapshot?overlay=0")
    assert raw.status_code == 200 and raw.content != snap.content

    sheet = client.get("/api/marker/sheet.png")
    assert sheet.status_code == 200 and sheet.headers["content-type"] == "image/png"
    assert sheet.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert sheet.headers["X-ArUco-Dictionary"] == "DICT_4X4_50"
    assert client.get("/api/marker/sheet.png?marker_id=99").status_code == 422
    big = client.get("/api/marker/sheet.png?marker_id=0&size_cm=18")
    assert big.status_code == 200 and big.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get("/api/marker/sheet.png?marker_id=0&size_cm=25").status_code == 422
    assert client.get("/api/marker/sheet.png?marker_id=0&size_cm=6").status_code == 422

    health = client.get("/health")
    assert health.status_code == 200 and health.json()["healthy"] is True


def test_manual_commands_validation_and_cooldown(client: TestClient):
    st = wait_state(client, lambda s: s["tracking"]["detected"])
    x0 = st["tracking"]["pose"]["x"]

    r = client.post("/api/commands", json={"action": "forward"})
    assert r.status_code == 200 and r.json()["ok"] is True
    r2 = client.post("/api/commands", json={"action": "turn_left"})
    assert r2.status_code == 429 and r2.json()["status"] == "cooldown"
    assert "Retry-After" in r2.headers

    bad = client.post("/api/commands", json={"action": "despegar"})
    assert bad.status_code == 422 and bad.json()["status"] == "unknown_action"

    time.sleep(0.45)
    r3 = client.post("/api/commands", json={"action": "turn_left"})
    assert r3.status_code == 200 and r3.json()["ok"] is True
    st2 = wait_state(
        client,
        lambda s: s["tracking"]["detected"]
        and s["tracking"]["pose"]["x"] > x0 + 0.05
        and abs(s["tracking"]["pose"]["yaw_deg"]) > 5.0,
    )
    assert st2["tracking"]["pose"]["yaw_deg"] < 0.0  # giró a la izquierda
    log = st2["command_log"]
    assert log[0]["action"] == "turn_left" and log[0]["source"] == "manual"
    assert st2["last_command"]["action"] == "turn_left"


def test_zones_crud_validation_and_route_preview(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    zones = client.get("/api/zones").json()["zones"]

    # Solapamiento de zonas de limpieza
    overlapping = zones + [
        {"id": "extra", "name": "Extra", "type": "clean", "color": "#60a5fa", "points": [[1.0, 1.0], [1.8, 1.0], [1.8, 1.8], [1.0, 1.8]]}
    ]
    r = client.put("/api/zones", json={"zones": overlapping})
    assert r.status_code == 422 and "solapan" in r.json()["detail"]

    # Fuera del área calibrada
    outside = zones + [
        {"id": "fuera", "name": "Fuera", "type": "avoid", "color": "#ef4444", "points": [[4.8, 2.5], [5.5, 2.5], [5.5, 2.9], [4.8, 2.9]]}
    ]
    r = client.put("/api/zones", json={"zones": outside})
    assert r.status_code == 422 and "fuera del área" in r.json()["detail"].replace("sale del", "fuera del")

    # Polígono inválido (autointersección)
    bowtie = [{"id": "x", "name": "Lazo", "type": "clean", "color": "#ff8a3d", "points": [[0.5, 0.5], [2.0, 2.0], [2.0, 0.5], [0.5, 2.0]]}]
    r = client.put("/api/zones", json={"zones": bowtie})
    assert r.status_code == 422

    # Zona válida renombrada y sin duplicados de id
    zones[0]["name"] = "Sala principal"
    r = client.put("/api/zones", json={"zones": zones})
    assert r.status_code == 200
    saved = r.json()["zones"]
    assert saved[0]["name"] == "Sala principal" and len(saved) == 3

    # Planificación
    assert client.post("/api/route/plan", json={"zone_ids": []}).status_code == 422
    assert client.post("/api/route/plan", json={"zone_ids": ["planta"]}).status_code == 422
    r = client.post("/api/route/plan", json={"zone_ids": ["sala", "comedor"]})
    assert r.status_code == 200
    route = r.json()["route"]
    assert route["active"] is False and route["start_source"] == "robot"
    assert route["stats"]["lanes"] == 7 and route["stats"]["zones"] == 2
    assert route["waypoints"] and route["lane_segments"]
    current = client.get("/api/route").json()["route"]
    assert current["id"] == route["id"] and current["active"] is False
    st = client.get("/api/state").json()
    assert st["route"]["id"] == route["id"] and st["route"]["active"] is False

    # Editar zonas invalida la vista previa.
    zones[1]["name"] = "Comedor nuevo"
    assert client.put("/api/zones", json={"zones": zones}).status_code == 200
    assert client.get("/api/route").json()["route"] is None


def test_mission_lifecycle_pause_resume_and_locks(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    r = client.put("/api/settings", json=fast_sim_settings())
    assert r.status_code == 200
    st = wait_state(client, lambda s: s["tracking"]["detected"] and not s["reconfiguring"])
    assert st["camera"]["stream_id"] >= 1

    r = client.post("/api/missions", json={"zone_ids": ["sala", "comedor"]})
    assert r.status_code == 201, r.text
    mission = r.json()["mission"]
    assert mission["state"] == "running" and mission["waypoints_total"] == 14
    route = client.get("/api/route").json()["route"]
    assert route["active"] is True and route["mission_id"] == mission["id"]

    # Bloqueos mientras hay misión activa (el control manual sí está permitido).
    assert client.post("/api/missions", json={"zone_ids": ["sala"]}).status_code == 409
    zones = client.get("/api/zones").json()["zones"]
    assert client.put("/api/zones", json={"zones": zones}).status_code == 409
    assert client.put("/api/settings", json={"lane_spacing_m": 0.4}).status_code == 409
    assert client.post("/api/route/plan", json={"zone_ids": ["sala"]}).status_code == 409

    # Pausa / reanudación.
    r = client.post("/api/missions/pause")
    assert r.status_code == 200 and r.json()["mission"]["state"] == "paused"
    time.sleep(0.25)
    paused = client.get("/api/state").json()["mission"]
    assert paused["state"] == "paused" and paused["active"] is True
    assert paused["pause_reason"] == "user"
    r = client.post("/api/missions/resume")
    assert r.status_code == 200 and r.json()["mission"]["state"] == "running"

    # Completar.
    deadline = time.monotonic() + 40.0
    final = None
    while time.monotonic() < deadline:
        final = client.get("/api/state").json()["mission"]
        if final["state"] in ("completed", "aborted", "error"):
            break
        time.sleep(0.1)
    assert final is not None and final["state"] == "completed", final
    assert final["progress_pct"] == 100.0 and final["coverage_pct"] == 100.0
    assert final["lanes_done"] == final["lanes_total"] == 7
    assert final["dock_status"] == "sent"
    assert final["last_error"] is None

    history = client.get("/api/history").json()
    assert history["stats"]["total"] == 1 and history["stats"]["completed"] == 1
    row = history["items"][0]
    assert row["status"] == "completed" and row["source"] == "web"
    assert row["waypoints"] == 14 and row["duration_s"] > 0
    assert client.get("/api/route").json()["route"] is None

    # Al terminar se pueden volver a usar los controles manuales.
    time.sleep(0.3)
    r = client.post("/api/commands", json={"action": "forward"})
    assert r.status_code == 200, r.text


def test_manual_control_is_available_during_mission(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    r = client.put(
        "/api/settings",
        json={
            **fast_sim_settings(),
            "cleaning_mode": "spot",
            "spot_clean_duration_min": 5,
            "auto_dock_on_complete": True,
        },
    )
    assert r.status_code == 200
    wait_state(client, lambda s: s["tracking"]["detected"] and not s["reconfiguring"])

    r = client.post("/api/missions", json={"zone_ids": []})
    assert r.status_code == 201 and r.json()["mission"]["state"] == "running"

    # Un comando manual durante la misión la pausa y se ejecuta igualmente.
    r = client.post("/api/commands", json={"action": "forward"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["action"] == "forward"
    st = wait_state(client, lambda s: s["mission"]["state"] == "paused")
    assert st["mission"]["pause_reason"] == "manual"
    log = client.get("/api/state").json()["command_log"]
    assert any(e["action"] == "forward" and e["source"] == "manual" for e in log)

    # Con la misión en pausa también se puede mover la barredora manualmente.
    time.sleep(0.35)
    r = client.post("/api/commands", json={"action": "turn_left"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    # Y después reanudar la misión.
    r = client.post("/api/missions/resume")
    assert r.status_code == 200 and r.json()["mission"]["state"] == "running"
    client.post("/api/missions/abort")


def test_emergency_stop_aborts_and_pause_blocks_controls(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    client.put("/api/settings", json=fast_sim_settings())
    wait_state(client, lambda s: s["tracking"]["detected"] and not s["reconfiguring"])
    r = client.post("/api/missions", json={"zone_ids": ["sala"]})
    assert r.status_code == 201
    mid = r.json()["mission"]["id"]
    r = client.post("/api/emergency-stop")
    assert r.status_code == 200
    data = r.json()
    assert data["aborted"] is True
    assert data["mission"]["state"] == "aborted" and data["mission"]["active"] is False
    assert "emergencia" in data["mission"]["message"].lower()
    assert data["command"]["action"] == "pause" and data["command"]["source"] == "emergency"
    history = client.get("/api/history").json()
    assert history["items"][0]["id"] == mid and history["items"][0]["status"] == "aborted"

    # Parada de emergencia sin misión activa: envía pausa igualmente.
    time.sleep(0.35)
    r = client.post("/api/emergency-stop")
    assert r.status_code == 200 and r.json()["aborted"] is False
    assert r.json()["command"]["action"] == "pause"

    # La misión ya terminó (abortada): pausar devuelve conflicto y abortar no hace nada.
    assert client.post("/api/missions/pause").status_code == 409
    assert client.post("/api/missions/abort").json()["aborted"] is False


def test_cancel_mission_sends_dock_to_base(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    r = client.post("/api/missions", json={"zone_ids": ["sala"]})
    assert r.status_code == 201, r.text
    mid = r.json()["mission"]["id"]
    r = client.post("/api/missions/abort")
    assert r.status_code == 200
    data = r.json()
    assert data["aborted"] is True
    mission = data["mission"]
    assert mission["state"] == "aborted" and mission["active"] is False
    assert mission["dock_status"] == "sent"
    assert "base" in mission["message"].lower()
    st = client.get("/api/state").json()
    assert st["command_log"][0]["action"] == "dock"
    assert st["command_log"][0]["source"] == "user_abort"
    history = client.get("/api/history").json()
    assert history["items"][0]["id"] == mid and history["items"][0]["status"] == "aborted"


def test_spot_cleaning_mode_starts_with_spot_and_docks(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    r = client.put(
        "/api/settings",
        json={
            **fast_sim_settings(),
            "cleaning_mode": "spot",
            "spot_clean_duration_min": 0.1,
            "auto_dock_on_complete": True,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["spot_clean_duration_min"] == 0.1
    wait_state(client, lambda s: s["tracking"]["detected"] and not s["reconfiguring"])
    assert client.post("/api/route/plan", json={"zone_ids": ["sala"]}).status_code == 422
    r = client.post("/api/missions", json={"zone_ids": []})
    assert r.status_code == 201, r.text
    mission = r.json()["mission"]
    assert mission["mode"] == "spot" and mission["state"] == "running"
    assert r.json()["route"] is None
    st = client.get("/api/state").json()
    assert st["command_log"][0]["action"] == "spot"

    deadline = time.monotonic() + 15.0
    final = None
    while time.monotonic() < deadline:
        final = client.get("/api/state").json()["mission"]
        if final["state"] == "completed":
            break
        time.sleep(0.1)
    assert final is not None and final["state"] == "completed", final
    assert final["dock_status"] == "sent"
    log = client.get("/api/state").json()["command_log"]
    actions = [e["action"] for e in log if e["source"] in ("mission", "guard")]
    assert "spot" in actions and "dock" in actions and "forward" not in actions


def test_calibration_validation_and_update(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    bad = client.put(
        "/api/calibration",
        json={
            "corner_pixels": [[80, 60], [880, 60], [80, 480], [880, 480]],
            "width_m": 4.0,
            "height_m": 2.5,
        },
    )
    assert bad.status_code == 422

    outside = client.put(
        "/api/calibration",
        json={
            "corner_pixels": [[-30, 40], [950, 40], [950, 500], [-30, 500]],
            "width_m": 4.0,
            "height_m": 2.5,
        },
    )
    assert outside.status_code == 422 and "dentro de la imagen" in outside.json()["detail"]

    ok = client.put(
        "/api/calibration",
        json={
            "corner_pixels": [[80, 50], [880, 50], [880, 490], [80, 490]],
            "width_m": 4.2,
            "height_m": 2.4,
        },
    )
    assert ok.status_code == 200
    cal = ok.json()["calibration"]
    assert cal["width_m"] == 4.2 and cal["height_m"] == 2.4
    assert cal["corner_pixels"][2] == [880.0, 490.0]
    # El tracker sigue detectando el marcador con la nueva calibración.
    st = wait_state(client, lambda s: s["tracking"]["detected"])
    pose = st["tracking"]["pose"]
    assert 0.0 < pose["x"] < 4.2 and 0.0 < pose["y"] < 2.4


def test_settings_validation_and_secret_handling(client: TestClient):
    r = client.put("/api/settings", json={"lane_spacing_m": 0.01})
    assert r.status_code == 422
    assert client.put("/api/settings", json={"campo_raro": 1}).status_code == 422
    assert client.put("/api/settings", json={"timezone": "Marte/Olympus"}).status_code == 422

    r = client.put(
        "/api/settings",
        json={
            "marker_id": 7,
            "ha_token": "token-secreto",
            "esp32_token": "esp-secreto",
            "lane_spacing_m": 0.35,
            "ha_commands": {
                "forward": {"domain": "script", "service": "turn_on", "data": {"entity_id": "script.adelante"}}
            },
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["marker_id"] == 7 and data["ha_token"] == "" and data["ha_token_set"] is True
    assert data["esp32_token"] == "" and data["esp32_token_set"] is True
    assert data["ha_commands"]["forward"]["data"]["entity_id"] == "script.adelante"

    # El token vacío no borra el guardado; __CLEAR__ sí.
    r = client.put("/api/settings", json={"marker_id": 2, "ha_token": ""})
    assert r.status_code == 200
    assert r.json()["ha_token_set"] is True and r.json()["marker_id"] == 2
    r = client.put("/api/settings", json={"ha_token": "__CLEAR__"})
    assert r.json()["ha_token_set"] is False

    # El marcador simulado cambia con el ID y vuelve a detectarse.
    r = client.put("/api/settings", json={"marker_id": 5})
    assert r.status_code == 200
    st = wait_state(client, lambda s: s["tracking"]["detected"] and not s["reconfiguring"])
    assert st["tracking"]["pose"]["x"] == pytest.approx(0.45, abs=0.05)

    bad_map = client.put("/api/settings", json={"ha_commands": {"forward": {"service": "turn_on"}}})
    assert bad_map.status_code == 422


def test_alert_test_endpoint_and_evolution_secret(client: TestClient, monkeypatch):
    wait_state(client, lambda s: s["tracking"]["detected"])
    assert client.post("/api/alerts/test").status_code == 422

    r = client.put(
        "/api/settings",
        json={
            "evolution_enabled": True,
            "evolution_url": "https://evolution.example.com/",
            "evolution_api_key": "evo-secreto",
            "evolution_instance": "barredora",
            "evolution_recipients": "5215512345678",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["evolution_enabled"] is True
    assert data["evolution_url"] == "https://evolution.example.com"
    assert data["evolution_api_key"] == "" and data["evolution_api_key_set"] is True
    wait_state(client, lambda s: not s["reconfiguring"] and s["tracking"]["detected"])

    from app.alerts import AlertResult

    class Fake:
        ready = True

        def __init__(self) -> None:
            self.texts: list[str] = []

        def send_text(self, text: str) -> AlertResult:
            self.texts.append(text)
            return AlertResult(True, "Alerta enviada a 1 destinatario.", 1, 0)

        def close(self) -> None:
            pass

    fake = Fake()
    ctrl = client.app.state.controller
    monkeypatch.setattr(ctrl, "_build_notifier", lambda settings: fake)
    r = client.post("/api/alerts/test")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["sent"] == 1
    assert fake.texts and "Prueba de alertas" in fake.texts[0]
    assert client.get("/api/state").json()["alerts"]["configured"] is True

    # Vacío conserva la API key; __CLEAR__ la borra.
    r = client.put("/api/settings", json={"evolution_api_key": ""})
    assert r.status_code == 200 and r.json()["evolution_api_key_set"] is True
    r = client.put("/api/settings", json={"evolution_api_key": "__CLEAR__"})
    assert r.status_code == 200 and r.json()["evolution_api_key_set"] is False


def test_schedules_crud_and_validation(client: TestClient):
    wait_state(client, lambda s: s["tracking"]["detected"])
    assert client.get("/api/schedules").json() == {"schedules": []}
    assert client.post("/api/schedules", json={"name": "X", "time": "25:00", "days": [0], "zone_ids": ["sala"]}).status_code == 422
    assert client.post("/api/schedules", json={"name": "X", "time": "09:00", "days": [], "zone_ids": ["sala"]}).status_code == 422
    assert client.post("/api/schedules", json={"name": "X", "time": "09:00", "days": [0], "zone_ids": ["planta"]}).status_code == 422

    r = client.post(
        "/api/schedules",
        json={"name": "Limpieza diaria", "time": "09:30", "days": [0, 1, 2, 3, 4], "zone_ids": ["sala"], "enabled": True},
    )
    assert r.status_code == 201, r.text
    sched = r.json()
    sid = sched["id"]
    assert sched["days"] == [0, 1, 2, 3, 4] and sched["zones"][0]["id"] == "sala"
    assert sched["next_run"] is not None

    r = client.put(f"/api/schedules/{sid}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["next_run"] is None
    r = client.put(f"/api/schedules/{sid}", json={"time": "18:45", "enabled": True, "zone_ids": ["sala", "comedor"]})
    assert r.status_code == 200 and r.json()["time"] == "18:45" and len(r.json()["zone_ids"]) == 2
    assert client.put("/api/schedules/9999", json={"name": "No"}).status_code == 404

    # Ejecutar ahora inicia una misión con las zonas del horario.
    client.put("/api/settings", json=fast_sim_settings())
    wait_state(client, lambda s: s["tracking"]["detected"] and not s["reconfiguring"])
    r = client.post(f"/api/schedules/{sid}/run")
    assert r.status_code == 200, r.text
    assert r.json()["mission"]["state"] == "running" and r.json()["mission"]["source"] == "schedule"
    assert client.get("/api/schedules").json()["schedules"][0]["last_run_at"] is not None
    client.post("/api/emergency-stop")

    assert client.delete(f"/api/schedules/{sid}").status_code == 200
    assert client.delete(f"/api/schedules/{sid}").status_code == 404
    assert client.get("/api/schedules").json() == {"schedules": []}


def test_auth_required_when_password_configured(tmp_path):
    env = make_env(tmp_path, app_password="s3cr3t")
    app = create_app(env)
    with TestClient(app) as c:
        assert c.get("/health").status_code in (200, 503)
        status = c.get("/api/auth/status").json()
        assert status == {"auth_required": True, "authenticated": False}
        assert c.get("/api/state").status_code == 401
        assert c.get("/api/bootstrap").status_code == 401
        assert c.get("/api/snapshot").status_code == 401
        assert c.get("/api/stream").status_code == 401
        assert c.get("/").status_code in (200, 503)  # la SPA es pública; los datos no

        assert c.post("/api/auth/login", json={"password": "mala"}).status_code == 401
        r = c.post("/api/auth/login", json={"password": "s3cr3t"})
        assert r.status_code == 200 and r.json()["authenticated"] is True
        assert "barredora_session" in r.cookies
        assert c.get("/api/auth/status").json() == {"auth_required": True, "authenticated": True}
        assert c.get("/api/state").status_code == 200
        assert c.get("/api/bootstrap").status_code == 200
        assert c.get("/api/snapshot").status_code in (200, 503)

        assert c.post("/api/auth/logout").status_code == 200
        assert c.get("/api/state").status_code == 401

        # Fuerza bruta: tras varios fallos se bloquea temporalmente.
        for _ in range(8):
            c.post("/api/auth/login", json={"password": "mala"})
        blocked = c.post("/api/auth/login", json={"password": "s3cr3t"})
        assert blocked.status_code == 429 and "Retry-After" in blocked.headers
