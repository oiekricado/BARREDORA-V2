import { useState, type FormEvent } from "react";
import { ArrowRight, Eye, EyeOff, Loader2, Lock, ShieldCheck } from "lucide-react";
import { BrandMark } from "./Brand";
import { errorMessage, login } from "../api";

export function LoginPage({ onSuccess }: { onSuccess: () => void }) {
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!password || loading) return;
    setLoading(true);
    setError(null);
    try {
      await login(password);
      onSuccess();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="login-screen">
      <div className="login-orb login-orb-one" />
      <div className="login-orb login-orb-two" />
      <div className="login-card">
        <div className="login-brand">
          <BrandMark size={64} />
          <div>
            <span className="eyebrow">Control visual inteligente</span>
            <h1>Barredora OS</h1>
          </div>
        </div>
        <p className="login-lead">
          Tu barredora, con visión propia. Inicia sesión para supervisar la cámara, planificar zonas y lanzar
          limpiezas guiadas por ArUco.
        </p>

        <form className="login-form" onSubmit={handleSubmit}>
          <label className="field-label" htmlFor="login-password">
            Contraseña de acceso
          </label>
          <div className="password-wrap">
            <Lock size={18} className="password-icon" />
            <input
              id="login-password"
              className="input input-with-icon"
              type={show ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Escribe la contraseña del servidor"
              autoComplete="current-password"
              autoFocus
            />
            <button
              type="button"
              className="password-toggle"
              onClick={() => setShow((v) => !v)}
              aria-label={show ? "Ocultar contraseña" : "Mostrar contraseña"}
            >
              {show ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>

          {error && (
            <div className="inline-alert danger" role="alert">
              {error}
            </div>
          )}

          <button type="submit" className="btn btn-primary btn-lg btn-full" disabled={!password || loading}>
            {loading ? <Loader2 size={19} className="spin" /> : <ArrowRight size={19} />}
            {loading ? "Comprobando…" : "Entrar al panel"}
          </button>
        </form>

        <div className="login-footer">
          <ShieldCheck size={15} />
          <span>Sesión cifrada mediante cookie HttpOnly. La contraseña se define en el servidor.</span>
        </div>
      </div>
    </div>
  );
}
