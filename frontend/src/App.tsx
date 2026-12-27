import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AlertTriangle, Loader2, RefreshCw } from "lucide-react";
import { ApiError, authStatus, errorMessage, fetchBootstrap, fetchState, logout as apiLogout } from "./api";
import { AppContext, type AppContextValue } from "./AppContext";
import { BrandMark, BrandLockup } from "./components/Brand";
import { LoginPage } from "./components/LoginPage";
import { AppShell } from "./components/Layout";
import { Dashboard } from "./pages/Dashboard";
import { ZonesPage } from "./pages/ZonesPage";
import { SchedulesPage } from "./pages/SchedulesPage";
import { HistoryPage } from "./pages/HistoryPage";
import { SettingsPage } from "./pages/SettingsPage";
import type { Bootstrap } from "./types";

type Phase = "loading" | "login" | "ready" | "error";

function BootScreen({ label = "Preparando la cabina de control…" }: { label?: string }) {
  return (
    <div className="boot-screen">
      <div className="boot-card">
        <BrandMark size={64} />
        <Loader2 size={22} className="spin" />
        <span>{label}</span>
      </div>
    </div>
  );
}

function ErrorScreen({ message, onRetry }: { message: string | null; onRetry: () => void }) {
  return (
    <div className="boot-screen">
      <div className="boot-card error">
        <span className="boot-error-icon">
          <AlertTriangle size={28} />
        </span>
        <h1>No se pudo iniciar la aplicación</h1>
        <p>{message ?? "El servidor no respondió. Comprueba que el contenedor esté en ejecución."}</p>
        <button className="btn btn-primary" onClick={onRetry}>
          <RefreshCw size={17} />
          Reintentar
        </button>
      </div>
    </div>
  );
}

export default function App() {
  const [phase, setPhase] = useState<Phase>("loading");
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  const goLogin = useCallback(() => {
    setBootstrap(null);
    setPhase("login");
  }, []);

  const loadBootstrap = useCallback(async () => {
    try {
      const data = await fetchBootstrap();
      setBootstrap(data);
      setBootError(null);
      setPhase("ready");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        goLogin();
        return;
      }
      setBootError(errorMessage(error));
      setPhase("error");
    }
  }, [goLogin]);

  const checkSession = useCallback(async () => {
    setPhase("loading");
    setBootError(null);
    try {
      const status = await authStatus();
      if (!status.auth_required || status.authenticated) {
        await loadBootstrap();
      } else {
        setPhase("login");
      }
    } catch (error) {
      setBootError(errorMessage(error));
      setPhase("error");
    }
  }, [loadBootstrap]);

  useEffect(() => {
    void checkSession();
  }, [checkSession]);

  useEffect(() => {
    const onUnauthorized = () => {
      setBootstrap(null);
      setPhase("login");
    };
    window.addEventListener("barredora:unauthorized", onUnauthorized);
    return () => window.removeEventListener("barredora:unauthorized", onUnauthorized);
  }, []);

  const syncState = useCallback(async () => {
    try {
      const state = await fetchState();
      setBootstrap((prev) => (prev ? { ...prev, state } : prev));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) goLogin();
    }
  }, [goLogin]);

  const refreshBootstrap = useCallback(async () => {
    try {
      const data = await fetchBootstrap();
      setBootstrap(data);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) goLogin();
    }
  }, [goLogin]);

  const logout = useCallback(async () => {
    try {
      await apiLogout();
    } catch {
      // La sesión local se cierra igualmente.
    }
    setBootstrap(null);
    setPhase("login");
  }, []);

  // Sondeo ligero del estado dinámico (pose, misión, registro de comandos).
  useEffect(() => {
    if (phase !== "ready") return;
    let cancelled = false;
    const tick = async () => {
      if (cancelled || document.hidden) return;
      try {
        const state = await fetchState();
        if (!cancelled) setBootstrap((prev) => (prev ? { ...prev, state } : prev));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          cancelled = true;
          goLogin();
        }
      }
    };
    void tick();
    const interval = window.setInterval(tick, 500);
    const onVisible = () => {
      if (!document.hidden) void tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [phase, goLogin]);

  const handleLoginSuccess = useCallback(async () => {
    setPhase("loading");
    await loadBootstrap();
  }, [loadBootstrap]);

  const contextValue = useMemo<AppContextValue | null>(() => {
    if (!bootstrap) return null;
    return {
      state: bootstrap.state,
      zones: bootstrap.zones,
      calibration: bootstrap.calibration,
      settings: bootstrap.settings,
      version: bootstrap.version,
      authRequired: bootstrap.auth_required,
      refreshBootstrap,
      syncState,
      logout,
    };
  }, [bootstrap, refreshBootstrap, syncState, logout]);

  if (phase === "loading") {
    return <BootScreen />;
  }

  if (phase === "login") {
    return <LoginPage onSuccess={() => void handleLoginSuccess()} />;
  }

  if (phase === "error" || !bootstrap || !contextValue) {
    return <ErrorScreen message={bootError} onRetry={() => void checkSession()} />;
  }

  return (
    <AppContext.Provider value={contextValue}>
      <BrowserRouter>
        <Routes>
          <Route element={<AppShell />}>
            <Route index element={<Dashboard />} />
            <Route path="zonas" element={<ZonesPage />} />
            <Route path="horarios" element={<SchedulesPage />} />
            <Route path="historial" element={<HistoryPage />} />
            <Route path="configuracion" element={<SettingsPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </AppContext.Provider>
  );
}
