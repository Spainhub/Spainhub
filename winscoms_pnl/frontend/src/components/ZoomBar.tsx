import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as RPointerEvent } from "react";

export interface Zoom { start: number; count: number }

/** Окно просмотра диаграммы: start — первый видимый элемент, count — сколько элементов видно. Сбрасывается при смене числа элементов. */
export function useZoom(n: number): { zoom: Zoom; setZoom: (z: Zoom) => void; reset: () => void } {
  const [zoom, set] = useState<Zoom>({ start: 0, count: n });
  useEffect(() => { set({ start: 0, count: n }); }, [n]);
  const clamp = useCallback((z: Zoom): Zoom => {
    const count = Math.max(Math.min(2, n), Math.min(n, Math.round(z.count)));
    return { count, start: Math.max(0, Math.min(n - count, Math.round(z.start))) };
  }, [n]);
  return { zoom: n ? clamp(zoom) : { start: 0, count: 0 }, setZoom: (z) => set(clamp(z)), reset: () => set({ start: 0, count: n }) };
}

/** Ползунок под диаграммой: тяните «окно» — прокрутка; тяните его края — масштаб; «Весь график» возвращает полный вид.
 *  С клавиатуры: ← → прокрутка, + / − масштаб, Home / End — к началу / концу. */
export default function ZoomBar({ n, zoom, onChange, label }: { n: number; zoom: Zoom; onChange: (z: Zoom) => void; label: string }) {
  const track = useRef<HTMLDivElement>(null);
  const drag = useRef<{ mode: "move" | "left" | "right"; x: number; z: Zoom } | null>(null);
  if (n < 3) return null;
  const full = zoom.count >= n;
  const unit = () => (track.current?.clientWidth ?? 1) / n;                                   // пикселей на один элемент

  const down = (mode: "move" | "left" | "right") => (e: RPointerEvent) => {
    e.preventDefault(); e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    drag.current = { mode, x: e.clientX, z: zoom };
  };
  const move = (e: RPointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dn = Math.round((e.clientX - d.x) / unit());
    if (d.mode === "move") onChange({ start: d.z.start + dn, count: d.z.count });
    else if (d.mode === "left") { const s = Math.min(d.z.start + dn, d.z.start + d.z.count - 2); onChange({ start: s, count: d.z.start + d.z.count - s }); }
    else onChange({ start: d.z.start, count: d.z.count + dn });
  };
  const up = () => { drag.current = null; };
  const key = (e: KeyboardEvent) => {
    const k = e.key;
    if (k === "ArrowLeft") onChange({ ...zoom, start: zoom.start - 1 });
    else if (k === "ArrowRight") onChange({ ...zoom, start: zoom.start + 1 });
    else if (k === "Home") onChange({ ...zoom, start: 0 });
    else if (k === "End") onChange({ ...zoom, start: n });
    else if (k === "+" || k === "=") onChange({ start: zoom.start + 0.5, count: zoom.count - 1 });
    else if (k === "-" || k === "_") onChange({ start: zoom.start - 0.5, count: zoom.count + 1 });
    else return;
    e.preventDefault();
  };
  const trackClick = (e: RPointerEvent) => {                                                  // клик по дорожке — окно центрируется на этом месте
    if (e.target !== track.current) return;
    const r = track.current!.getBoundingClientRect();
    onChange({ start: ((e.clientX - r.left) / r.width) * n - zoom.count / 2, count: zoom.count });
  };
  return (
    <div className="zoombar" onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <div className="zoom-track" ref={track} onPointerDown={trackClick}>
        <div className={`zoom-thumb ${full ? "full" : ""}`} role="slider" tabIndex={0} aria-label={label} aria-valuemin={0} aria-valuemax={Math.max(0, n - zoom.count)} aria-valuenow={zoom.start}
          aria-valuetext={`показаны ${zoom.start + 1}–${zoom.start + zoom.count} из ${n}`} onKeyDown={key} onPointerDown={down("move")}
          style={{ left: `${(zoom.start / n) * 100}%`, width: `${(zoom.count / n) * 100}%` }}>
          <span className="zoom-handle l" aria-hidden="true" onPointerDown={down("left")} />
          <span className="zoom-grip" aria-hidden="true" />
          <span className="zoom-handle r" aria-hidden="true" onPointerDown={down("right")} />
        </div>
      </div>
      <button type="button" className="zoom-reset" disabled={full} onClick={() => onChange({ start: 0, count: n })}>Весь график</button>
    </div>
  );
}
