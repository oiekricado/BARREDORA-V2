import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Ban,
  Check,
  Crosshair,
  Info,
  Loader2,
  MousePointer2,
  Pentagon,
  RefreshCw,
  Route as RouteIcon,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { errorMessage, planRoute, saveZones as saveZonesApi, snapshotUrl } from "../api";
import { useApp } from "../AppContext";
import { useToast } from "../toast";
import type { CalibrationDoc, Point2, RouteDoc, Zone, ZoneType } from "../types";
import {
  AVOID_COLOR,
  clamp,
  cx,
  floorToPixel,
  fmtDuration,
  fmtNumber,
  hexToRgba,
  nextZoneColor,
  pixelToFloor,
  pointInPolygon,
  polygonArea,
  polygonCentroid,
  round,
} from "../utils";

type Tool = "select" | "clean" | "avoid";

function eventToPixel(
  event: { clientX: number; clientY: number },
  svg: SVGSVGElement | null,
  frameW: number,
  frameH: number,
): Point2 | null {
  if (!svg) return null;
  const rect = svg.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  return [((event.clientX - rect.left) / rect.width) * frameW, ((event.clientY - rect.top) / rect.height) * frameH];
}

function buildFloorRoute(route: RouteDoc, cal: CalibrationDoc) {
  const connectors = route.connectors.map((conn) =>
    conn.map((p) => floorToPixel(cal, p.x, p.y).map((v) => round(v, 1)).join(",")).join(" "),
  );
  const zoneColors = new Map(route.zones.map((z) => [z.id, z.color]));
  const lanes = route.lane_segments.map((seg) => ({
    points: `${floorToPixel(cal, seg.x1, seg.y1).map((v) => round(v, 1)).join(",")} ${floorToPixel(cal, seg.x2, seg.y2)
      .map((v) => round(v, 1))
      .join(",")}`,
    color: zoneColors.get(seg.zone_id) ?? "#ff8a3d",
  }));
  const start = floorToPixel(cal, route.start.x, route.start.y);
  return { connectors, lanes, start };
}

