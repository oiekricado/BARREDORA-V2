"""Aplicación FastAPI: API REST, stream MJPEG, autenticación y SPA estática."""

from __future__ import annotations

import asyncio
import logging
import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__
from .adapters import AdapterError, CommandResult
from .auth import AuthManager
from .config import EnvConfig, load_env
from .controller import Controller
from .errors import ConflictError, NotFoundError
from .marker import generate_marker_sheet_png
from .tracker import ARUCO_DICTIONARY_NAME

log = logging.getLogger(__name__)


def configure_logging(level: str = "INFO") -> None:
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )


def _controller(request: Request) -> Controller:
    return request.app.state.controller


def create_app(env: EnvConfig | None = None, controller: Controller | None = None) -> FastAPI:
    env_config = env or load_env()
    auth = AuthManager(env_config.app_password, env_config.session_secret)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(env_config.log_level)
        ctrl = app.state.controller if getattr(app.state, "controller", None) is not None else Controller(env_config)
        app.state.controller = ctrl
        ctrl.start()
        try:
            yield
        finally:
            ctrl.stop()

    app = FastAPI(
        title="Barredora OS",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.env = env_config
    app.state.auth = auth
    if controller is not None:
        app.state.controller = controller

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/"):
            if not path.startswith("/api/auth/") and not auth.is_authenticated(request):
                return JSONResponse({"detail": "No autenticado."}, status_code=401)
            # Cualquier uso autenticado de la API cuenta como actividad y mantiene
            # despierto al controlador (o lo despierta si estaba en ahorro).
            ctrl = getattr(request.app.state, "controller", None)
            if ctrl is not None and path != "/api/auth/status":
                ctrl.note_activity(path)
        return await call_next(request)

    # ------------------------------------------------------------ excepciones
    @app.exception_handler(ConflictError)
    async def _conflict_handler(_request: Request, exc: ConflictError):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(NotFoundError)
    async def _not_found_handler(_request: Request, exc: NotFoundError):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(AdapterError)
    async def _adapter_handler(_request: Request, exc: AdapterError):
        return JSONResponse({"detail": str(exc)}, status_code=502)

    @app.exception_handler(ValueError)
    async def _value_error_handler(_request: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, exc: RequestValidationError):
        try:
            first = exc.errors()[0]
            loc = ".".join(str(p) for p in first.get("loc", [])[1:]) or "cuerpo"
            message = f"{loc}: {first.get('msg', 'valor inválido')}"
        except Exception:
            message = "Solicitud inválida."
        return JSONResponse({"detail": message}, status_code=422)

    # ----------------------------------------------------------------- salud
    @app.get("/health", include_in_schema=False)
    def health(request: Request):
        info = _controller(request).health()
        return JSONResponse(info, status_code=200 if info.get("healthy") else 503)

    # ------------------------------------------------------------------- auth
    @app.get("/api/auth/status")
    def auth_status(request: Request):
        return JSONResponse(auth.status(request), headers={"Cache-Control": "no-store"})

    @app.post("/api/auth/login")
    def auth_login(request: Request, payload: dict[str, Any] = Body(...)):
        if not auth.enabled:
            return JSONResponse({"ok": True, "authenticated": True, "auth_required": False})
        blocked = auth.login_blocked(request)
        if blocked > 0:
            return JSONResponse(
                {"detail": f"Demasiados intentos fallidos. Espera {math.ceil(blocked)} s."},
                status_code=429,
                headers={"Retry-After": str(math.ceil(blocked))},
            )
        password = str(payload.get("password") or "")
        if not auth.check_password(password):
            auth.record_failure(request)
            return JSONResponse({"detail": "Contraseña incorrecta."}, status_code=401)
        auth.record_success(request)
        response = JSONResponse({"ok": True, "authenticated": True, "auth_required": True})
        auth.set_cookie(response)
        return response

    @app.post("/api/auth/logout")
    def auth_logout():
        response = JSONResponse({"ok": True})
        auth.clear_cookie(response)
        return response

    # -------------------------------------------------------------- bootstrap
    @app.get("/api/bootstrap")
    def bootstrap(request: Request):
        return JSONResponse(_controller(request).get_bootstrap(), headers={"Cache-Control": "no-store"})

    @app.get("/api/state")
    def state(request: Request):
        return JSONResponse(_controller(request).get_state(), headers={"Cache-Control": "no-store"})

    # ---------------------------------------------------------------- ajustes
    @app.get("/api/settings")
    def get_settings(request: Request):
        return JSONResponse(_controller(request).get_settings_public(), headers={"Cache-Control": "no-store"})

    @app.put("/api/settings")
    def put_settings(request: Request, payload: dict[str, Any] = Body(...)):
        return JSONResponse(_controller(request).update_settings(payload))

    @app.post("/api/alerts/test")
    def test_alert(request: Request):
        return JSONResponse(_controller(request).send_test_alert())

    # ------------------------------------------------------------- calibración
    @app.get("/api/calibration")
    def get_calibration(request: Request):
        return JSONResponse(_controller(request).get_calibration_public(), headers={"Cache-Control": "no-store"})

    @app.put("/api/calibration")
    def put_calibration(request: Request, payload: dict[str, Any] = Body(...)):
        return JSONResponse(_controller(request).update_calibration(payload))

    # ------------------------------------------------------------------ zonas
    @app.get("/api/zones")
    def get_zones(request: Request):
        return JSONResponse(_controller(request).get_zones_response(), headers={"Cache-Control": "no-store"})

    @app.put("/api/zones")
    def put_zones(request: Request, payload: Any = Body(...)):
        return JSONResponse(_controller(request).update_zones(payload))

    # ------------------------------------------------------------------ rutas
    @app.post("/api/route/plan")
    def plan_route(request: Request, payload: dict[str, Any] = Body(...)):
        route = _controller(request).plan_route(payload.get("zone_ids"))
        return JSONResponse({"route": route})

    @app.get("/api/route")
    def get_route(request: Request):
        return JSONResponse(_controller(request).get_route_response(), headers={"Cache-Control": "no-store"})

    # --------------------------------------------------------------- misiones
    @app.post("/api/missions", status_code=201)
    def start_mission(request: Request, payload: dict[str, Any] = Body(...)):
        mission = _controller(request).start_mission(payload.get("zone_ids"), source="web")
        return JSONResponse({"mission": mission, "route": _controller(request).get_route_public()}, status_code=201)

    @app.post("/api/missions/pause")
    def pause_mission(request: Request):
        return JSONResponse({"mission": _controller(request).pause_mission()})

    @app.post("/api/missions/resume")
    def resume_mission(request: Request):
        return JSONResponse({"mission": _controller(request).resume_mission()})

    @app.post("/api/missions/abort")
    def abort_mission(request: Request):
        return JSONResponse(_controller(request).abort_mission())

    @app.post("/api/emergency-stop")
    def emergency_stop(request: Request):
        return JSONResponse(_controller(request).emergency_stop())

    @app.get("/api/history")
    @app.get("/api/missions")
    def history(request: Request, limit: int = Query(50, ge=1, le=200)):
        return JSONResponse(_controller(request).list_history(limit=limit), headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------ comandos manuales
    @app.post("/api/commands")
    def send_command(request: Request, payload: dict[str, Any] = Body(...)):
        result: CommandResult = _controller(request).send_manual_command(payload.get("action"))
        data = result.to_dict()
        if result.status == "sent":
            code = 200
            headers: dict[str, str] = {}
        elif result.status == "cooldown":
            code = 429
            headers = {"Retry-After": str(max(1, math.ceil(result.retry_after or 1.0)))}
        elif result.status == "unknown_action":
            code = 422
            headers = {}
        else:
            code = 502
            headers = {}
        return JSONResponse(data, status_code=code, headers=headers)

    # --------------------------------------------------------------- horarios
    @app.get("/api/schedules")
    def get_schedules(request: Request):
        return JSONResponse({"schedules": _controller(request).list_schedules()}, headers={"Cache-Control": "no-store"})

    @app.post("/api/schedules", status_code=201)
    def post_schedule(request: Request, payload: dict[str, Any] = Body(...)):
        return JSONResponse(_controller(request).create_schedule(payload), status_code=201)

    @app.put("/api/schedules/{schedule_id}")
    def put_schedule(schedule_id: int, request: Request, payload: dict[str, Any] = Body(...)):
        return JSONResponse(_controller(request).update_schedule(schedule_id, payload))

    @app.delete("/api/schedules/{schedule_id}")
    def delete_schedule(schedule_id: int, request: Request):
        _controller(request).delete_schedule(schedule_id)
        return JSONResponse({"ok": True})

    @app.post("/api/schedules/{schedule_id}/run")
    def run_schedule(schedule_id: int, request: Request):
        mission = _controller(request).run_schedule_now(schedule_id)
        return JSONResponse({"mission": mission})

    # -------------------------------------------------------- marcador / hoja
    @app.get("/api/marker/sheet.png")
    def marker_sheet(
        request: Request,
        marker_id: int | None = Query(default=None, ge=0, le=49),
        size_cm: float = Query(default=15.0, ge=8.0, le=18.0),
    ):
        ctrl = _controller(request)
        mid = ctrl.settings.marker_id if marker_id is None else int(marker_id)
        if not (0 <= mid <= 49):
            raise HTTPException(status_code=422, detail="El ID del marcador debe estar entre 0 y 49.")
        try:
            data = generate_marker_sheet_png(mid, size_cm=size_cm)
        except Exception as exc:  # pragma: no cover
            log.exception("No se pudo generar la hoja del marcador")
            raise HTTPException(status_code=500, detail="No se pudo generar la hoja del marcador.") from exc
        return Response(
            content=data,
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'inline; filename="marcador-aruco-{mid}.png"',
                "X-ArUco-Dictionary": ARUCO_DICTIONARY_NAME,
            },
        )

    # -------------------------------------------------------- snapshot / MJPEG
    @app.get("/api/snapshot")
    def snapshot(request: Request, overlay: bool = Query(default=True)):
        jpeg = _controller(request).snapshot_jpeg(overlay=overlay)
        if jpeg is None:
            raise HTTPException(status_code=503, detail="Todavía no hay imagen de la cámara disponible.")
        return Response(
            content=jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
        )

    @app.get("/api/stream", include_in_schema=False)
    async def stream(request: Request, overlay: bool = Query(default=True)):
        ctrl = _controller(request)

        async def mjpeg_generator():
            ctrl.stream_started()
            last_seq = -1
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    jpeg, seq = await run_in_threadpool(ctrl.wait_for_jpeg, last_seq, overlay, 2.0)
                    if jpeg is None:
                        await asyncio.sleep(0.05)
                        continue
                    last_seq = seq
                    try:
                        yield (
                            b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpeg)).encode("ascii")
                            + b"\r\n\r\n"
                            + jpeg
                            + b"\r\n"
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        break
            finally:
                ctrl.stream_stopped()

        return StreamingResponse(
            mjpeg_generator(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # ------------------------------------------------------------ SPA estática
    web_root = Path(env_config.web_dir).resolve()
    assets_dir = web_root / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path in ("api", "health"):
            raise HTTPException(status_code=404, detail="No encontrado.")
        if full_path:
            try:
                candidate = (web_root / full_path).resolve()
                candidate.relative_to(web_root)
            except (ValueError, OSError):
                raise HTTPException(status_code=404, detail="No encontrado.")
            if candidate.is_file():
                return FileResponse(candidate)
        index = web_root / "index.html"
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return HTMLResponse(
            "<!doctype html><html lang='es'><meta charset='utf-8'><title>Barredora OS</title>"
            "<body style='font-family:system-ui;background:#0b0f14;color:#e8eef5;padding:40px'>"
            "<h1>Barredora OS</h1><p>El frontend aún no está compilado. Ejecuta "
            "<code>npm install &amp;&amp; npm run build</code> en <code>frontend/</code> "
            "o usa la imagen Docker incluida.</p></body></html>",
            status_code=503,
        )

    return app


app = create_app()
