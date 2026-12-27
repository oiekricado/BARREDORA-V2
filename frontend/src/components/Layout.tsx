import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  CalendarClock,
  Camera,
  History as HistoryIcon,
  LayoutDashboard,
  Loader2,
  LogOut,
  Map as MapIcon,
  Moon,
  Radio,
  Settings,
  ShieldCheck,
  Siren,
  Wifi,
  WifiOff,
  Crosshair,
} from "lucide-react";
import { BrandLockup, BrandMark } from "./Brand";
import { useApp } from "../AppContext";
import { useToast } from "../toast";
import { emergencyStop } from "../api";
import { cx } from "../utils";

const PAGE_META: Record<string, { section: string; title: string; subtitle: string }> = {
  "/": {
    section: "Operación",
    title: "Panel de control",
    subtitle: "Supervisa, planifica y controla tu barredora en tiempo real.",
  },
  "/zonas": {
    section: "Operación",
    title: "Zonas y rutas",
    subtitle: "Delimita dónde limpia, qué debe evitar y revisa la ruta inteligente.",
  },
  "/horarios": {
    section: "Operación",
    title: "Horarios",
    subtitle: "Automatiza limpiezas por día y hora, sin intervención manual.",
  },
  "/historial": {
    section: "Operación",
    title: "Historial",
    subtitle: "Consulta resultados, duración y cobertura de misiones anteriores.",
  },
  "/configuracion": {
    section: "Sistema",
    title: "Configuración",
    subtitle: "Cámara, ArUco, control IR, calibración y parámetros de navegación.",
  },
};

const NAV_MAIN = [
  { to: "/", label: "Panel", full: "Panel de control", icon: LayoutDashboard, end: true },
  { to: "/zonas", label: "Zonas", full: "Zonas y rutas", icon: MapIcon, end: false },
  { to: "/horarios", label: "Horarios", full: "Horarios", icon: CalendarClock, end: false },
  { to: "/historial", label: "Historial", full: "Historial", icon: HistoryIcon, end: false },
];

const NAV_SYSTEM = [{ to: "/configuracion", label: "Ajustes", full: "Configuración", icon: Settings, end: false }];

