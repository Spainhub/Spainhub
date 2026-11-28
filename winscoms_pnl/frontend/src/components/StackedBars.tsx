import { useRef, useState } from "react";
import { compact } from "../utils/format";

export interface Seg { key: string; label: string; color: string; value: number | null; text: string }
export interface BarItem { id: string; label: string; sublabel?: string; segs: Seg[] }

const H = 260, PAD = { l: 12, r: 12, t: 26, b: 46 };
export const PALETTE = ["#4f7cff", "#f26a1b", "#23a26d", "#a23ee6", "#e0b000", "#12a8c4", "#d6457f", "#7a869a"];

/** Столбчатая диаграмма с накоплением: столбец = элемент (магазин, период), сегмент = показатель/маркетплейс.
 *  Положительные значения растут вверх, отрицательные — вниз от нулевой линии. Подробности — во всплывающей подсказке (наведение / фокус). */
export default function StackedBars({ bars, label, empty = "Нет данных за период" }: { bars: BarItem[]; label: string; empty?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ bar: BarItem; seg: string; x: number; y: number } | null>(null);
  const has = bars.some((b) => b.segs.some((s) => s.value !== null));
  if (!has) return <p className="muted chart-empty">{empty}</p>;

  const W = Math.max(520, bars.length * 84 + PAD.l + PAD.r);
  const pos = (b: BarItem) => b.segs.reduce((a, s) => a + (s.value !== null && s.value > 0 ? s.value : 0), 0);
  const neg = (b: BarItem) => b.segs.reduce((a, s) => a + (s.value !== null && s.value < 0 ? s.value : 0), 0);
  const max = Math.max(1e-9, ...bars.map(pos)), min = Math.min(0, ...bars.map(neg));
  const plotH = H - PAD.t - PAD.b;
  const y = (v: number) => PAD.t + ((max - v) / (max - min)) * plotH;
  const slot = (W - PAD.l - PAD.r) / bars.length, bw = Math.min(56, slot * 0.6);

  const show = (e: { clientX: number; clientY: number }, bar: BarItem, seg: string) => {
    const r = box.current?.getBoundingClientRect();
    if (r) setTip({ bar, seg, x: e.clientX - r.left, y: e.clientY - r.top });
  };
  const legend = Array.from(new Map(bars.flatMap((b) => b.segs).map((s) => [s.key, s])).values());

  return (
    <div className="chart" ref={box} onMouseLeave={() => setTip(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} className="stacked" role="img" aria-label={label} preserveAspectRatio="xMidYMid meet">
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
                  <rect key={s.key} x={x} y={top} width={bw} height={Math.max(1, bottom - top)} fill={s.color} className="seg" tabIndex={0}
                    aria-label={`${b.label}: ${s.label} ${s.text}`}
                    onMouseEnter={(e) => show(e, b, s.key)} onMouseMove={(e) => show(e, b, s.key)} onFocus={(e) => { const r = (e.target as SVGRectElement).getBoundingClientRect(); show({ clientX: r.left + r.width, clientY: r.top }, b, s.key); }}
                    onBlur={() => setTip(null)} />
                );
              })}
              <text x={x + bw / 2} y={Math.min(y(up), y(0)) - 6} textAnchor="middle" className="gb-val">{b.segs.some((s) => s.value !== null) ? compact(total) : "н/д"}</text>
              <text x={x + bw / 2} y={H - PAD.b + 16} textAnchor="middle" className="gb-label"><title>{b.label}</title>{b.label.length > 12 ? `${b.label.slice(0, 11)}…` : b.label}</text>
              {b.sublabel && <text x={x + bw / 2} y={H - PAD.b + 31} textAnchor="middle" className="gb-sub">{b.sublabel}</text>}
            </g>
          );
        })}
      </svg>
      <ul className="legend-list">{legend.map((s) => <li key={s.key}><i className="sw" style={{ background: s.color }} />{s.label}</li>)}</ul>
      {tip && (
        <div className="chart-tip" role="tooltip" style={{ left: Math.min(tip.x + 14, (box.current?.clientWidth ?? 600) - 230), top: Math.max(0, tip.y - 12) }}>
          <b>{tip.bar.label}</b>{tip.bar.sublabel && <span className="muted"> · {tip.bar.sublabel}</span>}
          <ul>
            {tip.bar.segs.map((s) => {
              const sum = pos(tip.bar);
              const share = s.value !== null && s.value > 0 && sum > 0 ? ` · ${((s.value / sum) * 100).toFixed(0)}%` : "";
              return <li key={s.key} className={s.key === tip.seg ? "on" : ""}><i className="sw" style={{ background: s.color }} />{s.label}: <b>{s.value === null ? "нет данных" : s.text}</b>{share}</li>;
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
