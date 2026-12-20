import { useId, useRef, useState } from "react";
import type { DashPie } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { compact } from "../utils/format";
import { PALETTE, gradientCss, useHidden } from "./StackedBars";

type S = DashPie["slices"][number];
const R = 96, C = 110, RI = 60;                          // внешний и внутренний радиус кольца

/** Круговая диаграмма: сектор = итог поля за период по выбранным магазинам. Только положительные значения; нет значений — не рисуется. */
export default function PieChart({ data, label, nameHeader = "Название", valueHeader = "Значение" }: { data: DashPie; label: string; nameHeader?: string; valueHeader?: string }) {
  const uid = useId().replace(/:/g, "");
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ s: S; x: number; y: number } | null>(null);
  const { hidden, toggle } = useHidden();
  const all = data.slices.filter((s) => Number(s.value) > 0);
  const slices = all.filter((s) => !hidden.has(s.code));                  // скрытые кликом по строке легенды секторы не рисуются
  const total = slices.reduce((a, s) => a + Number(s.value), 0);
  if (!all.length) return null;
  const color = (s: S) => s.color ?? PALETTE[all.indexOf(s) % PALETTE.length];
  let angle = -Math.PI / 2;
  const arcs = slices.map((s, i) => {
    const a = (Number(s.value) / total) * Math.PI * 2;
    const [x1, y1] = [C + R * Math.cos(angle), C + R * Math.sin(angle)];
    angle += a;
    const [x2, y2] = [C + R * Math.cos(angle), C + R * Math.sin(angle)];
    const [xi2, yi2] = [C + RI * Math.cos(angle), C + RI * Math.sin(angle)];
    const [xi1, yi1] = [C + RI * Math.cos(angle - a), C + RI * Math.sin(angle - a)];
    const big = a > Math.PI ? 1 : 0;
    return { s, i, d: slices.length === 1 ? "" : `M${x1},${y1} A${R},${R} 0 ${big} 1 ${x2},${y2} L${xi2},${yi2} A${RI},${RI} 0 ${big} 0 ${xi1},${yi1} Z` };
  });
  const show = (e: { clientX: number; clientY: number }, s: S) => { const r = box.current?.getBoundingClientRect(); if (r) setTip({ s, x: e.clientX - r.left, y: e.clientY - r.top }); };
  const extras = data.extras ?? [];
  const cols = { gridTemplateColumns: `14px minmax(0,1fr) auto${extras.map(() => " auto").join("")} 52px` };
  const share = (s: S) => `${((Number(s.value) / total) * 100).toFixed(1).replace(".", ",")}%`;
  return (
    <div className="pie" ref={box} onMouseLeave={() => setTip(null)}>
      <svg viewBox={`0 0 ${C * 2} ${C * 2}`} className="pie-svg" role="img" aria-label={label}>
        <defs>
          {slices.map((s, i) => (
            <linearGradient key={s.code} id={`${uid}p${i}`} x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stopColor={color(s)} stopOpacity="0.55" /><stop offset="100%" stopColor={color(s)} stopOpacity="1" /></linearGradient>
          ))}
        </defs>
        {slices.length === 1
          ? <circle cx={C} cy={C} r={(R + RI) / 2} fill="none" stroke={`url(#${uid}p0)`} strokeWidth={R - RI} className="seg" tabIndex={0} aria-label={`${slices[0].name}: 100%`} onMouseMove={(e) => show(e, slices[0])} />
          : arcs.map(({ s, i, d }) => <path key={s.code} d={d} fill={`url(#${uid}p${i})`} stroke="#fff" strokeWidth="2" strokeLinejoin="round" className="seg" tabIndex={0} aria-label={`${s.name}: ${formatCell(s.value, { ...s, negative_style: "plain" }).text}, ${share(s)}`}
            onMouseEnter={(e) => show(e, s)} onMouseMove={(e) => show(e, s)} onFocus={(e) => { const r = (e.target as SVGPathElement).getBoundingClientRect(); show({ clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 }, s); }} onBlur={() => setTip(null)} />)}
        <text x={C} y={C + 7} textAnchor="middle" className="donut-total">{compact(total)}</text>
      </svg>
      <ul className="pie-legend">
        <li className="pie-head" aria-hidden="true" style={cols}><span /><span>{nameHeader}</span><span className="pie-val">{valueHeader}</span>{extras.map((e) => <span key={e.code} className="pie-val">{e.name}</span>)}<span className="pie-share">Доля</span></li>
        {all.map((s) => <li key={s.code} style={cols} className={hidden.has(s.code) ? "off" : undefined}><i className="sw" style={{ background: gradientCss(color(s)) }} /><button type="button" className={`legend-btn pie-name${hidden.has(s.code) ? " off" : ""}`} aria-pressed={!hidden.has(s.code)} title={hidden.has(s.code) ? "Показать на диаграмме" : "Скрыть с диаграммы"} onClick={() => toggle(s.code)}>{s.name}{s.sub && <span className="pie-sub" style={s.subColor ? { color: s.subColor, opacity: 0.85 } : undefined}> {s.sub}</span>}</button><span className="pie-val">{formatCell(s.value, { ...s, negative_style: "plain" }).text}</span>{extras.map((e) => <span key={e.code} className="pie-val">{formatCell(s.extra?.[e.code], { ...e, negative_style: "plain" }).text}</span>)}<span className="muted small pie-share">{hidden.has(s.code) ? "" : share(s)}</span></li>)}
      </ul>
      {tip && (
        <div className="chart-tip" role="tooltip" style={{ left: Math.min(tip.x + 14, (box.current?.clientWidth ?? 400) - 230), top: Math.max(0, tip.y - 12) }}>
          <b>{tip.s.name}</b>{tip.s.sub && <span className="muted"> · {tip.s.sub}</span>}<ul><li>{formatCell(tip.s.value, { ...tip.s, negative_style: "plain" }).text} · {share(tip.s)} от суммы</li></ul>
        </div>
      )}
    </div>
  );
}
