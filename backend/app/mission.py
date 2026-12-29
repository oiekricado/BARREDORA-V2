"""Motor de misión: sigue la ruta planificada con realimentación visual ArUco.

El control es de lazo cerrado: en cada tick se compara la pose estimada con el
siguiente waypoint y se decide girar (izquierda/derecha) o avanzar. Si el marcador
se pierde más de `lost_timeout_s`, se pausa la misión y se envía Play/Pausa.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .adapters import CommandGateway
from .config import Settings
from .db import Database, utc_now_iso
from .geometry import angle_difference_deg, clamp, distance, heading_deg, normalize_deg
from .tracker import Pose

log = logging.getLogger(__name__)

TERMINAL_STATES = ("completed", "aborted", "error")


@dataclass(frozen=True)
class _Waypoint:
    x: float
    y: float
    kind: str


class MissionEngine:
    def __init__(
        self,
        *,
        mission_id: int,
        route: dict[str, Any],
        settings: Settings,
        gateway: CommandGateway,
        db: Database,
        source: str = "web",
        started_mono: float | None = None,
        started_at: str | None = None,
        waiting_for_marker: bool = False,
        on_pause: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.id = int(mission_id)
        self.route = route
        self.settings = settings
        self.gateway = gateway
        self.db = db
        self.source = source
        self._on_pause = on_pause
        self.started_mono = time.monotonic() if started_mono is None else float(started_mono)
        self.started_at = started_at or utc_now_iso()

        self._lock = threading.RLock()
        self._waypoints = [
            _Waypoint(float(w["x"]), float(w["y"]), str(w.get("kind", "travel")))
            for w in route.get("waypoints", [])
        ]
        cumulative = route.get("cumulative_m") or []
        if len(cumulative) != len(self._waypoints) + 1:
            # Recalcular si faltara (por compatibilidad).
            acc = [0.0]
            prev = route.get("start", {"x": 0.0, "y": 0.0})
            for wp in self._waypoints:
                acc.append(acc[-1] + distance((prev["x"], prev["y"]), (wp.x, wp.y)))
                prev = {"x": wp.x, "y": wp.y}
            cumulative = acc
        self._cumulative = [float(v) for v in cumulative]
        self._total_distance = max(0.0, self._cumulative[-1]) if self._cumulative else 0.0
        lane_segments = route.get("lane_segments", [])
        self._lane_total = len(lane_segments)
        self._coverage_total = float(sum(float(seg.get("length_m", 0.0)) for seg in lane_segments))
        # Longitud de franja asociada a cada waypoint (los waypoints 'lane' van en orden).
        lane_lengths: list[float] = []
        for seg in lane_segments:
            lane_lengths.append(float(seg.get("length_m", 0.0)))
        self._lane_len_by_wp: dict[int, float] = {}
        lane_cursor = 0
        for idx, wp in enumerate(self._waypoints):
            if wp.kind == "lane":
                self._lane_len_by_wp[idx] = (
                    lane_lengths[lane_cursor] if lane_cursor < len(lane_lengths) else 0.0
                )
                lane_cursor += 1

        self._state = "running"
        self._pause_reason: str | None = None
        self._waiting_for_marker = bool(waiting_for_marker)
        self._message = (
            "Misión en espera del marcador ArUco" if self._waiting_for_marker else "Misión en curso"
        )
        self._waypoint_index = 0
        self._lanes_done = 0
        self._coverage_done_m = 0.0
        self._progress_distance_m = 0.0
        self._distance_travelled_m = 0.0
        self._prev_pose: Pose | None = None
        self._last_pose_mono: float = self.started_mono
        self._last_action: str | None = None
        self._last_error: str | None = None
        self._generation = 0
        self._finished = False
        self._ended_at: str | None = None
        self._final_duration_s: float | None = None
        self._dock_status: str | None = None
        self._last_target: tuple[float, float] | None = None
        self._generation += 1

    # ------------------------------------------------------------------ estado
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._state in ("running", "paused")

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state == "running"

    @property
    def lanes_done(self) -> int:
        with self._lock:
            return self._lanes_done

    @property
    def waypoint_index(self) -> int:
        with self._lock:
            return self._waypoint_index

    @property
    def target(self) -> tuple[float, float] | None:
        with self._lock:
            if self._last_target is not None:
                return self._last_target
            if self._state in ("running", "paused") and self._waypoint_index < len(self._waypoints):
                wp = self._waypoints[self._waypoint_index]
                return (wp.x, wp.y)
            return None

    def _elapsed_locked(self, now_mono: float) -> float:
        if self._final_duration_s is not None:
            return self._final_duration_s
        return max(0.0, now_mono - self.started_mono)

    def snapshot(self, now_mono: float | None = None) -> dict[str, Any]:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            elapsed = self._elapsed_locked(now_mono)
            total = self._total_distance
            state = self._state
            progress_pct = clamp(
                100.0 * self._progress_distance_m / total if total > 0 else (100.0 if state == "completed" else 0.0),
                0.0,
                100.0,
            )
            coverage_pct = clamp(
                100.0 * self._coverage_done_m / self._coverage_total
                if self._coverage_total > 0
                else (100.0 if state == "completed" else 0.0),
                0.0,
                100.0,
            )
            eta_s: float | None = None
            if state == "running" and total > 0:
                remaining = max(0.0, total - self._progress_distance_m)
                if self._progress_distance_m > 0.25 and elapsed > 2.0:
                    rate = self._progress_distance_m / elapsed
                    eta_s = remaining / max(rate, 0.03)
                else:
                    eta_s = remaining / 0.20 + max(0, self._lane_total - self._lanes_done) * 1.2
                eta_s = round(min(max(eta_s, 0.0), 3600.0), 1)
            target = None
            if state in ("running", "paused") and self._waypoint_index < len(self._waypoints):
                wp = self._waypoints[self._waypoint_index]
                target = {"x": wp.x, "y": wp.y}
            return {
                "id": self.id,
                "mode": "route",
                "state": state,
                "active": state in ("running", "paused"),
                "pause_reason": self._pause_reason,
                "message": self._message,
                "source": self.source,
                "started_at": self.started_at,
                "ended_at": self._ended_at,
                "zones": self.route.get("zones", []),
                "zone_ids": self.route.get("zone_ids", []),
                "waypoint_index": self._waypoint_index,
                "waypoints_total": len(self._waypoints),
                "lanes_done": self._lanes_done,
                "lanes_total": self._lane_total,
                "progress_pct": round(progress_pct, 1),
                "coverage_pct": round(coverage_pct, 1),
                "distance_total_m": round(total, 2),
                "distance_done_m": round(self._progress_distance_m, 2),
                "distance_travelled_m": round(self._distance_travelled_m, 2),
                "coverage_total_m": round(self._coverage_total, 2),
                "coverage_done_m": round(self._coverage_done_m, 2),
                "elapsed_s": round(elapsed, 1),
                "eta_s": eta_s,
                "target": target,
                "auto_dock": self.settings.auto_dock_on_complete,
                "dock_status": self._dock_status,
                "waiting_for_marker": self._waiting_for_marker,
                "last_action": self._last_action,
                "last_error": self._last_error,
            }

    # ------------------------------------------------------------- finalización
    def _finish_locked(self, status: str, message: str, now_mono: float) -> None:
        self._state = status
        self._message = message
        self._final_duration_s = max(0.0, now_mono - self.started_mono)
        self._ended_at = utc_now_iso()
        self._generation += 1
        self._last_target = None
        if status == "completed":
            self._progress_distance_m = self._total_distance
            self._coverage_done_m = max(self._coverage_done_m, self._coverage_total)
            self._lanes_done = self._lane_total
        if not self._finished:
            self._finished = True
            # Persistir fuera del lock para no bloquear la API mientras se escribe.
            pass
        self._pending_db = {
            "status": status,
            "ended_at": self._ended_at,
            "distance_m": self._distance_travelled_m,
            "coverage_m": self._coverage_done_m,
            "duration_s": self._final_duration_s,
            "message": message,
        }

    def _flush_db(self) -> None:
        with self._lock:
            pending = getattr(self, "_pending_db", None)
            self._pending_db = None
        if pending:
            try:
                self.db.finish_mission(self.id, **pending)
            except Exception:  # pragma: no cover
                log.exception("No se pudo guardar el fin de la misión %s", self.id)

    # --------------------------------------------------------------- acciones
    def _emit_pause_alert(self, snapshot: dict[str, Any]) -> None:
        callback = self._on_pause
        if callback is None:
            return
        try:
            callback(snapshot)
        except Exception:  # pragma: no cover - una alerta nunca debe tumbar la misión
            log.exception("No se pudo notificar la pausa de la misión %s", self.id)

    def pause(self, reason: str = "user", message: str | None = None, now_mono: float | None = None) -> dict[str, Any]:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._state != "running":
                raise ValueError("La misión no está en marcha.")
            self._state = "paused"
            self._pause_reason = reason
            self._message = message or "Misión pausada"
            self._generation += 1
        result = self.gateway.send("pause", source="safety", force=True)
        with self._lock:
            if not result.ok:
                self._last_error = result.detail
        snapshot = self.snapshot(now_mono)
        self._emit_pause_alert(snapshot)
        return snapshot

    def pause_for_lost_marker(self, now_mono: float) -> None:
        """Pausa + Play/Pausa cuando se pierde el marcador (llamado desde tick)."""
        with self._lock:
            if self._state != "running":
                return
            self._state = "paused"
            self._pause_reason = "marker_lost"
            self._message = "Marcador ArUco perdido: movimiento en pausa."
            self._prev_pose = None
            self._generation += 1
        result = self.gateway.send("pause", source="safety", force=True)
        with self._lock:
            if not result.ok:
                self._last_error = result.detail
        self._emit_pause_alert(self.snapshot(now_mono))

    def resume(self, *, pose_available: bool, now_mono: float | None = None) -> dict[str, Any]:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._state != "paused":
                raise ValueError("La misión no está pausada.")
            if not pose_available and not self._waiting_for_marker:
                raise ValueError("El marcador ArUco aún no es visible. Acerca la barredora a la cámara.")
            self._state = "running"
            self._pause_reason = None
            self._waiting_for_marker = self._waiting_for_marker and not pose_available
            self._message = (
                "Misión en espera del marcador ArUco" if self._waiting_for_marker else "Misión reanudada"
            )
            self._last_pose_mono = now_mono
            self._prev_pose = None
            self._last_error = None
            self._generation += 1
            return self.snapshot(now_mono)

    def abort(self, message: str = "Misión cancelada", *, source: str = "user_abort", now_mono: float | None = None) -> bool:
        """Detiene la misión. Devuelve True si realmente estaba activa.

        Si el usuario cancela la limpieza se envía «Volver a la base»; la parada
        de emergencia y el apagado mantienen la pausa de seguridad.
        """
        now_mono = time.monotonic() if now_mono is None else float(now_mono)
        cancel_dock = source == "user_abort"
        base_message = message.rstrip().rstrip(".")
        with self._lock:
            if self._state in TERMINAL_STATES:
                return False
            if cancel_dock:
                self._dock_status = "sending"
                self._finish_locked("aborted", f"{base_message}. Regresando a la base.", now_mono)
            else:
                self._finish_locked("aborted", message, now_mono)
        self._flush_db()
        action = "dock" if cancel_dock else "pause"
        result = self.gateway.send(action, source=source, force=True)
        with self._lock:
            if cancel_dock:
                if result.ok:
                    self._dock_status = "sent"
                    self._message = f"{base_message}. Regresando a la base."
                else:
                    self._dock_status = "error"
                    self._last_error = result.detail
                    self._message = (
                        f"{base_message}, pero no se pudo enviar «Volver a la base»: {result.detail}"
                    )
            elif not result.ok:
                self._last_error = result.detail
        return True

    # -------------------------------------------------------------------- tick
    def tick(self, pose: Pose | None, now_mono: float | None = None) -> None:
        now_mono = time.monotonic() if now_mono is None else float(now_mono)

        # 1) Sin marcador: si la misión se inició sin verlo, espera sin pausar.
        #    Una vez visto, cuenta el tiempo y pausa si se supera el timeout.
        if pose is None:
            with self._lock:
                if self._state != "running":
                    return
                self._prev_pose = None
                if self._waiting_for_marker:
                    should_pause = False
                else:
                    should_pause = (now_mono - self._last_pose_mono) >= self.settings.lost_timeout_s
            if should_pause:
                self.pause_for_lost_marker(now_mono)
            return

        # 2) Con pose: evaluar avance, finalización y siguiente comando.
        action: str | None = None
        generation = 0
        completed_now = False
        with self._lock:
            if self._state != "running":
                return
            if self._waiting_for_marker:
                self._waiting_for_marker = False
                self._message = "Misión en curso"
            self._last_pose_mono = now_mono

            if self._prev_pose is not None:
                step = distance((self._prev_pose.x, self._prev_pose.y), (pose.x, pose.y))
                if 0.0 < step < 0.6:
                    self._distance_travelled_m += step
            self._prev_pose = pose

            if not self._waypoints:
                self._finish_locked("completed", "Limpieza completada", now_mono)
                completed_now = True
            else:
                tolerance = self.settings.waypoint_tolerance_m
                while self._waypoint_index < len(self._waypoints):
                    wp = self._waypoints[self._waypoint_index]
                    if distance((pose.x, pose.y), (wp.x, wp.y)) > tolerance:
                        break
                    if wp.kind == "lane":
                        self._lanes_done += 1
                        self._coverage_done_m += self._lane_len_by_wp.get(self._waypoint_index, 0.0)
                    self._waypoint_index += 1
                    self._progress_distance_m = self._cumulative[self._waypoint_index]

                if self._waypoint_index >= len(self._waypoints):
                    self._finish_locked(
                        "completed",
                        "Limpieza completada",
                        now_mono,
                    )
                    completed_now = True
                else:
                    wp = self._waypoints[self._waypoint_index]
                    seg_len = max(0.0, self._cumulative[self._waypoint_index + 1] - self._cumulative[self._waypoint_index])
                    d_target = distance((pose.x, pose.y), (wp.x, wp.y))
                    along = self._cumulative[self._waypoint_index] + max(0.0, seg_len - d_target)
                    self._progress_distance_m = clamp(along, 0.0, self._total_distance)
                    self._last_target = (wp.x, wp.y)

                    desired = heading_deg(wp.x - pose.x, wp.y - pose.y)
                    err = angle_difference_deg(desired, pose.yaw_deg)
                    if abs(err) > self.settings.heading_tolerance_deg:
                        action = "turn_left" if err < 0 else "turn_right"
                    else:
                        action = "forward"
                    generation = self._generation

        if completed_now:
            self._flush_db()
            self._handle_completion(now_mono)
            return

        if action is None:
            return

        # No enviar si el cooldown global aún no termina (se reintenta en el próximo tick).
        if self.gateway.remaining_cooldown() > 1e-6:
            return

        result = self.gateway.send(action, source="mission")
        with self._lock:
            if generation == self._generation and self._state == "running":
                if result.ok:
                    self._last_action = action
                    self._last_error = None
                elif result.status != "cooldown":
                    self._last_error = result.detail

    def _handle_completion(self, now_mono: float) -> None:
        should_dock = False
        with self._lock:
            if self._dock_status is not None or self._state != "completed":
                return
            should_dock = bool(self.settings.auto_dock_on_complete)
            self._dock_status = "sending" if should_dock else "not_requested"
            if should_dock:
                self._message = "Limpieza completada. Enviando orden de regreso a la base…"
        if not should_dock:
            return
        result = self.gateway.send("dock", source="mission", force=True)
        with self._lock:
            if result.ok:
                self._dock_status = "sent"
                self._message = "Limpieza completada. Regresando a la base."
            else:
                self._dock_status = "error"
                self._message = f"Limpieza completada, pero no se pudo enviar «Volver a la base»: {result.detail}"
                self._last_error = result.detail
