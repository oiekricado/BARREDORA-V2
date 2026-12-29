"""Configuración de la aplicación.

Las variables de entorno definen los valores iniciales (y secretos del servidor).
La configuración editable desde la web se guarda en SQLite y sobrevive a reinicios.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

IR_ACTIONS: tuple[str, ...] = (
    "forward",
    "backward",
    "turn_left",
    "turn_right",
    "pause",
    "dock",
    "auto",
    "spot",
    "edge",
)

IR_ACTION_LABELS: dict[str, str] = {
    "forward": "Avanzar",
    "backward": "Retroceder",
    "turn_left": "Girar a la izquierda",
    "turn_right": "Girar a la derecha",
    "pause": "Play / Pausa",
    "dock": "Volver a la base",
    "auto": "Limpieza AUTO",
    "spot": "Limpieza por punto",
    "edge": "Limpieza de borde",
}

IR_BACKENDS: tuple[str, ...] = ("sim", "homeassistant", "esp32")


def default_ha_commands() -> dict[str, Any]:
    """Mapa de ejemplo: un script de Home Assistant por acción.

    Es la forma más robusta de reutilizar el control IR de Smart Life a través
    de Home Assistant. El usuario puede editar el JSON desde la web.
    """
    scripts = {
        "forward": "script.barredora_adelante",
        "backward": "script.barredora_atras",
        "turn_left": "script.barredora_izquierda",
        "turn_right": "script.barredora_derecha",
        "pause": "script.barredora_pausa",
        "dock": "script.barredora_base",
        "auto": "script.barredora_auto",
        "spot": "script.barredora_punto",
        "edge": "script.barredora_borde",
    }
    return {
        action: {
            "domain": "script",
            "service": "turn_on",
            "data": {"entity_id": entity},
        }
        for action, entity in scripts.items()
    }


class Settings(BaseModel):
    """Configuración en tiempo de ejecución (editable desde la interfaz)."""

    model_config = ConfigDict(extra="forbid")

    # Cámara
    camera_source: str = Field(default="sim", max_length=500)
    camera_fps: int = Field(default=8, ge=2, le=20)

    # ArUco
    marker_id: int = Field(default=0, ge=0, le=49)
    marker_offset_deg: float = Field(default=0.0, ge=-180.0, le=180.0)
    marker_min_px: float = Field(default=10.0, ge=5.0, le=300.0)
    smoothing_alpha: float = Field(default=0.55, gt=0.0, le=1.0)

    # Control IR
    ir_backend: Literal["sim", "homeassistant", "esp32"] = "sim"
    ha_url: str = Field(default="", max_length=500)
    ha_token: str = Field(default="", max_length=2000)
    ha_commands: dict[str, Any] = Field(default_factory=default_ha_commands)
    ha_verify_tls: bool = True
    esp32_url: str = Field(default="", max_length=500)
    esp32_token: str = Field(default="", max_length=500)
    command_cooldown_s: float = Field(default=0.25, ge=0.0, le=30.0)
    pause_before_mission: bool = True
    allow_start_without_marker: bool = True

    # Estrategia de limpieza
    cleaning_mode: Literal["route", "auto_guard", "spot"] = "route"
    auto_clean_duration_min: float = Field(default=20.0, ge=0.05, le=240.0)
    spot_clean_duration_min: float = Field(default=5.0, ge=0.05, le=240.0)
    guard_margin_m: float = Field(default=0.20, ge=0.02, le=0.5)

    # Navegación y seguridad
    lost_timeout_s: float = Field(default=1.5, ge=0.2, le=30.0)
    lane_spacing_m: float = Field(default=0.32, ge=0.10, le=1.5)
    wall_margin_m: float = Field(default=0.26, ge=0.0, le=1.5)
    robot_radius_m: float = Field(default=0.16, ge=0.05, le=0.8)
    avoid_margin_m: float = Field(default=0.08, ge=0.0, le=0.8)
    waypoint_tolerance_m: float = Field(default=0.13, ge=0.03, le=0.6)
    heading_tolerance_deg: float = Field(default=12.0, ge=3.0, le=45.0)
    auto_dock_on_complete: bool = True
    dock_x: float = Field(default=0.45, ge=-10.0, le=100.0)
    dock_y: float = Field(default=1.5, ge=-10.0, le=100.0)
    dock_yaw_deg: float = Field(default=0.0, ge=-180.0, le=180.0)

    # Simulación (paso de cada pulsación IR simulada)
    sim_forward_step_m: float = Field(default=0.14, ge=0.02, le=0.6)
    sim_backward_step_m: float = Field(default=0.10, ge=0.02, le=0.6)
    sim_turn_step_deg: float = Field(default=15.0, ge=3.0, le=60.0)
    sim_step_duration_s: float = Field(default=0.28, ge=0.05, le=3.0)

    # Ahorro de energía (hibernación cuando no hay actividad)
    power_save_enabled: bool = True
    idle_sleep_after_s: float = Field(default=30.0, ge=1.0, le=3600.0)
    schedule_prewake_s: float = Field(default=25.0, ge=5.0, le=300.0)

    # Alertas por WhatsApp (Evolution API)
    evolution_enabled: bool = False
    evolution_url: str = Field(default="", max_length=500)
    evolution_api_key: str = Field(default="", max_length=2000)
    evolution_instance: str = Field(default="", max_length=200)
    evolution_recipients: str = Field(default="", max_length=1500)

    # Sistema
    timezone: str = Field(default="America/Mexico_City")

    @field_validator("camera_source")
    @classmethod
    def _clean_camera_source(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("La fuente de cámara no puede estar vacía.")
        return cleaned

    @field_validator("ha_url", "esp32_url", "evolution_url")
    @classmethod
    def _clean_url(cls, value: str) -> str:
        return (value or "").strip().rstrip("/")

    @field_validator("evolution_instance", "evolution_recipients")
    @classmethod
    def _clean_evolution_text(cls, value: str) -> str:
        return (value or "").strip()

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Zona horaria desconocida: {value!r}") from exc
        return value

    @field_validator("ha_commands")
    @classmethod
    def _validate_ha_commands(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("ha_commands debe ser un objeto JSON.")
        for action, cfg in value.items():
            if action not in IR_ACTIONS:
                raise ValueError(f"Acción IR desconocida en el mapa: {action!r}")
            if not isinstance(cfg, dict):
                raise ValueError(f"La configuración de {action!r} debe ser un objeto JSON.")
            domain = cfg.get("domain", cfg.get("service_domain"))
            service = cfg.get("service")
            if not isinstance(domain, str) or not domain.strip():
                raise ValueError(f"{action!r}: falta 'domain'.")
            if not isinstance(service, str) or not service.strip():
                raise ValueError(f"{action!r}: falta 'service'.")
            data = cfg.get("data", {})
            if data is not None and not isinstance(data, dict):
                raise ValueError(f"{action!r}: 'data' debe ser un objeto JSON.")
        return copy.deepcopy(value)

    def public_dict(self) -> dict[str, Any]:
        """Copia segura para enviar al navegador (sin secretos)."""
        data = self.model_dump()
        data["ha_token"] = ""
        data["ha_token_set"] = bool(self.ha_token)
        data["esp32_token"] = ""
        data["esp32_token_set"] = bool(self.esp32_token)
        data["evolution_api_key"] = ""
        data["evolution_api_key_set"] = bool(self.evolution_api_key)
        return data


@dataclass(frozen=True)
class EnvConfig:
    data_dir: Path
    web_dir: Path
    app_password: str
    session_secret: str
    camera_width: int
    camera_height: int
    default_timezone: str
    log_level: str
    service_name: str = "Barredora OS"


def load_env() -> EnvConfig:
    base_dir = Path(__file__).resolve().parents[2]  # raíz del repo en desarrollo
    data_dir = Path(os.environ.get("DATA_DIR", str(base_dir / "data"))).expanduser()
    web_dir = Path(os.environ.get("WEB_DIR", str(base_dir / "frontend" / "dist"))).expanduser()
    default_tz = os.environ.get("APP_TIMEZONE", "America/Mexico_City")
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(default_tz)
    except Exception:
        default_tz = "UTC"

    def _int(name: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(os.environ.get(name, default))))
        except (TypeError, ValueError):
            return default

    return EnvConfig(
        data_dir=data_dir,
        web_dir=web_dir,
        app_password=os.environ.get("APP_PASSWORD", ""),
        session_secret=os.environ.get("SESSION_SECRET", ""),
        camera_width=_int("CAMERA_WIDTH", 1280, 320, 3840),
        camera_height=_int("CAMERA_HEIGHT", 720, 240, 2160),
        default_timezone=default_tz,
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    )


def initial_settings(env: EnvConfig) -> Settings:
    """Valores iniciales tomados de variables de entorno (solo primer arranque)."""
    raw: dict[str, Any] = {"timezone": env.default_timezone}

    env_map: dict[str, tuple[str, Any]] = {
        "CAMERA_SOURCE": ("camera_source", str),
        "CAMERA_FPS": ("camera_fps", int),
        "IR_BACKEND": ("ir_backend", str),
        "HA_URL": ("ha_url", str),
        "HA_TOKEN": ("ha_token", str),
        "ESP32_URL": ("esp32_url", str),
        "ESP32_TOKEN": ("esp32_token", str),
        "MARKER_ID": ("marker_id", int),
        "MARKER_OFFSET_DEG": ("marker_offset_deg", float),
        "COMMAND_COOLDOWN_S": ("command_cooldown_s", float),
        "ALLOW_START_WITHOUT_MARKER": (
            "allow_start_without_marker",
            lambda value: str(value).strip().lower() in ("1", "true", "yes", "on", "si", "sí"),
        ),
        "CLEANING_MODE": ("cleaning_mode", str),
        "AUTO_CLEAN_DURATION_MIN": ("auto_clean_duration_min", float),
        "SPOT_CLEAN_DURATION_MIN": ("spot_clean_duration_min", float),
        "GUARD_MARGIN_M": ("guard_margin_m", float),
        "LANE_SPACING_M": ("lane_spacing_m", float),
        "WALL_MARGIN_M": ("wall_margin_m", float),
        "ROBOT_RADIUS_M": ("robot_radius_m", float),
        "LOST_TIMEOUT_S": ("lost_timeout_s", float),
        "POWER_SAVE_ENABLED": (
            "power_save_enabled",
            lambda value: str(value).strip().lower() in ("1", "true", "yes", "on", "si", "sí"),
        ),
        "IDLE_SLEEP_AFTER_S": ("idle_sleep_after_s", float),
        "SCHEDULE_PREWAKE_S": ("schedule_prewake_s", float),
        "EVOLUTION_ENABLED": (
            "evolution_enabled",
            lambda value: str(value).strip().lower() in ("1", "true", "yes", "on", "si", "sí"),
        ),
        "EVOLUTION_URL": ("evolution_url", str),
        "EVOLUTION_API_KEY": ("evolution_api_key", str),
        "EVOLUTION_INSTANCE": ("evolution_instance", str),
        "EVOLUTION_RECIPIENTS": ("evolution_recipients", str),
    }
    for env_name, (field, caster) in env_map.items():
        if env_name in os.environ and os.environ[env_name] != "":
            try:
                raw[field] = caster(os.environ[env_name])
            except (TypeError, ValueError):
                pass
    if "HA_COMMANDS_JSON" in os.environ and os.environ["HA_COMMANDS_JSON"].strip():
        import json

        try:
            raw["ha_commands"] = json.loads(os.environ["HA_COMMANDS_JSON"])
        except json.JSONDecodeError:
            pass
    try:
        return Settings.model_validate(raw)
    except ValidationError:
        raw.pop("ha_commands", None)
        raw.pop("marker_id", None)
        raw.pop("ir_backend", None)
        raw.pop("cleaning_mode", None)
        return Settings.model_validate(raw)
