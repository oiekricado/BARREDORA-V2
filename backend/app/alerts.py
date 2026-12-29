"""Alertas de pausa de limpieza mediante Evolution API (WhatsApp)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

_RECIPIENT_SPLIT = re.compile(r"[,;\n]+")
_RECIPIENT_CLEAN = re.compile(r"[\s\-().]")

_MODE_LABELS = {
    "route": "Ruta por zonas",
    "auto_guard": "AUTO supervisado",
    "spot": "Limpieza por punto",
}
_PAUSE_REASON_LABELS = {
    "marker_lost": "Marcador ArUco perdido (pausa de seguridad)",
    "user": "Pausada por el usuario",
}


@dataclass
class AlertResult:
    ok: bool
    detail: str
    sent: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_recipient(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if "@" in raw:
        # JIDs de grupo o contacto (p. ej. 120363...@g.us)
        return raw.replace(" ", "")
    cleaned = _RECIPIENT_CLEAN.sub("", raw).lstrip("+")
    return cleaned


def parse_recipients(raw: str | Sequence[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        candidates = _RECIPIENT_SPLIT.split(raw)
    else:
        candidates = []
        for item in raw:
            candidates.extend(_RECIPIENT_SPLIT.split(str(item)))
    seen: set[str] = set()
    result: list[str] = []
    for candidate in candidates:
        normalized = normalize_recipient(candidate)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result


def _format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _local_time(timezone_name: str, now: datetime | None) -> datetime:
    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except Exception:
        tz = timezone.utc
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(tz)


def format_pause_alert(
    snapshot: Mapping[str, Any],
    *,
    timezone_name: str = "America/Mexico_City",
    now: datetime | None = None,
) -> str:
    mode = str(snapshot.get("mode") or "")
    reason = str(snapshot.get("pause_reason") or "user")
    mode_label = _MODE_LABELS.get(mode, "Misión de limpieza")
    reason_label = _PAUSE_REASON_LABELS.get(reason, reason)
    lines = [
        "⚠️ *Barredora OS* — Limpieza en pausa",
        f"Motivo: {reason_label}",
        f"Misión: #{snapshot.get('id', '?')} · {mode_label}",
    ]
    message = str(snapshot.get("message") or "").strip()
    if message:
        lines.append(f"Detalle: {message}")
    lines.extend(
        [
            f"Tiempo transcurrido: {_format_duration(float(snapshot.get('elapsed_s') or 0.0))}",
            f"Hora: {_local_time(timezone_name, now).strftime('%d/%m/%Y %H:%M:%S')}",
        ]
    )
    return "\n".join(lines)


def format_test_alert(
    *,
    timezone_name: str = "America/Mexico_City",
    now: datetime | None = None,
) -> str:
    return "\n".join(
        [
            "✅ *Barredora OS* — Prueba de alertas",
            "Las alertas de pausa de limpieza por Evolution API están funcionando.",
            f"Hora: {_local_time(timezone_name, now).strftime('%d/%m/%Y %H:%M:%S')}",
        ]
    )


class EvolutionNotifier:
    """Cliente mínimo para enviar mensajes de texto con Evolution API.

    Endpoint usado: ``POST {base_url}/message/sendText/{instance}`` con cabecera
    ``apikey``. Si la instancia responde 400/422 al formato actual, reintenta con
    el formato legado ``textMessage.text``.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        instance: str,
        recipients: str | Sequence[str] | None,
        *,
        timeout: float = 8.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.instance = (instance or "").strip()
        self.recipients = parse_recipients(recipients)
        self.timeout = max(1.0, float(timeout))
        self._client = httpx.Client(timeout=self.timeout, transport=transport)

    @property
    def ready(self) -> bool:
        return bool(self.base_url and self.api_key and self.instance and self.recipients)

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    def _endpoint(self) -> str:
        return f"{self.base_url}/message/sendText/{quote(self.instance, safe='')}"

    @staticmethod
    def _response_snippet(response: httpx.Response) -> str:
        return (response.text or "").strip().replace("\n", " ")[:220]

    def _send_one(self, recipient: str, text: str) -> tuple[bool, str]:
        url = self._endpoint()
        headers = {"apikey": self.api_key}
        payload = {"number": recipient, "text": text}
        try:
            response = self._client.post(url, headers=headers, json=payload)
            if response.status_code in (400, 422):
                snippet = self._response_snippet(response)
                # Solo reintentar con el formato legado si la API pide
                # explícitamente `textMessage`; otros 400 (número inválido,
                # instancia inexistente, etc.) deben mostrar el error real.
                if "textmessage" in snippet.lower():
                    legacy = self._client.post(
                        url,
                        headers=headers,
                        json={"number": recipient, "textMessage": {"text": text}},
                    )
                    if legacy.status_code < 400:
                        return True, ""
                    legacy_snippet = self._response_snippet(legacy)
                    return False, (
                        f"Evolution API respondió {response.status_code}: {snippet}"
                        f" · reintento textMessage → {legacy.status_code}: {legacy_snippet}"
                    )
        except httpx.TimeoutException:
            return False, "Evolution API no respondió a tiempo."
        except httpx.HTTPError as exc:
            return False, f"No se pudo conectar con Evolution API ({type(exc).__name__})."
        if response.status_code >= 400:
            snippet = self._response_snippet(response)
            return False, (
                f"Evolution API respondió {response.status_code}"
                + (f": {snippet}" if snippet else "")
            )
        return True, ""

    def send_text(self, text: str) -> AlertResult:
        if not self.ready:
            return AlertResult(
                False,
                "Configura URL, API key, instancia y al menos un destinatario de Evolution API.",
            )
        sent = 0
        errors: list[str] = []
        for recipient in self.recipients:
            ok, detail = self._send_one(recipient, text)
            if ok:
                sent += 1
            else:
                errors.append(f"{recipient}: {detail}")
        failed = len(errors)
        if sent == 0:
            return AlertResult(False, errors[0] if errors else "No se pudo enviar la alerta.", 0, failed, errors)
        detail = (
            f"Alerta enviada a {sent} destinatario{'s' if sent != 1 else ''}."
            if failed == 0
            else f"Alerta enviada a {sent} de {len(self.recipients)}; falló: {'; '.join(errors)}"
        )
        return AlertResult(True, detail, sent, failed, errors)
