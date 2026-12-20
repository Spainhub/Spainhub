import { useId, useRef, useState } from "react";
import { useWidth } from "./useWidth";
import ZoomBar, { useZoom } from "./ZoomBar";
import { compact } from "../utils/format";
import { delta } from "../utils/delta";

export interface Seg { key: string; label: string; color: string; value: number | null; text: string }
export interface BarItem { id: string; label: string; sublabel?: string; subColor?: string; segs: Seg[] }

const PAD = { l: 6, r: 6, t: 20, b: 40 }, MIN_SLOT = 56;
/** Шаг подписей оси: показываем каждую k-ю, чтобы подписи соседних столбцов не налезали друг на друга (ширина знака ≈ 6,5 px). */
export const labelStep = (slot: number, longest: number) => Math.max(1, Math.ceil((longest * 6.5 + 8) / Math.max(1, slot)));
export const PALETTE = ["#4f7cff", "#f26a1b", "#23a26d", "#a23ee6", "#e0b000", "#12a8c4", "#d6457f", "#7a869a"];
/** Градиент элемента диаграммы: насыщенный сверху → светлее снизу (единый вид всех диаграмм). */
export const gradientCss = (c: string) => `linear-gradient(180deg, ${c}f2, ${c}66)`;

/** Элемент легенды-переключатель: клик скрывает ряд на диаграмме, подпись зачёркивается; повторный клик возвращает ряд. */
export function LegendToggle({ off, onToggle, children }: { off: boolean; onToggle: () => void; children: React.ReactNode }) {
  return <li><button type="button" className={`legend-btn${off ? " off" : ""}`} aria-pressed={!off} title={off ? "Показать на диаграмме" : "Скрыть с диаграммы"} onClick={onToggle}>{children}</button></li>;
}
export function useHidden() {
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const toggle = (k: string) => setHidden((h) => { const n = new Set(h); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  return { hidden, toggle };
}

/** Столбчатая диаграмма с накоплением: столбец = элемент (магазин, период), сегмент = показатель/маркетплейс.
 *  Положительные значения растут вверх, отрицательные — вниз от нулевой линии. Подробности — во всплывающей подсказке (наведение / фокус). */
export default function StackedBars({ bars: all, label, empty = "Нет данных за период", zoomable = false, trend = false }: { bars: BarItem[]; label: string; empty?: string; zoomable?: boolean; trend?: boolean }) {
  const uid = useId().replace(/:/g, "");
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ bar: BarItem; seg: string; x: number; y: number } | null>(null);
  const { hidden, toggle } = useHidden();
  const legend = Array.from(new Map(all.flatMap((b) => b.segs).map((s) => [s.key, s])).values());      // легенда — по всем рядам, скрытые зачёркнуты
  const shown = all.map((b) => ({ ...b, segs: b.segs.filter((s) => !hidden.has(s.key)) }));
  const withData = shown.filter((b) => b.segs.some((s) => s.value !== null && s.value !== 0));   // столбцы без данных (нет значений или все нули) не рисуем
  const has = withData.length > 0;
  const { zoom, setZoom } = useZoom(withData.length);
  const bars = zoomable ? withData.slice(zoom.start, zoom.start + zoom.count) : withData;
  const width = useWidth(box, has);
  const legendEl = <ul className="legend-list top">{legend.map((s) => <LegendToggle key={s.key} off={hidden.has(s.key)} onToggle={() => toggle(s.key)}><i className="sw" style={{ background: gradientCss(s.color) }} />{s.label}</LegendToggle>)}</ul>;
  if (!has) return legend.length && hidden.size ? <div className="chart">{legendEl}<p className="muted chart-empty">Все ряды скрыты — нажмите на подпись в легенде</p></div> : <p className="muted chart-empty">{empty}</p>;

  const W = Math.max(width, bars.length * MIN_SLOT + PAD.l + PAD.r);
  const H = Math.round(Math.min(320, Math.max(200, W * 0.24)));      // высота растёт с шириной: пропорции сохраняются, график не вытягивается в «ленту»
  const pos = (b: BarItem) => b.segs.reduce((a, s) => a + (s.value !== null && s.value > 0 ? s.value : 0), 0);
  const neg = (b: BarItem) => b.segs.reduce((a, s) => a + (s.value !== null && s.value < 0 ? s.value : 0), 0);
  const max = Math.max(1e-9, ...bars.map(pos)), min = Math.min(0, ...bars.map(neg));
  const plotH = H - PAD.t - PAD.b;
  const y = (v: number) => PAD.t + ((max - v) / (max - min)) * plotH;
  const slot = (W - PAD.l - PAD.r) / bars.length, bw = Math.min(96, slot * 0.6);
  const step = labelStep(slot, Math.max(...bars.map((b) => Math.max(Math.min(b.label.length, 12), (b.sublabel ?? "").length))));

  const show = (e: { clientX: number; clientY: number }, bar: BarItem, seg: string) => {
    const r = box.current?.getBoundingClientRect();
    if (r) setTip({ bar, seg, x: e.clientX - r.left, y: e.clientY - r.top });
  };
  const gid = (key: string) => `${uid}g${legend.findIndex((l) => l.key === key)}`;

  return (
    <div className="chart" ref={box} onMouseLeave={() => setTip(null)}>
      {legendEl}
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="stacked" role="img" aria-label={label} preserveAspectRatio="xMidYMid meet">
        <defs>
          {legend.map((l, i) => (
            <linearGradient key={l.key} id={`${uid}g${i}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={l.color} stopOpacity="0.95" /><stop offset="100%" stopColor={l.color} stopOpacity="0.4" /></linearGradient>
          ))}
        </defs>
        <line x1={PAD.l} x2={W - PAD.r} y1={y(0)} y2={y(0)} className="gb-axis" />
        {bars.map((b, i) => {
          const x = PAD.l + slot * i + (slot - bw) / 2;
          let up = 0, down = 0;
          const total = b.segs.reduce((a, s) => a + (s.value ?? 0), 0);
          return (
            <g key={b.id} data-bar={b.id}>
              {b.segs.filter((s) => s.value !== null && s.value !== 0).map((s) => {
                const v = s.value as number;
                const top = v > 0 ? y(up + v) : y(down), bottom = v > 0 ? y(up) : y(down + v);
                if (v > 0) up += v; else down += v;
                return (
                  <rect key={s.key} x={x} y={top} width={bw} height={Math.max(1, bottom - top)} rx={3} fill={`url(#${gid(s.key)})`} className="seg" tabIndex={0}
                    aria-label={`${b.label}: ${s.label} ${s.text}`}
                    onMouseEnter={(e) => show(e, b, s.key)} onMouseMove={(e) => show(e, b, s.key)} onFocus={(e) => { const r = (e.target as SVGRectElement).getBoundingClientRect(); show({ clientX: r.left + r.width, clientY: r.top }, b, s.key); }}
                    onBlur={() => setTip(null)} />
                );
              })}
              <text x={x + bw / 2} y={Math.min(y(up), y(0)) - 6} textAnchor="middle" className="gb-val">{b.segs.some((s) => s.value !== null) ? compact(total) : ""}</text>
              {i % step === 0 && <text x={x + bw / 2} y={H - PAD.b + 16} textAnchor="middle" className="gb-label"><title>{b.label}</title>{b.label.length > 12 && step === 1 && slot < 90 ? `${b.label.slice(0, 11)}…` : b.label}</text>}
              {b.sublabel && i % step === 0 && <text x={x + bw / 2} y={H - PAD.b + 31} textAnchor="middle" className="gb-sub" style={b.subColor ? { fill: b.subColor } : undefined}>{b.sublabel}</text>}
            </g>
          );
        })}
      </svg>
      {zoomable && <ZoomBar n={withData.length} zoom={zoom} onChange={setZoom} label={`Масштаб и прокрутка: ${label}`} />}
      {tip && (
        <div className="chart-tip" role="tooltip" style={{ left: Math.min(tip.x + 14, (box.current?.clientWidth ?? 600) - 230), top: Math.max(0, tip.y - 12) }}>
          <b>{tip.bar.label}</b>{tip.bar.sublabel && <span className="muted"> · {tip.bar.sublabel}</span>}
          {trend && (() => {                                       // динамика по периодам: изменение суммы столбца к предыдущему периоду
            const i = withData.findIndex((b) => b.id === tip.bar.id);
            const sum = (b: BarItem) => b.segs.reduce((a, x) => a + (x.value ?? 0), 0);
            const d = i > 0 ? delta(sum(withData[i]), sum(withData[i - 1])) : null;
            return d ? <div className="small">К прошлому периоду: <span className={`delta ${d.dir}`}>{d.text}</span></div> : null;
          })()}
          <ul>
            {tip.bar.segs.filter((s) => s.value !== null).map((s) => {
              const sum = pos(tip.bar);
              const share = s.value !== null && s.value > 0 && sum > 0 ? ` · ${((s.value / sum) * 100).toFixed(0)}%` : "";
              return <li key={s.key} className={s.key === tip.seg ? "on" : ""}><i className="sw" style={{ background: gradientCss(s.color) }} />{s.label}: <b>{s.text}</b>{share}</li>;
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
