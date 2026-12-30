import { useState } from "react";
import { Link } from "react-router-dom";
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Home,
  Info,
  Loader2,
  Lock,
  MapPin,
  Pause,
  Square,
  Zap,
} from "lucide-react";
import { errorMessage, sendCommand } from "../api";
import { useApp } from "../AppContext";
import { useToast } from "../toast";
import { ACTION_LABELS, cx } from "../utils";

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export function ManualControl() {
  const { state, syncState } = useApp();
  const toast = useToast();
  const [pending, setPending] = useState<string | null>(null);

  const locked = state.reconfiguring;
  const disabled = locked || pending !== null;
  const simBackend = state.adapter.backend === "sim";
  const missionActive = Boolean(state.mission?.active);
  const missionPaused = state.mission?.state === "paused";

  async function handleCommand(action: string) {
    if (disabled) return;
    setPending(action);
    try {
      let result = await sendCommand(action);
      if (result.status === "cooldown") {
        await sleep(Math.max(80, (result.retry_after + 0.05) * 1000));
        result = await sendCommand(action);
      }
      if (result.ok) {
        if (["pause", "dock", "auto", "spot", "edge"].includes(action)) {
          toast.success(`${ACTION_LABELS[action] ?? action}: comando enviado.`);
        }
        void syncState();
      } else if (result.status === "cooldown") {
        // Otro comando se envió justo antes; se ignora silenciosamente.
      } else if (simBackend) {
        toast.warning(result.detail || "Movimiento bloqueado en la simulación.");
      } else {
        toast.error(result.detail || "No se pudo enviar el comando.");
      }
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setPending(null);
    }
  }

  const centerIcon = pending ? <Loader2 size={22} className="spin" /> : <Pause size={22} />;

  return (
    <section className="card manual-card">
      <div className="card-head">
        <div className="card-title-wrap">
          <span className="icon-badge orange">
            <Zap size={19} />
          </span>
          <div>
            <h2>Control manual</h2>
            <p>Pulsos directos al control IR de la barredora.</p>
          </div>
        </div>
      </div>

      {locked && (
        <div className="inline-alert info compact">
          <Lock size={15} />
          El sistema se está reiniciando; espera un momento.
        </div>
      )}
      {!locked && missionActive && (
        <div className="inline-alert info compact">
          <Info size={15} />
          {missionPaused
            ? "La limpieza está pausada. Puedes mover la barredora manualmente para que vuelva a verse el marcador y después pulsar Reanudar."
            : "Hay una misión en marcha. Si usas el control manual, la misión se pausará automáticamente para cederte el control."}
        </div>
      )}

      <div className="manual-body">
        <div className="dpad" role="group" aria-label="Direcciones">
          <span className="dpad-bg" aria-hidden="true" />
          <button
            className="dpad-btn dpad-up"
            onClick={() => handleCommand("forward")}
            disabled={disabled}
            aria-label="Avanzar"
            title={`Avanzar (${ACTION_LABELS.forward})`}
          >
            {pending === "forward" ? <Loader2 size={22} className="spin" /> : <ChevronUp size={26} />}
          </button>
          <button
            className="dpad-btn dpad-left"
            onClick={() => handleCommand("turn_left")}
            disabled={disabled}
            aria-label="Girar a la izquierda"
            title={`Girar a la izquierda (${ACTION_LABELS.turn_left})`}
          >
            {pending === "turn_left" ? <Loader2 size={22} className="spin" /> : <ChevronLeft size={26} />}
          </button>
          <button
            className="dpad-btn dpad-center"
            onClick={() => handleCommand("pause")}
            disabled={disabled}
            aria-label="Play o pausa"
            title={`Play / Pausa (${ACTION_LABELS.pause})`}
          >
            {centerIcon}
          </button>
          <button
            className="dpad-btn dpad-right"
            onClick={() => handleCommand("turn_right")}
            disabled={disabled}
            aria-label="Girar a la derecha"
            title={`Girar a la derecha (${ACTION_LABELS.turn_right})`}
          >
            {pending === "turn_right" ? <Loader2 size={22} className="spin" /> : <ChevronRight size={26} />}
          </button>
          <button
            className="dpad-btn dpad-down"
            onClick={() => handleCommand("backward")}
            disabled={disabled}
            aria-label="Retroceder"
            title={`Retroceder (${ACTION_LABELS.backward})`}
          >
            {pending === "backward" ? <Loader2 size={22} className="spin" /> : <ChevronDown size={26} />}
          </button>
        </div>

        <div className="manual-side">
          <div className="manual-tiles">
            <button
              className="btn btn-tile"
              onClick={() => handleCommand("auto")}
              disabled={disabled}
              title={ACTION_LABELS.auto}
            >
              {pending === "auto" ? <Loader2 size={17} className="spin" /> : <Zap size={17} />}
              <span>AUTO</span>
            </button>
            <button
              className="btn btn-tile"
              onClick={() => handleCommand("spot")}
              disabled={disabled}
              title={ACTION_LABELS.spot}
            >
              {pending === "spot" ? <Loader2 size={17} className="spin" /> : <MapPin size={17} />}
              <span>Punto</span>
            </button>
            <button
              className="btn btn-tile"
              onClick={() => handleCommand("edge")}
              disabled={disabled}
              title={ACTION_LABELS.edge}
            >
              {pending === "edge" ? <Loader2 size={17} className="spin" /> : <Square size={16} />}
              <span>Borde</span>
            </button>
          </div>
          <button
            className={cx("btn btn-dock")}
            onClick={() => handleCommand("dock")}
            disabled={disabled}
            title={ACTION_LABELS.dock}
          >
            {pending === "dock" ? <Loader2 size={18} className="spin" /> : <Home size={18} />}
            <span>Volver a la base</span>
          </button>
        </div>
      </div>

      <p className="manual-hint">
        ¿Un botón no hace lo esperado? Ajusta el mapeo de acciones en{" "}
        <Link to="/configuracion">Configuración → Control IR</Link>.
      </p>
    </section>
  );
}