export function AppShell() {
  const app = useApp();
  const toast = useToast();
  const location = useLocation();
  const navigate = useNavigate();
  const [stopping, setStopping] = useState(false);

  const meta = PAGE_META[location.pathname] ?? PAGE_META["/"];
  const { state } = app;
  const zoneCount = app.zones.length;
  const activeMission = Boolean(state.mission?.active);

  useEffect(() => {
    void app.refreshBootstrap();
    // La navegación renueva los datos estáticos (zonas, ajustes, calibración…).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname]);

  async function handleEmergency() {
    if (stopping) return;
    setStopping(true);
    try {
      const result = await emergencyStop();
      if (result.command && result.command.ok === false) {
        toast.warning(
          result.aborted
            ? `Misión cancelada, pero el comando de pausa falló: ${result.command.detail}`
            : `No se pudo enviar la pausa: ${result.command.detail}`,
        );
      } else {
        toast.warning(result.aborted ? "Parada de emergencia: misión cancelada y barredora detenida." : "Parada de emergencia enviada.");
      }
      await app.syncState();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "No se pudo ejecutar la parada de emergencia.");
    } finally {
      setStopping(false);
    }
  }

  async function handleLogout() {
    await app.logout();
    navigate("/");
  }

  const cameraOk = state.camera.online;
  const sleeping = Boolean(state.power?.sleeping);
  const waking = !cameraOk && !state.camera.error && !sleeping && !state.reconfiguring;
  const statusLabel = state.reconfiguring
    ? "Reiniciando…"
    : sleeping
      ? "En ahorro de energía"
      : cameraOk
        ? activeMission
          ? "Misión en curso"
          : "Sistema en línea"
        : waking
          ? "Conectando cámara…"
          : "Cámara sin señal";
  const statusClass = cx(
    "status-pill",
    sleeping && "status-sleep",
    waking && "status-waking",
    !cameraOk && !sleeping && !waking && "status-offline",
    cameraOk && activeMission && "status-active",
  );

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-top">
          <BrandLockup />
        </div>

        <nav className="side-nav" aria-label="Navegación principal">
          <span className="nav-heading">Operación</span>
          {NAV_MAIN.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => cx("nav-link", isActive && "active")}
            >
              <item.icon size={19} strokeWidth={2} />
              <span>{item.full}</span>
              {item.to === "/" && activeMission && <span className="nav-pulse" aria-label="Misión activa" />}
            </NavLink>
          ))}
          <span className="nav-heading second">Sistema</span>
          {NAV_SYSTEM.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => cx("nav-link", isActive && "active")}
            >
              <item.icon size={19} strokeWidth={2} />
              <span>{item.full}</span>
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="side-status-card">
            <div className="side-status-row">
              <span className="side-status-icon">
                {cameraOk ? <Camera size={16} /> : sleeping || waking ? <Moon size={16} /> : <WifiOff size={16} />}
              </span>
              <div>
                <span>Cámara</span>
                <strong>{sleeping ? "En reposo" : cameraOk ? state.camera.label : waking ? "Conectando…" : state.camera.label}</strong>
              </div>
              <span className={cx("dot", cameraOk ? "dot-green" : sleeping || waking ? "dot-amber" : "dot-red")} />
            </div>
            <div className="side-status-row">
              <span className="side-status-icon">
                <Radio size={16} />
              </span>
              <div>
                <span>Control IR</span>
                <strong>{state.adapter.label}</strong>
              </div>
              <span className={cx("dot", state.adapter.ready ? "dot-teal" : "dot-amber")} />
            </div>
            <div className="side-status-row">
              <span className="side-status-icon">
                <Crosshair size={16} />
              </span>
              <div>
                <span>Zonas</span>
                <strong>{zoneCount} configuradas</strong>
              </div>
              <span className={cx("dot", state.calibrated ? "dot-teal" : "dot-amber")} />
            </div>
          </div>

          {app.authRequired && (
            <button className="btn btn-ghost btn-sm sidebar-logout" onClick={handleLogout}>
              <LogOut size={16} />
              Cerrar sesión
            </button>
          )}
          <div className="side-version">
            <ShieldCheck size={14} />
            <span>v{app.version} · {app.authRequired ? "Acceso protegido" : "Acceso local"}</span>
          </div>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-title">
            <div className="topbar-mobile-brand">
              <BrandMark size={30} />
            </div>
            <div>
              <span className="eyebrow">{meta.section}</span>
              <h1>{meta.title}</h1>
              <p>{meta.subtitle}</p>
            </div>
          </div>
          <div className="topbar-actions">
            <div className={statusClass}>
              {sleeping ? (
                <Moon size={15} />
              ) : waking ? (
                <Loader2 size={15} className="spin" />
              ) : cameraOk ? (
                <Wifi size={15} />
              ) : (
                <WifiOff size={15} />
              )}
              <span>{statusLabel}</span>
            </div>
            <button
              className="btn btn-emergency"
              onClick={handleEmergency}
              disabled={stopping}
              title="Detener la barredora y cancelar cualquier misión"
            >
              <Siren size={18} />
              <span>{stopping ? "Deteniendo…" : "Parada de emergencia"}</span>
            </button>
          </div>
        </header>

        <main className="page">
          <Outlet />
        </main>
      </div>

      <nav className="mobile-nav" aria-label="Navegación móvil">
        {[...NAV_MAIN, ...NAV_SYSTEM].map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) => cx("mobile-nav-link", isActive && "active")}
          >
            <item.icon size={21} strokeWidth={2} />
            <span>{item.label}</span>
          </NavLink>
        ))}
      </nav>
    </div>
  );
}