export function ZonesPage() {
  const { zones: savedZones, calibration, state, settings, refreshBootstrap, syncState } = useApp();
  const toast = useToast();
  const cal = calibration.calibration;
  const directMode = settings.cleaning_mode !== "route";
  const spotMode = settings.cleaning_mode === "spot";
  const frameW = cal?.frame_width ?? state.camera.width;
  const frameH = cal?.frame_height ?? state.camera.height;
  const locked = state.busy || state.reconfiguring;

  const localZonesRef = useRef<Zone[]>(savedZones);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [localZones, setLocalZones] = useState<Zone[]>(savedZones);
  const [tool, setTool] = useState<Tool>("select");
  const [draft, setDraft] = useState<Point2[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [drag, setDrag] = useState<{ zoneId: string; vertex: number } | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [previewRoute, setPreviewRoute] = useState<RouteDoc | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [snapNonce, setSnapNonce] = useState(0);
  const [imageLoaded, setImageLoaded] = useState(false);
  const [imageError, setImageError] = useState(false);

  const applyZones = useCallback((next: Zone[]) => {
    localZonesRef.current = next;
    setLocalZones(next);
  }, []);

  useEffect(() => {
    localZonesRef.current = savedZones;
    setLocalZones(savedZones);
    setConfirmDeleteId(null);
    setSelectedId((prev) => (prev && savedZones.some((z) => z.id === prev) ? prev : null));
  }, [savedZones]);

  useEffect(() => {
    if (!confirmDeleteId) return;
    const timer = window.setTimeout(() => setConfirmDeleteId(null), 3500);
    return () => window.clearTimeout(timer);
  }, [confirmDeleteId]);

  const imageKey = `${state.camera.stream_id}-${snapNonce}`;
  useEffect(() => {
    setImageLoaded(false);
    setImageError(false);
  }, [imageKey]);

  useEffect(() => {
    if (!imageError || !state.camera.online) return;
    const timer = window.setTimeout(() => setSnapNonce((v) => v + 1), 1600);
    return () => window.clearTimeout(timer);
  }, [imageError, state.camera.online]);

  const persist = useCallback(
    async (next: Zone[], previous: Zone[], successMessage?: string): Promise<boolean> => {
      if (saving) return false;
      setSaving(true);
      applyZones(next);
      try {
        const result = await saveZonesApi(next);
        applyZones(result.zones);
        await refreshBootstrap();
        if (successMessage) toast.success(successMessage);
        return true;
      } catch (error) {
        applyZones(previous);
        toast.error(errorMessage(error));
        return false;
      } finally {
        setSaving(false);
      }
    },
    [applyZones, refreshBootstrap, saving, toast],
  );

  // --------------------------------------------------------- vista previa
  const cleanZones = useMemo(() => localZones.filter((z) => z.type === "clean"), [localZones]);
  const savedCleanIds = useMemo(() => savedZones.filter((z) => z.type === "clean").map((z) => z.id), [savedZones]);
  const savedGeomKey = useMemo(
    () =>
      savedZones
        .map((z) => `${z.id}:${z.type}:${z.points.map((p) => p.join(",")).join(";")}`)
        .join("|"),
    [savedZones],
  );

  useEffect(() => {
    if (directMode || locked || !cal || savedCleanIds.length === 0) {
      setPreviewRoute(null);
      setPreviewError(null);
      setPreviewLoading(false);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setPreviewLoading(true);
      try {
        const result = await planRoute(savedCleanIds);
        if (cancelled) return;
        setPreviewRoute(result.route);
        setPreviewError(null);
        void syncState();
      } catch (error) {
        if (cancelled) return;
        setPreviewRoute(null);
        setPreviewError(errorMessage(error));
      } finally {
        if (!cancelled) setPreviewLoading(false);
      }
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedGeomKey, cal?.updated_at, locked, savedCleanIds.join("|"), directMode]);

  const routePixels = useMemo(
    () => (previewRoute && cal ? buildFloorRoute(previewRoute, cal) : null),
    [previewRoute, cal],
  );

  // ----------------------------------------------------------- dibujo y edición
  const editorDisabled = locked || !cal || saving;
  const canDraw = Boolean(cal) && tool !== "select";

  function chooseTool(next: Tool) {
    if (locked || saving) return;
    if (!cal) {
      toast.info("Primero calibra la cámara para poder dibujar zonas.");
      return;
    }
    setTool(next);
    setDraft([]);
    if (next !== "select") setSelectedId(null);
  }

  function finishDraft() {
    if (!cal || saving || locked) return;
    if (draft.length < 3) {
      toast.info("Añade al menos 3 vértices para cerrar la zona.");
      return;
    }
    const area = polygonArea(draft);
    if (area < 0.05) {
      toast.warning("La zona es demasiado pequeña (mínimo 0.05 m²).");
      return;
    }
    const type: ZoneType = tool === "avoid" ? "avoid" : "clean";
    const before = localZonesRef.current;
    const existingNames = new Set(before.map((z) => z.name.toLowerCase()));
    let n = before.filter((z) => z.type === type).length + 1;
    let name = type === "clean" ? `Zona ${n}` : `Evitación ${n}`;
    while (existingNames.has(name.toLowerCase())) {
      n += 1;
      name = type === "clean" ? `Zona ${n}` : `Evitación ${n}`;
    }
    const newZone: Zone = {
      id: `z_${Math.random().toString(36).slice(2, 10)}`,
      name,
      type,
      color: type === "avoid" ? AVOID_COLOR : nextZoneColor(before),
      points: draft.map(([x, y]) => [round(x, 3), round(y, 3)] as Point2),
    };
    const next = [...before, newZone];
    setDraft([]);
    setTool("select");
    setSelectedId(newZone.id);
    void persist(next, before, `Zona «${name}» creada.`);
  }

  function cancelDraft() {
    setDraft([]);
    setTool("select");
  }

  function undoDraftPoint() {
    setDraft((prev) => prev.slice(0, -1));
  }

  function handleSvgPointerDown(event: ReactPointerEvent<SVGSVGElement>) {
    if (!cal || editorDisabled) return;
    if (tool === "select") {
      setSelectedId(null);
      return;
    }
    const pixel = eventToPixel(event, svgRef.current, frameW, frameH);
    if (!pixel) return;
    if (draft.length >= 3) {
      const first = floorToPixel(cal, draft[0][0], draft[0][1]);
      if (Math.hypot(first[0] - pixel[0], first[1] - pixel[1]) <= 15) {
        finishDraft();
        return;
      }
    }
    if (draft.length >= 64) {
      toast.warning("Una zona no puede tener más de 64 vértices.");
      return;
    }
    const [fx, fy] = pixelToFloor(cal, pixel[0], pixel[1]);
    setDraft((prev) => [...prev, [round(clamp(fx, 0, cal.width_m), 3), round(clamp(fy, 0, cal.height_m), 3)]]);
  }

  function startVertexDrag(event: ReactPointerEvent<SVGGElement>, zoneId: string, vertex: number) {
    if (editorDisabled || tool !== "select") return;
    event.stopPropagation();
    event.preventDefault();
    try {
      svgRef.current?.setPointerCapture(event.pointerId);
    } catch {
      // Algunos navegadores no permiten capturar; el arrastre sigue funcionando dentro del SVG.
    }
    setSelectedId(zoneId);
    setDrag({ zoneId, vertex });
  }

  function handleSvgPointerMove(event: ReactPointerEvent<SVGSVGElement>) {
    if (!drag || !cal) return;
    const pixel = eventToPixel(event, svgRef.current, frameW, frameH);
    if (!pixel) return;
    const [fx, fy] = pixelToFloor(cal, pixel[0], pixel[1]);
    const nx = round(clamp(fx, 0, cal.width_m), 3);
    const ny = round(clamp(fy, 0, cal.height_m), 3);
    const next = localZonesRef.current.map((zone) =>
      zone.id === drag.zoneId
        ? {
            ...zone,
            points: zone.points.map((p, index) => (index === drag.vertex ? ([nx, ny] as Point2) : p)),
          }
        : zone,
    );
    applyZones(next);
  }

  function handleSvgPointerUp(event: ReactPointerEvent<SVGSVGElement>) {
    if (!drag) return;
    const { zoneId } = drag;
    setDrag(null);
    try {
      svgRef.current?.releasePointerCapture(event.pointerId);
    } catch {
      // sin captura activa
    }
    const before = localZonesRef.current;
    const saved = savedZones.find((z) => z.id === zoneId);
    const fallback = before.map((zone) =>
      zone.id === zoneId && saved ? { ...zone, points: saved.points } : zone,
    );
    void persist(before, fallback);
  }

  function handleRenameChange(zoneId: string, value: string) {
    applyZones(localZonesRef.current.map((zone) => (zone.id === zoneId ? { ...zone, name: value } : zone)));
  }

  function handleRenameCommit(zoneId: string) {
    if (editorDisabled) return;
    const before = localZonesRef.current;
    const saved = savedZones.find((z) => z.id === zoneId);
    const target = before.find((z) => z.id === zoneId);
    if (!target || !saved) return;
    const trimmed = target.name.trim().slice(0, 48);
    if (!trimmed) {
      applyZones(before.map((zone) => (zone.id === zoneId ? { ...zone, name: saved.name } : zone)));
      return;
    }
    if (trimmed === saved.name) {
      if (trimmed !== target.name) {
        applyZones(before.map((zone) => (zone.id === zoneId ? { ...zone, name: trimmed } : zone)));
      }
      return;
    }
    const renamed = before.map((zone) => (zone.id === zoneId ? { ...zone, name: trimmed } : zone));
    const fallback = before.map((zone) => (zone.id === zoneId ? { ...zone, name: saved.name } : zone));
    void persist(renamed, fallback);
  }

  function handleDelete(zoneId: string) {
    if (editorDisabled) return;
    if (confirmDeleteId !== zoneId) {
      setConfirmDeleteId(zoneId);
      return;
    }
    const before = localZonesRef.current;
    const next = before.filter((zone) => zone.id !== zoneId);
    setConfirmDeleteId(null);
    setSelectedId((prev) => (prev === zoneId ? null : prev));
    void persist(next, before, "Zona eliminada.");
  }

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (tool === "select") return;
      if (event.key === "Enter") {
        event.preventDefault();
        finishDraft();
      } else if (event.key === "Escape") {
        event.preventDefault();
        cancelDraft();
      } else if (event.key === "Backspace") {
        event.preventDefault();
        undoDraftPoint();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tool, draft, saving, locked, cal]);

  // -------------------------------------------------------------- render
  const cameraOnline = state.camera.online;
  const snapshotReady = cameraOnline && imageLoaded && !imageError;
  const selectedZone = localZones.find((z) => z.id === selectedId) ?? null;
  const draftPixels = cal ? draft.map(([x, y]) => floorToPixel(cal, x, y)) : [];
  const labelSize = Math.max(13, (frameW / 960) * 15);

  return (
    <div className="zones-page">
      {locked && (
        <div className="page-alert warning">
          <span className="page-alert-icon">
            <AlertTriangle size={20} />
          </span>
          <div>
            <strong>Hay una misión activa</strong>
            <span>Puedes consultar las zonas y la ruta, pero la edición se desbloquea cuando la misión termina o se cancela.</span>
          </div>
        </div>
      )}

      <div className="zones-grid">
        <section className="card editor-card">
          <div className="editor-toolbar">
            <div className="tool-group" role="group" aria-label="Herramientas de edición">
              <button
                type="button"
                className={cx("tool-btn", tool === "select" && "active")}
                onClick={() => chooseTool("select")}
                disabled={editorDisabled}
                title="Seleccionar y mover vértices"
              >
                <MousePointer2 size={17} />
                <span>Seleccionar</span>
              </button>
              <button
                type="button"
                className={cx("tool-btn", tool === "clean" && "active active-clean")}
                onClick={() => chooseTool("clean")}
                disabled={editorDisabled}
                title="Dibujar una zona de limpieza"
              >
                <Pentagon size={17} />
                <span>Zona de limpieza</span>
              </button>
              <button
                type="button"
                className={cx("tool-btn", tool === "avoid" && "active active-avoid")}
                onClick={() => chooseTool("avoid")}
                disabled={editorDisabled}
                title="Dibujar una zona que la barredora debe evitar"
              >
                <Ban size={17} />
                <span>Zona de evitar</span>
              </button>
            </div>

            <div className="editor-actions">
              {canDraw ? (
                <>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={finishDraft}
                    disabled={draft.length < 3 || saving || locked}
                  >
                    <Check size={16} />
                    Cerrar zona
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm btn-icon"
                    onClick={undoDraftPoint}
                    disabled={draft.length === 0}
                    title="Deshacer último vértice"
                    aria-label="Deshacer último vértice"
                  >
                    <Undo2 size={16} />
                  </button>
                  <button type="button" className="btn btn-ghost btn-sm btn-icon" onClick={cancelDraft} title="Cancelar" aria-label="Cancelar dibujo">
                    <X size={16} />
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setImageError(false);
                    setSnapNonce((v) => v + 1);
                  }}
                  disabled={!cameraOnline}
                  title="Actualizar imagen de la cámara"
                >
                  <RefreshCw size={15} className={cx(cameraOnline && !imageLoaded && "spin")} />
                  Actualizar imagen
                </button>
              )}
            </div>
          </div>

          <div className={cx("editor-hint", canDraw && "drawing")}>
            {canDraw ? (
              <>
                <Info size={15} />
                <span>
                  Haz clic en la imagen para añadir vértices ({draft.length}). Clic en el primer punto, <kbd>Enter</kbd> o
                  «Cerrar zona» para terminar. <kbd>Esc</kbd> cancela.
                </span>
              </>
            ) : (
              <>
                <Info size={15} />
                <span>
                  {selectedZone
                    ? "Arrastra los vértices blancos para ajustar la zona. Suelta para guardar los cambios."
                    : "Haz clic sobre una zona para seleccionarla y ajustar sus vértices."}
                </span>
              </>
            )}
          </div>

          <div className="editor-stage-wrap">
            <div className="editor-stage" style={{ aspectRatio: `${frameW} / ${frameH}` }}>
              {cameraOnline && (
                <img
                  key={imageKey}
                  className={cx("editor-img", snapshotReady && "is-loaded")}
                  src={snapshotUrl(false, imageKey)}
                  alt="Vista actual de la cámara para delimitar zonas"
                  draggable={false}
                  onLoad={() => setImageLoaded(true)}
                  onError={() => {
                    setImageLoaded(false);
                    setImageError(true);
                  }}
                />
              )}

              {cal && snapshotReady && (
                <svg
                  ref={svgRef}
                  className={cx("editor-svg", tool === "select" ? "cursor-select" : "cursor-draw", drag && "cursor-dragging")}
                  viewBox={`0 0 ${frameW} ${frameH}`}
                  preserveAspectRatio="none"
                  onPointerDown={handleSvgPointerDown}
                  onPointerMove={handleSvgPointerMove}
                  onPointerUp={handleSvgPointerUp}
                  onPointerCancel={handleSvgPointerUp}
                >
                  {/* Ruta de vista previa */}
                  {routePixels && tool === "select" && (
                    <g className="route-layer" pointerEvents="none">
                      {routePixels.connectors.map((points, index) => (
                        <polyline
                          key={`conn-${index}`}
                          points={points}
                          fill="none"
                          stroke="#60a5fa"
                          strokeWidth={2.2}
                          strokeDasharray="8 7"
                          strokeLinecap="round"
                          opacity={0.9}
                        />
                      ))}
                      {routePixels.lanes.map((lane, index) => (
                        <polyline
                          key={`lane-${index}`}
                          points={lane.points}
                          fill="none"
                          stroke="#0b1118"
                          strokeWidth={6}
                          strokeLinecap="round"
                          opacity={0.55}
                        />
                      ))}
                      {routePixels.lanes.map((lane, index) => (
                        <polyline
                          key={`lane-color-${index}`}
                          points={lane.points}
                          fill="none"
                          stroke={lane.color}
                          strokeWidth={3.4}
                          strokeLinecap="round"
                          opacity={0.96}
                        />
                      ))}
                      <circle cx={routePixels.start[0]} cy={routePixels.start[1]} r={6.5} fill="#0b1118" />
                      <circle cx={routePixels.start[0]} cy={routePixels.start[1]} r={4} fill="#ffffff" />
                    </g>
                  )}

                  {/* Zonas */}
                  {localZones.map((zone) => {
                    if (!cal) return null;
                    const pixels = zone.points.map(([x, y]) => floorToPixel(cal, x, y));
                    const pointsAttr = pixels.map(([x, y]) => `${round(x, 1)},${round(y, 1)}`).join(" ");
                    const selected = selectedId === zone.id;
                    const [ccx, ccy] = polygonCentroid(pixels);
                    const isAvoid = zone.type === "avoid";
                    const stroke = isAvoid ? AVOID_COLOR : zone.color;
                    const xs = pixels.map((p) => p[0]);
                    const ys = pixels.map((p) => p[1]);
                    const minX = Math.min(...xs);
                    const maxX = Math.max(...xs);
                    const minY = Math.min(...ys);
                    const maxY = Math.max(...ys);
                    const topLeftX = minX + (maxX - minX) * 0.05 + 8;
                    const topLeftY = minY + (maxY - minY) * 0.06 + labelSize + 2;
                    const useTopLeft = pointInPolygon(topLeftX, topLeftY, pixels) && maxX - minX > labelSize * 5;
                    const labelX = useTopLeft ? topLeftX : ccx;
                    const labelY = useTopLeft ? topLeftY : ccy;
                    const anchor = useTopLeft ? "start" : "middle";
                    return (
                      <g key={zone.id} className={cx("zone-group", selected && "selected")}>
                        {selected && (
                          <polygon
                            points={pointsAttr}
                            fill="none"
                            stroke="#f8fafc"
                            strokeWidth={7}
                            strokeLinejoin="round"
                            opacity={0.35}
                            pointerEvents="none"
                          />
                        )}
                        <polygon
                          points={pointsAttr}
                          fill={hexToRgba(stroke, isAvoid ? 0.24 : 0.14)}
                          stroke={stroke}
                          strokeWidth={selected ? 2.6 : 2}
                          strokeLinejoin="round"
                          className="zone-poly"
                          pointerEvents={tool === "select" ? "visiblePainted" : "none"}
                          onPointerDown={(event) => {
                            if (tool !== "select") return;
                            event.stopPropagation();
                            setSelectedId(zone.id);
                          }}
                        />
                        <g pointerEvents="none">
                          <text
                            x={labelX}
                            y={labelY}
                            textAnchor={anchor}
                            className="svg-zone-label"
                            style={{ fontSize: labelSize }}
                          >
                            {zone.name}
                          </text>
                          <text
                            x={labelX}
                            y={labelY + labelSize * 1.15}
                            textAnchor={anchor}
                            className="svg-zone-sub"
                            style={{ fontSize: labelSize * 0.74 }}
                          >
                            {isAvoid ? `Evitar · ${fmtNumber(polygonArea(zone.points), 2)} m²` : `${fmtNumber(polygonArea(zone.points), 2)} m²`}
                          </text>
                        </g>
                      </g>
                    );
                  })}

                  {/* Vértices de la zona seleccionada */}
                  {tool === "select" &&
                    !locked &&
                    selectedZone &&
                    cal &&
                    selectedZone.points.map(([x, y], index) => {
                      const [px, py] = floorToPixel(cal, x, y);
                      const color = selectedZone.type === "avoid" ? AVOID_COLOR : selectedZone.color;
                      return (
                        <g
                          key={`${selectedZone.id}-v-${index}`}
                          className="vertex-handle"
                          onPointerDown={(event) => startVertexDrag(event, selectedZone.id, index)}
                        >
                          <circle cx={px} cy={py} r={15} fill="transparent" />
                          <circle cx={px} cy={py} r={drag?.vertex === index ? 8.5 : 7} fill="#ffffff" stroke={color} strokeWidth={2.6} />
                        </g>
                      );
                    })}

                  {/* Borrador de nueva zona */}
                  {canDraw && draftPixels.length > 0 && (
                    <g pointerEvents="none" className="draft-group">
                      {draftPixels.length >= 3 && (
                        <polygon
                          points={draftPixels.map(([x, y]) => `${x},${y}`).join(" ")}
                          fill={hexToRgba(tool === "avoid" ? AVOID_COLOR : "#ff8a3d", 0.14)}
                          stroke="none"
                        />
                      )}
                      <polyline
                        points={draftPixels.map(([x, y]) => `${x},${y}`).join(" ")}
                        fill="none"
                        stroke="#f8fafc"
                        strokeWidth={2.4}
                        strokeDasharray="8 6"
                        strokeLinejoin="round"
                      />
                      {draftPixels.map(([x, y], index) => (
                        <g key={`draft-${index}`}>
                          <circle
                            cx={x}
                            cy={y}
                            r={index === 0 ? 9 : 6}
                            fill={index === 0 ? "#2dd4bf" : "#f8fafc"}
                            stroke="#0b1118"
                            strokeWidth={2}
                          />
                          {index === 0 && draftPixels.length >= 3 && (
                            <circle cx={x} cy={y} r={14} fill="none" stroke="#2dd4bf" strokeWidth={2} opacity={0.85} />
                          )}
                        </g>
                      ))}
                    </g>
                  )}
                </svg>
              )}

              {!cameraOnline && (
                <div className="stage-empty">
                  <span className="empty-icon">
                    <Crosshair size={26} />
                  </span>
                  <strong>Sin imagen de la cámara</strong>
                  <span>{state.camera.error ?? "Activa la cámara en Configuración para editar las zonas."}</span>
                  <Link to="/configuracion" className="btn btn-secondary btn-sm">
                    Ir a Configuración
                  </Link>
                </div>
              )}

              {cameraOnline && !snapshotReady && (
                <div className="stage-empty subtle">
                  <Loader2 size={26} className="spin" />
                  <span>Cargando imagen de la cámara…</span>
                </div>
              )}

              {cameraOnline && snapshotReady && !cal && (
                <div className="stage-empty overlay">
                  <span className="empty-icon">
                    <Crosshair size={26} />
                  </span>
                  <strong>Calibra la cámara para dibujar zonas</strong>
                  <span>Necesitamos conocer las medidas reales del área visible para convertir tus trazos a metros.</span>
                  <Link to="/configuracion" className="btn btn-primary btn-sm">
                    Calibrar cámara
                  </Link>
                </div>
              )}

              {cameraOnline && snapshotReady && cal && canDraw && draft.length === 0 && (
                <div className="draw-banner" style={{ pointerEvents: "none" }}>
                  <Pentagon size={15} />
                  {tool === "avoid" ? "Dibujando zona de evitar: haz clic en el primer vértice" : "Dibujando zona de limpieza: haz clic en el primer vértice"}
                </div>
              )}
            </div>
          </div>

          <div className="editor-footer">
            <div className="legend-row">
              <span className="legend-item">
                <span className="legend-dot" style={{ background: "rgba(255,138,61,.25)", borderColor: "#ff8a3d" }} />
                Zona de limpieza
              </span>
              <span className="legend-item">
                <span className="legend-dot" style={{ background: "rgba(239,68,68,.25)", borderColor: "#ef4444" }} />
                Zona de evitar
              </span>
              <span className="legend-item">
                <span className="legend-line solid" />
                Franjas de limpieza
              </span>
              <span className="legend-item">
                <span className="legend-line dashed" />
                Desplazamientos
              </span>
            </div>
            <div className="save-state">
              {saving ? (
                <>
                  <Loader2 size={14} className="spin" /> Guardando…
                </>
              ) : drag ? (
                <>Suelta para guardar</>
              ) : (
                <>
                  <Check size={14} /> Zonas guardadas
                </>
              )}
            </div>
          </div>
        </section>

        <aside className="zones-side">
          <section className="card zones-list-card">
            <div className="card-head">
              <div className="card-title-wrap">
                <span className="icon-badge orange">
                  <Pentagon size={18} />
                </span>
                <div>
                  <h2>Zonas</h2>
                  <p>{localZones.length} zona{localZones.length === 1 ? "" : "s"} en el mapa</p>
                </div>
              </div>
              <span className="badge badge-slate">
                {localZones.filter((z) => z.type === "clean").length} limpia{localZones.filter((z) => z.type === "clean").length === 1 ? "" : "s"} ·{" "}
                {localZones.filter((z) => z.type === "avoid").length} evitar
              </span>
            </div>

            {localZones.length === 0 ? (
              <div className="empty-state compact">
                <span className="empty-icon">
                  <Pentagon size={24} />
                </span>
                <h3>Aún no hay zonas</h3>
                <p>Dibuja una zona de limpieza sobre la imagen para empezar. También puedes marcar zonas de evitar.</p>
                <div className="empty-actions">
                  <button type="button" className="btn btn-primary btn-sm" onClick={() => chooseTool("clean")} disabled={editorDisabled}>
                    <Pentagon size={15} /> Zona de limpieza
                  </button>
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => chooseTool("avoid")} disabled={editorDisabled}>
                    <Ban size={15} /> Zona de evitar
                  </button>
                </div>
              </div>
            ) : (
              <ul className="zone-list">
                {localZones.map((zone) => {
                  const selected = selectedId === zone.id;
                  const isAvoid = zone.type === "avoid";
                  return (
                    <li
                      key={zone.id}
                      className={cx("zone-item", selected && "selected", isAvoid && "avoid")}
                      style={{ "--zone-color": isAvoid ? AVOID_COLOR : zone.color } as CSSProperties}
                      onClick={() => {
                        if (tool !== "select") return;
                        setSelectedId(zone.id);
                      }}
                    >
                      <span className="zone-item-bar" />
                      <div className="zone-item-main">
                        <div className="zone-item-top">
                          <input
                            className="zone-name-input"
                            value={zone.name}
                            maxLength={48}
                            disabled={locked || saving}
                            onClick={(event) => event.stopPropagation()}
                            onFocus={() => tool === "select" && setSelectedId(zone.id)}
                            onChange={(event) => handleRenameChange(zone.id, event.target.value)}
                            onBlur={() => handleRenameCommit(zone.id)}
                            onKeyDown={(event) => {
                              if (event.key === "Enter") (event.target as HTMLInputElement).blur();
                              if (event.key === "Escape") {
                                const saved = savedZones.find((z) => z.id === zone.id);
                                if (saved) {
                                  applyZones(localZonesRef.current.map((z) => (z.id === zone.id ? { ...z, name: saved.name } : z)));
                                }
                                (event.target as HTMLInputElement).blur();
                              }
                            }}
                            aria-label={`Nombre de la zona ${zone.name}`}
                          />
                          <button
                            type="button"
                            className={cx("zone-delete-btn", confirmDeleteId === zone.id && "confirm")}
                            disabled={locked || saving}
                            onClick={(event) => {
                              event.stopPropagation();
                              handleDelete(zone.id);
                            }}
                            title={confirmDeleteId === zone.id ? "Confirmar eliminación" : "Eliminar zona"}
                            aria-label={confirmDeleteId === zone.id ? "Confirmar eliminación" : `Eliminar zona ${zone.name}`}
                          >
                            {confirmDeleteId === zone.id ? <span>¿Eliminar?</span> : <Trash2 size={16} />}
                          </button>
                        </div>
                        <div className="zone-item-meta">
                          <span className={cx("type-badge", isAvoid && "avoid")}>{isAvoid ? "Evitar" : "Limpieza"}</span>
                          <span>{zone.points.length} vértices</span>
                          <span>{fmtNumber(polygonArea(zone.points), 2)} m²</span>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
            <p className="zones-tip">
              <Info size={14} />
              Las zonas de limpieza no deben solaparse. Las de evitar se rodean automáticamente con un margen de
              seguridad.
            </p>
          </section>

          <section className="card route-summary-card">
            <div className="card-head">
              <div className="card-title-wrap">
                <span className="icon-badge teal">
                  <RouteIcon size={18} />
                </span>
                <div>
                  <h2>Vista previa de ruta</h2>
                  <p>Recorrido calculado con las zonas guardadas.</p>
                </div>
              </div>
              {previewLoading && <Loader2 size={18} className="spin muted-icon" />}
            </div>

            {directMode ? (
              <div className="inline-alert info compact">
                <Info size={16} />
                <span>
                  Estrategia <strong>{spotMode ? "Limpieza por punto" : "AUTO supervisado"}</strong>: las zonas de
                  limpieza son de referencia y no generan una ruta. Las <strong>zonas de evitar</strong> se vigilan
                  durante la limpieza {spotMode ? "Punto" : "AUTO"}: si la barredora se acerca, la app envía
                  izquierda/derecha/atrás para alejarla.
                </span>
              </div>
            ) : savedCleanIds.length === 0 ? (
              <div className="planning-row muted">
                <Info size={17} />
                <span>Dibuja y guarda al menos una zona de limpieza para calcular la ruta.</span>
              </div>
            ) : previewError ? (
              <div className="inline-alert warning compact">
                <AlertTriangle size={15} />
                <span>{previewError}</span>
              </div>
            ) : previewRoute ? (
              <>
                <div className="preview-stats">
                  <div>
                    <span>Distancia total</span>
                    <strong>{fmtNumber(previewRoute.stats.distance_m)} m</strong>
                  </div>
                  <div>
                    <span>Franjas</span>
                    <strong>{previewRoute.stats.lanes}</strong>
                  </div>
                  <div>
                    <span>Tiempo estimado</span>
                    <strong>{fmtDuration(previewRoute.stats.estimated_seconds)}</strong>
                  </div>
                  <div>
                    <span>Superficie</span>
                    <strong>{fmtNumber(previewRoute.stats.area_m2)} m²</strong>
                  </div>
                </div>
                <div className="route-summary-meta">
                  <span>
                    {previewRoute.start_source === "dock" ? "Inicio desde la base" : "Inicio desde la posición actual de la barredora"}
                  </span>
                  <span>{previewRoute.stats.zones} zona{previewRoute.stats.zones === 1 ? "" : "s"} incluida{previewRoute.stats.zones === 1 ? "" : "s"}</span>
                </div>
                {previewRoute.skipped_zones.length > 0 && (
                  <div className="inline-alert warning compact">
                    <AlertTriangle size={15} />
                    <span>
                      Sin superficie limpiable: {previewRoute.skipped_zones.map((z) => `${z.name} (${z.reason.toLowerCase()})`).join(", ")}.
                    </span>
                  </div>
                )}
              </>
            ) : (
              <div className="planning-row muted">
                <Loader2 size={17} className="spin" />
                <span>Calculando la ruta…</span>
              </div>
            )}

            <div className="route-summary-actions">
              <Link to="/" className="btn btn-secondary btn-sm">
                Ir al panel de control
              </Link>
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
