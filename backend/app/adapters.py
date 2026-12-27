"""Adaptadores de salida IR y pasarela de comandos con cooldown y registro.

Backends:
  - sim: mueve la barredora del mundo simulado (o hace dry-run si no hay sim).
  - homeassistant: llama a servicios REST de Home Assistant (scripts, remote.send_command, etc.).
  - esp32: puente IR local por HTTP (firmware incluido en firmware/esp32_ir_bridge).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

import httpx

from .config import IR_ACTIONS, Settings

log = logging.getLogger(__name__)


class AdapterError(RuntimeError):
    """Error de envío con mensaje comprensible para el usuario."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class CommandResult:
    action: str
    status: str  # sent | cooldown | unknown_action | error
    ok: bool
    source: str = ""
    detail: str = ""
    retry_after: float = 0.0
    backend: str = ""
    at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BaseAdapter:
    name = "base"
    label = "Base"
    ready = True

    def send(self, action: str, repeat: int = 1) -> None:  # pragma: no cover - interfaz
        raise NotImplementedError

    def close(self) -> None:
        return None


class SimAdapter(BaseAdapter):
    name = "sim"

    def __init__(self, world: Any | None = None) -> None:
        self._world = world
        self.label = "Simulación" if world is not None else "Simulación (sin robot)"
        self.ready = True

    def send(self, action: str, repeat: int = 1) -> None:
        if self._world is None:
            return None
        ok, detail = self._world.command(action)
        if not ok:
            raise AdapterError(detail or "Movimiento bloqueado en la simulación.")
        return None


