import { useRef, useState } from "react";
import type { DashPie } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { PALETTE } from "./StackedBars";

type S = DashPie["slices"][number];
const R = 96, C = 110;

/** Круговая диаграмма: сектор = итог поля за период по выбранным магазинам. Только положительные значения; нет значений — не рисуется. */
export default function PieChart({ data, label }: { data: DashPie; label: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ s: S; x: number; y: number } | null>(null);
  const slices = data.slices.filter((s) => Number(s.value) > 0);
  const total = slices.reduce((a, s) => a + Number(s.value), 0);
  if (!slices.length || total <= 0) return null;
  const color = (s: S, i: number) => s.color ?? PALETTE[i % PALETTE.length];
  let angle = -Math.PI / 2;
  const arcs = slices.map((s, i) => {
    const a = (Number(s.value) / total) * Math.PI * 2;
    const [x1, y1] = [C + R * Math.cos(angle), C + R * Math.sin(angle)];
    angle += a;
    const [x2, y2] = [C + R * Math.cos(angle), C + R * Math.sin(angle)];
    return { s, i, d: slices.length === 1 ? "" : `M${C},${C} L${x1},${y1} A${R},${R} 0 ${a > Math.PI ? 1 : 0} 1 ${x2},${y2} Z` };
  });
  const show = (e: { clientX: number; clientY: number }, s: S) => { const r = box.current?.getBoundingClientRect(); if (r) setTip({ s, x: e.clientX - r.left, y: e.clientY - r.top }); };
  const share = (s: S) => `${((Number(s.value) / total) * 100).toFixed(1).replace(".", ",")}%`;
  return (
    <div className="pie" ref={box} onMouseLeave={() => setTip(null)}>
      <svg viewBox={`0 0 ${C * 2} ${C * 2}`} className="pie-svg" role="img" aria-label={label}>
        {slices.length === 1
          ? <circle cx={C} cy={C} r={R} fill={color(slices[0], 0)} className="seg" tabIndex={0} aria-label={`${slices[0].name}: 100%`} onMouseMove={(e) => show(e, slices[0])} />
          : arcs.map(({ s, i, d }) => <path key={s.code} d={d} fill={color(s, i)} stroke="#fff" strokeWidth="2" className="seg" tabIndex={0} aria-label={`${s.name}: ${formatCell(s.value, { ...s, negative_style: "plain" }).text}, ${share(s)}`}
            onMouseEnter={(e) => show(e, s)} onMouseMove={(e) => show(e, s)} onFocus={(e) => { const r = (e.target as SVGPathElement).getBoundingClientRect(); show({ clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 }, s); }} onBlur={() => setTip(null)} />)}
      </svg>
      <ul className="pie-legend">
        {slices.map((s, i) => <li key={s.code}><i className="sw" style={{ background: color(s, i) }} /><span className="pie-name">{s.name}</span><span className="pie-val">{formatCell(s.value, { ...s, negative_style: "plain" }).text}</span><span className="muted small pie-share">{share(s)}</span></li>)}
      </ul>
      {tip && (
        <div className="chart-tip" role="tooltip" style={{ left: Math.min(tip.x + 14, (box.current?.clientWidth ?? 400) - 230), top: Math.max(0, tip.y - 12) }}>
          <b>{tip.s.name}</b><ul><li>{formatCell(tip.s.value, { ...tip.s, negative_style: "plain" }).text} · {share(tip.s)} от суммы</li></ul>
        </div>
      )}
    </div>
  );
}
