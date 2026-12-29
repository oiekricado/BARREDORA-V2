from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx

from app.alerts import (
    AlertResult,
    EvolutionNotifier,
    format_pause_alert,
    format_test_alert,
    parse_recipients,
)
from tests.conftest import fast_sim_settings, wait_until


class FakeNotifier:
    def __init__(self) -> None:
        self.ready = True
        self.texts: list[str] = []
        self.closed = 0

    def send_text(self, text: str) -> AlertResult:
        self.texts.append(text)
        return AlertResult(True, "Alerta enviada a 1 destinatario.", 1, 0)

    def close(self) -> None:
        self.closed += 1


def test_parse_recipients_normalizes_and_deduplicates():
    assert parse_recipients("+52 155-1234-5678, 5215512345678; 120363123456789@g.us") == [
        "5215512345678",
        "120363123456789@g.us",
    ]
    assert parse_recipients(["521111", "521111, 522222"]) == ["521111", "522222"]
    assert parse_recipients("  ") == []


def test_evolution_notifier_sends_text_to_each_recipient():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"status": "success"})

    notifier = EvolutionNotifier(
        "https://evolution.example.com/",
        "evo-secret",
        "barredora",
        "5215511111111, 5215522222222",
        transport=httpx.MockTransport(handler),
    )
    try:
        result = notifier.send_text("Hola desde Barredora OS")
    finally:
        notifier.close()
    assert result.ok is True and result.sent == 2 and result.failed == 0
    assert len(captured) == 2
    assert captured[0].url.path == "/message/sendText/barredora"
    assert captured[0].headers["apikey"] == "evo-secret"
    assert json.loads(captured[0].content) == {
        "number": "5215511111111",
        "text": "Hola desde Barredora OS",
    }
    assert json.loads(captured[1].content)["number"] == "5215522222222"


def test_evolution_notifier_falls_back_to_legacy_payload():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "textMessage" not in body:
            return httpx.Response(400, json={"message": ["instance requires property \"textMessage\""]})
        return httpx.Response(201, json={"status": "success"})

    notifier = EvolutionNotifier(
        "https://evolution.example.com",
        "key",
        "barredora",
        "5215511111111",
        transport=httpx.MockTransport(handler),
    )
    try:
        result = notifier.send_text("Prueba legado")
    finally:
        notifier.close()
    assert result.ok is True and result.sent == 1
    assert len(calls) == 2
    assert calls[1] == {
        "number": "5215511111111",
        "textMessage": {"text": "Prueba legado"},
    }


def test_evolution_notifier_does_not_mask_non_schema_400_with_legacy_retry():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(
            400,
            json={"status": 400, "error": "Bad Request", "response": {"message": [["The number does not exist on WhatsApp"]]}},
        )

    notifier = EvolutionNotifier(
        "https://evolution.example.com",
        "key",
        "barredora",
        "3541248938",
        transport=httpx.MockTransport(handler),
    )
    try:
        result = notifier.send_text("Hola")
    finally:
        notifier.close()
    assert result.ok is False and result.failed == 1
    assert len(calls) == 1
    assert "does not exist on WhatsApp" in result.detail
    assert "textMessage" not in result.detail


def test_evolution_notifier_reports_http_and_configuration_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="fallo interno")

    notifier = EvolutionNotifier(
        "https://evolution.example.com",
        "key",
        "barredora",
        "5215511111111",
        transport=httpx.MockTransport(handler),
    )
    try:
        result = notifier.send_text("Hola")
    finally:
        notifier.close()
    assert result.ok is False and result.sent == 0 and result.failed == 1
    assert "500" in result.detail and "fallo interno" in result.detail

    unconfigured = EvolutionNotifier("", "key", "barredora", "")
    try:
        assert unconfigured.ready is False
        bad = unconfigured.send_text("Hola")
    finally:
        unconfigured.close()
    assert bad.ok is False and "Configura" in bad.detail


def test_format_pause_alert_includes_reason_mode_and_local_time():
    snapshot = {
        "id": 12,
        "mode": "spot",
        "pause_reason": "marker_lost",
        "message": "Marcador ArUco perdido: Punto en pausa por seguridad.",
        "elapsed_s": 125.0,
    }
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    text = format_pause_alert(snapshot, timezone_name="America/Mexico_City", now=now)
    assert "Limpieza en pausa" in text
    assert "Marcador ArUco perdido" in text
    assert "#12" in text and "Limpieza por punto" in text
    assert "02:05" in text
    assert "01/01/2026 21:04:05" in text
    assert "Detalle:" in text


def test_format_test_alert_and_result_dict():
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    text = format_test_alert(timezone_name="UTC", now=now)
    assert "Prueba de alertas" in text and "02/01/2026 03:04:05" in text
    result = AlertResult(True, "ok", 1, 0).to_dict()
    assert result == {"ok": True, "detail": "ok", "sent": 1, "failed": 0, "errors": []}


def test_controller_sends_evolution_alert_when_mission_is_paused(controller, monkeypatch):
    assert wait_until(lambda: controller.get_state()["tracking"]["detected"], timeout=4.0)
    fake = FakeNotifier()
    monkeypatch.setattr(controller, "_build_notifier", lambda settings: fake)
    controller.update_settings(
        {
            **fast_sim_settings(),
            "cleaning_mode": "spot",
            "spot_clean_duration_min": 5,
            "evolution_enabled": True,
            "evolution_url": "https://evolution.example.com",
            "evolution_api_key": "secreto",
            "evolution_instance": "barredora",
            "evolution_recipients": "5215511111111",
        }
    )
    assert wait_until(
        lambda: not controller.get_state()["reconfiguring"]
        and controller.get_state()["tracking"]["detected"],
        timeout=4.0,
    )
    mission = controller.start_mission([], source="web")
    controller.pause_mission()
    assert wait_until(lambda: len(fake.texts) == 1, timeout=3.0)
    alert = fake.texts[0]
    assert "Barredora OS" in alert and "Limpieza en pausa" in alert
    assert "Pausada por el usuario" in alert
    assert f"#{mission['id']}" in alert and "Limpieza por punto" in alert
    assert wait_until(lambda: (controller.get_state()["alerts"] or {}).get("last", {}).get("ok") is True, timeout=2.0)

    result = controller.send_test_alert()
    assert result["ok"] is True and result["sent"] == 1
    assert len(fake.texts) == 2 and "Prueba de alertas" in fake.texts[1]
    controller.abort_mission()
