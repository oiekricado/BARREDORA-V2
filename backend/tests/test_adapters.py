from __future__ import annotations

import json

import httpx
import pytest

from app.adapters import (
    AdapterError,
    BaseAdapter,
    CommandGateway,
    Esp32Adapter,
    HomeAssistantAdapter,
    SimAdapter,
)


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class RecordingAdapter(BaseAdapter):
    name = "fake"
    label = "Fake"

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail = fail
        self.ready = True

    def send(self, action: str, repeat: int = 1) -> None:
        self.calls.append((action, repeat))
        if self.fail:
            raise AdapterError("fallo simulado")


def test_gateway_enforces_global_cooldown_and_logs():
    clock = FakeClock()
    adapter = RecordingAdapter()
    gateway = CommandGateway(adapter, cooldown_seconds=1.0, clock=clock)

    r1 = gateway.send("forward", source="manual")
    assert r1.ok and r1.status == "sent" and adapter.calls == [("forward", 1)]
    assert gateway.remaining_cooldown() == pytest.approx(1.0)

    clock.advance(0.4)
    r2 = gateway.send("turn_left", source="mission")
    assert r2.status == "cooldown" and not r2.ok
    assert r2.retry_after == pytest.approx(0.6)
    assert len(adapter.calls) == 1
    # Un rechazo por cooldown no ensucia el registro.
    assert len(gateway.log()) == 1

    clock.advance(0.6)
    r3 = gateway.send("turn_left", source="mission")
    assert r3.ok and len(adapter.calls) == 2

    # force ignora el cooldown (parada de emergencia).
    r4 = gateway.send("pause", source="emergency", force=True)
    assert r4.ok and adapter.calls[-1] == ("pause", 1)

    log = gateway.log()
    assert [entry["action"] for entry in log] == ["pause", "turn_left", "forward"]
    assert log[0]["source"] == "emergency"
    assert gateway.last_result()["action"] == "pause"

    unknown = gateway.send("fly", source="manual")
    assert unknown.status == "unknown_action" and not unknown.ok


def test_gateway_failed_attempt_still_applies_cooldown():
    clock = FakeClock()
    adapter = RecordingAdapter(fail=True)
    gateway = CommandGateway(adapter, cooldown_seconds=2.0, clock=clock)
    r1 = gateway.send("forward")
    assert not r1.ok and r1.status == "error" and "fallo simulado" in r1.detail
    r2 = gateway.send("forward")
    assert r2.status == "cooldown"
    assert len(adapter.calls) == 1
    assert gateway.log()[0]["ok"] is False


def test_sim_adapter_moves_world_and_reports_blocked():
    class World:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def command(self, action: str):
            self.calls.append(action)
            if action == "dock":
                return False, "Pared de la habitación"
            return True, "ok"

    world = World()
    adapter = SimAdapter(world)
    adapter.send("forward")
    assert world.calls == ["forward"]
    with pytest.raises(AdapterError, match="Pared"):
        adapter.send("dock")
    dry = SimAdapter(None)
    dry.send("forward")  # no falla: dry-run


def test_home_assistant_adapter_builds_service_call():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=[])

    transport = httpx.MockTransport(handler)
    commands = {
        "forward": {
            "domain": "remote",
            "service": "send_command",
            "data": {"entity_id": "remote.barredora", "command": "adelante"},
        },
        "dock": {
            "service_domain": "script",
            "service": "turn_on",
            "entity_id": "script.barredora_base",
            "data": {},
        },
    }
    adapter = HomeAssistantAdapter("http://ha.local:8123/api/", "tok123", commands, transport=transport)
    adapter.send("forward")
    adapter.send("dock")
    adapter.close()

    assert len(captured) == 2
    first, second = captured
    assert str(first.url) == "http://ha.local:8123/api/services/remote/send_command"
    assert first.headers["Authorization"] == "Bearer tok123"
    assert json.loads(first.content) == {"entity_id": "remote.barredora", "command": "adelante"}
    assert str(second.url) == "http://ha.local:8123/api/services/script/turn_on"
    assert json.loads(second.content) == {"entity_id": "script.barredora_base"}


def test_home_assistant_adapter_reports_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/unauthorized"):
            return httpx.Response(401, text="Unauthorized")
        if request.url.path.endswith("/send_command"):
            return httpx.Response(400, text="missing command")
        raise httpx.ConnectError("sin conexión", request=request)

    transport = httpx.MockTransport(handler)
    commands = {
        "forward": {"domain": "remote", "service": "send_command", "data": {}},
        "pause": {"domain": "remote", "service": "unauthorized", "data": {}},
        "dock": {"domain": "remote", "service": "connect_error", "data": {}},
    }
    adapter = HomeAssistantAdapter("http://ha.local:8123", "tok", commands, transport=transport)
    with pytest.raises(AdapterError, match="400"):
        adapter.send("forward")
    with pytest.raises(AdapterError, match="token"):
        adapter.send("pause")
    with pytest.raises(AdapterError, match="No se pudo conectar"):
        adapter.send("dock")
    with pytest.raises(AdapterError, match="no está configurada"):
        adapter.send("auto")
    adapter.close()

    no_token = HomeAssistantAdapter("http://ha.local:8123", "", commands)
    with pytest.raises(AdapterError, match="token"):
        no_token.send("forward")
    no_token.close()

    no_url = HomeAssistantAdapter("", "tok", commands)
    with pytest.raises(AdapterError, match="URL"):
        no_url.send("forward")
    no_url.close()


def test_esp32_adapter_calls_bridge_with_token():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.params.get("action") == "auto":
            return httpx.Response(404, text="not learned")
        return httpx.Response(200, json={"ok": True})

    adapter = Esp32Adapter("http://192.168.1.60", "secret", transport=httpx.MockTransport(handler))
    adapter.send("forward", repeat=2)
    assert len(captured) == 1
    req = captured[0]
    assert req.url.path == "/ir"
    assert req.url.params["action"] == "forward" and req.url.params["repeat"] == "2"
    assert req.headers["X-Auth-Token"] == "secret"
    with pytest.raises(AdapterError, match="no tiene aprendido"):
        adapter.send("auto")
    adapter.close()

    empty = Esp32Adapter("", "", transport=httpx.MockTransport(handler))
    with pytest.raises(AdapterError, match="URL"):
        empty.send("forward")
    empty.close()