class HomeAssistantAdapter(BaseAdapter):
    name = "homeassistant"
    label = "Home Assistant"

    def __init__(
        self,
        base_url: str,
        token: str,
        commands: Mapping[str, Mapping[str, Any]],
        *,
        timeout: float = 5.0,
        verify_tls: bool = True,
        transport: Any | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        if self.base_url.endswith("/api"):
            self.base_url = self.base_url[: -len("/api")].rstrip("/")
        self._token = (token or "").strip()
        self.commands: dict[str, dict[str, Any]] = {
            str(k): dict(v) for k, v in (commands or {}).items() if str(k) in IR_ACTIONS and isinstance(v, Mapping)
        }
        self._timeout = float(timeout)
        self.verify_tls = bool(verify_tls)
        self.ready = bool(self.base_url and self._token and self.commands)
        self._client = httpx.Client(timeout=self._timeout, verify=self.verify_tls, transport=transport)

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    def _normalize(self, action: str) -> tuple[str, str, dict[str, Any]]:
        cfg = self.commands.get(action)
        if cfg is None:
            raise AdapterError(
                f"La acción «{action}» no está configurada en el mapa IR de Home Assistant."
            )
        domain = str(cfg.get("domain") or cfg.get("service_domain") or "").strip()
        service = str(cfg.get("service") or "").strip()
        if not domain or not service:
            raise AdapterError(f"La acción «{action}» no tiene 'domain' y 'service'.")
        data_raw = cfg.get("data") or {}
        data = dict(data_raw) if isinstance(data_raw, Mapping) else {}
        entity_id = cfg.get("entity_id")
        if entity_id and "entity_id" not in data:
            data["entity_id"] = entity_id
        return domain, service, data

    def send(self, action: str, repeat: int = 1) -> None:
        if not self.base_url:
            raise AdapterError("Configura la URL de Home Assistant en Ajustes → Control IR.")
        if not self._token:
            raise AdapterError("Falta el token de Home Assistant en Ajustes → Control IR.")
        domain, service, data = self._normalize(action)
        url = f"{self.base_url}/api/services/{domain}/{service}"
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        try:
            response = self._client.post(url, headers=headers, json=data)
        except httpx.TimeoutException as exc:
            raise AdapterError("Home Assistant no respondió a tiempo. Revisa la URL y la red.") from exc
        except httpx.HTTPError as exc:
            raise AdapterError(f"No se pudo conectar con Home Assistant ({type(exc).__name__}).") from exc
        if response.status_code >= 400:
            snippet = (response.text or "").strip().replace("\n", " ")[:180]
            if response.status_code in (401, 403):
                raise AdapterError("Home Assistant rechazó el token (401/403). Revisa el token.")
            raise AdapterError(
                f"Home Assistant respondió {response.status_code} al ejecutar {domain}.{service}"
                + (f": {snippet}" if snippet else "")
            )
        return None


class Esp32Adapter(BaseAdapter):
    name = "esp32"
    label = "Puente ESP32 IR"

    def __init__(
        self,
        base_url: str,
        token: str = "",
        *,
        timeout: float = 2.5,
        transport: Any | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self._token = (token or "").strip()
        self._timeout = float(timeout)
        self.ready = bool(self.base_url)
        self._client = httpx.Client(timeout=self._timeout, transport=transport)

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    def send(self, action: str, repeat: int = 1) -> None:
        if not self.base_url:
            raise AdapterError("Configura la URL del puente ESP32 en Ajustes → Control IR.")
        headers = {"X-Auth-Token": self._token} if self._token else {}
        try:
            response = self._client.post(
                f"{self.base_url}/ir",
                params={"action": action, "repeat": max(1, int(repeat))},
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise AdapterError("El puente ESP32 no respondió a tiempo.") from exc
        except httpx.HTTPError as exc:
            raise AdapterError(f"No se pudo conectar con el puente ESP32 ({type(exc).__name__}).") from exc
        if response.status_code == 404:
            raise AdapterError(f"El puente ESP32 no tiene aprendido el código IR de «{action}».")
        if response.status_code == 401:
            raise AdapterError("El puente ESP32 rechazó el token configurado.")
        if response.status_code >= 400:
            snippet = (response.text or "").strip().replace("\n", " ")[:180]
            raise AdapterError(
                f"El puente ESP32 respondió {response.status_code}"
                + (f": {snippet}" if snippet else "")
            )
        return None


def build_adapter(settings: Settings, sim_world: Any | None = None) -> BaseAdapter:
    if settings.ir_backend == "sim":
        return SimAdapter(sim_world)
    if settings.ir_backend == "homeassistant":
        return HomeAssistantAdapter(
            settings.ha_url,
            settings.ha_token,
            settings.ha_commands,
            verify_tls=settings.ha_verify_tls,
        )
    if settings.ir_backend == "esp32":
        return Esp32Adapter(settings.esp32_url, settings.esp32_token)
    raise AdapterError(f"Backend IR desconocido: {settings.ir_backend!r}")


class CommandGateway:
    """Serializa todos los envíos IR, aplica cooldown global y registra cada intento."""

    def __init__(
        self,
        adapter: BaseAdapter,
        cooldown_seconds: float = 0.25,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_result: Callable[[CommandResult], None] | None = None,
        log_size: int = 40,
    ) -> None:
        self._adapter = adapter
        self._cooldown = max(0.0, float(cooldown_seconds))
        self._clock = clock
        self._on_result = on_result
        self._lock = threading.RLock()
        self._last_attempt: float | None = None
        self._last_result: CommandResult | None = None
        self._log: deque[dict[str, Any]] = deque(maxlen=max(1, int(log_size)))
        self._next_log_id = 1
        self._closed = False

    @property
    def adapter(self) -> BaseAdapter:
        return self._adapter

    @property
    def backend_label(self) -> str:
        return getattr(self._adapter, "label", self._adapter.name)

    @property
    def ready(self) -> bool:
        return bool(getattr(self._adapter, "ready", True))

    def remaining_cooldown(self) -> float:
        with self._lock:
            if self._last_attempt is None or self._cooldown <= 0.0:
                return 0.0
            return max(0.0, self._cooldown - (self._clock() - self._last_attempt))

    def last_result(self) -> dict[str, Any] | None:
        with self._lock:
            return self._last_result.to_dict() if self._last_result is not None else None

    def log(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._log)

    def send(
        self,
        action: str,
        *,
        source: str = "manual",
        force: bool = False,
        repeat: int = 1,
    ) -> CommandResult:
        action = (action or "").strip().lower()
        if action not in IR_ACTIONS:
            return CommandResult(
                action=action,
                status="unknown_action",
                ok=False,
                source=source,
                detail=f"Acción desconocida: {action!r}",
                backend=self.backend_label,
                at=_utc_now_iso(),
            )

        with self._lock:
            if self._closed:
                return CommandResult(
                    action=action,
                    status="error",
                    ok=False,
                    source=source,
                    detail="El controlador se está reiniciando.",
                    backend=self.backend_label,
                    at=_utc_now_iso(),
                )
            now = self._clock()
            if not force and self._last_attempt is not None and self._cooldown > 0.0:
                elapsed = now - self._last_attempt
                if elapsed < self._cooldown - 1e-9:
                    return CommandResult(
                        action=action,
                        status="cooldown",
                        ok=False,
                        source=source,
                        detail="Espera un instante antes de enviar otro comando.",
                        retry_after=round(self._cooldown - elapsed, 3),
                        backend=self.backend_label,
                        at=_utc_now_iso(),
                    )

            # El cooldown también se aplica a intentos fallidos para no martillear el adaptador.
            self._last_attempt = now
            detail = "Comando enviado"
            ok = False
            status = "error"
            try:
                self._adapter.send(action, repeat=repeat)
                ok = True
                status = "sent"
                if isinstance(self._adapter, SimAdapter) and self._adapter._world is None:
                    detail = "Simulado (sin envío IR real)"
            except AdapterError as exc:
                detail = str(exc)
            except Exception as exc:  # pragma: no cover - salvaguarda
                log.exception("Error inesperado enviando comando %s", action)
                detail = f"Error inesperado del adaptador ({type(exc).__name__})."

            result = CommandResult(
                action=action,
                status=status,
                ok=ok,
                source=source,
                detail=detail,
                backend=self.backend_label,
                at=_utc_now_iso(),
            )
            self._last_result = result
            entry = {
                "id": self._next_log_id,
                "at": result.at,
                "action": action,
                "source": source,
                "status": status,
                "ok": ok,
                "detail": detail,
                "backend": result.backend,
            }
            self._next_log_id += 1
            self._log.appendleft(entry)
            callback = self._on_result
        if callback is not None:
            try:
                callback(result)
            except Exception:  # pragma: no cover
                log.exception("Error en callback de resultado de comando")
        return result

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._adapter.close()
        except Exception:
            pass
