import { useId, useRef, useState } from "react";
import type { DashCombo } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { compact, periodLabel } from "../utils/format";
import { PALETTE, gradientCss } from "./StackedBars";

type F = DashCombo["fields"][number];
const H = 280, PAD = { l: 68, r: 56, t: 24, b: 40 };
const num = (v: string | null | undefined) => (v === null || v === undefined ? null : Number(v));

/** Комбинированная диаграмма: столбцы с градиентной заливкой и линия поверх.
 *  Столбцы — поля без процентов (несколько полей — рядом). Линия: проценты (правая шкала); если процентных полей нет —
 *  линия тренда по вершинам первого ряда столбцов. Подробности по периоду — во всплывающей подсказке. */
export default function ComboChart({ data, label }: { data: DashCombo; label: string }) {
  const id = useId().replace(/:/g, "");
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ i: number; x: number; y: number } | null>(null);
  const bars = data.fields.filter((f) => f.output_type !== "percent");
  const pcts = data.fields.filter((f) => f.output_type === "percent");
  const periods = data.periods;
  if (!periods.length || !data.fields.some((f) => Object.values(f.series).some((v) => v !== null))) return null;

  const color = (f: F) => f.color ?? PALETTE[data.fields.indexOf(f) % PALETTE.length];
  const W = Math.max(560, periods.length * 76 + PAD.l + PAD.r);
  const plotH = H - PAD.t - PAD.b, plotW = W - PAD.l - PAD.r;
  const barVals = bars.flatMap((f) => periods.map((p) => num(f.series[p]))).filter((v): v is number => v !== null);
  const max = Math.max(1e-9, ...barVals, 0), min = Math.min(0, ...barVals);
  const y = (v: number) => PAD.t + ((max - v) / (max - min)) * plotH;
  const pctVals = pcts.flatMap((f) => periods.map((p) => num(f.series[p]))).filter((v): v is number => v !== null);
  const pMax = Math.max(1e-9, ...pctVals, 0), pMin = Math.min(0, ...pctVals);
  const yr = (v: number) => PAD.t + ((pMax - v) / (pMax - pMin)) * plotH;
  const slot = plotW / periods.length, k = Math.max(1, bars.length), bw = Math.min(40, (slot * 0.68) / k);
  const cx = (i: number) => PAD.l + slot * i + slot / 2;

  // линии: процентные ряды (правая шкала) или тренд первого ряда столбцов (левая шкала)
  const lines = pcts.length
    ? pcts.map((f) => ({ f, pts: periods.map((p, i) => ({ i, v: num(f.series[p]) })).filter((q) => q.v !== null).map((q) => ({ x: cx(q.i), y: yr(q.v as number) })) }))
    : bars.slice(0, 1).map((f) => ({ f, pts: periods.map((p, i) => ({ i, v: num(f.series[p]) })).filter((q) => q.v !== null).map((q) => ({ x: cx(q.i) + (bars.length > 1 ? 0 : 0), y: y(q.v as number) })) }));
  const path = (pts: { x: number; y: number }[]) => {            // плавная кривая (Catmull-Rom → Bezier)
    if (pts.length < 2) return "";
    return pts.map((p, i) => {
      if (i === 0) return `M${p.x},${p.y}`;
      const p0 = pts[i - 2] ?? pts[i - 1], p1 = pts[i - 1], p3 = pts[i + 1] ?? p;
      const c1 = { x: p1.x + (p.x - p0.x) / 6, y: p1.y + (p.y - p0.y) / 6 }, c2 = { x: p.x - (p3.x - p1.x) / 6, y: p.y - (p3.y - p1.y) / 6 };
      return `C${c1.x},${c1.y} ${c2.x},${c2.y} ${p.x},${p.y}`;
    }).join(" ");
  };
  const ticks = [0, 0.5, 1].map((t) => min + (max - min) * t);
  const show = (e: { clientX: number; clientY: number }, i: number) => { const r = box.current?.getBoundingClientRect(); if (r) setTip({ i, x: e.clientX - r.left, y: e.clientY - r.top }); };

  return (
    <div className="chart" ref={box} onMouseLeave={() => setTip(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} className="stacked combo" role="img" aria-label={label} preserveAspectRatio="xMidYMid meet">
        <defs>
          {bars.map((f, i) => (
            <linearGradient key={f.code} id={`${id}b${i}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color(f)} stopOpacity="0.95" /><stop offset="100%" stopColor={color(f)} stopOpacity="0.28" /></linearGradient>
          ))}
          {lines.map((l, i) => (
            <linearGradient key={l.f.code} id={`${id}l${i}`} x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stopColor={PALETTE[(i + 1) % PALETTE.length]} /><stop offset="55%" stopColor={PALETTE[(i + 4) % PALETTE.length]} /><stop offset="100%" stopColor={PALETTE[(i + 2) % PALETTE.length]} /></linearGradient>
          ))}
        </defs>
        {ticks.map((t) => (
          <g key={t}><line x1={PAD.l} x2={W - PAD.r} y1={y(t)} y2={y(t)} className="gb-axis" strokeDasharray={t === 0 ? undefined : "3 3"} /><text x={PAD.l - 8} y={y(t) + 4} textAnchor="end" className="gb-val">{compact(t)}</text></g>
        ))}
        {pcts.length > 0 && [pMin, (pMin + pMax) / 2, pMax].map((t) => <text key={t} x={W - PAD.r + 8} y={yr(t) + 4} className="gb-val">{t.toFixed(0)}%</text>)}
        {periods.map((p, i) => (
          <g key={p}>
            {bars.map((f, j) => {
              const v = num(f.series[p]);
              if (v === null || v === 0) return null;
              const x = cx(i) - (bw * k) / 2 + bw * j;
              return <rect key={f.code} x={x + 1} y={Math.min(y(v), y(0))} width={Math.max(2, bw - 2)} height={Math.max(1, Math.abs(y(v) - y(0)))} rx={3} fill={`url(#${id}b${j})`} />;
            })}
            <text x={cx(i)} y={H - PAD.b + 18} textAnchor="middle" className="gb-label">{periodLabel(p)}</text>
            <rect x={PAD.l + slot * i} y={PAD.t} width={slot} height={plotH} fill="transparent" tabIndex={0} aria-label={`${periodLabel(p)}: ${data.fields.map((f) => `${f.name} ${formatCell(f.series[p], { ...f, negative_style: "plain" }).text}`).join(", ")}`}
              onMouseEnter={(e) => show(e, i)} onMouseMove={(e) => show(e, i)} onFocus={(e) => { const r = (e.target as SVGRectElement).getBoundingClientRect(); show({ clientX: r.left + r.width / 2, clientY: r.top + 20 }, i); }} onBlur={() => setTip(null)} />
          </g>
        ))}
        {lines.map((l, i) => (
          <g key={l.f.code} pointerEvents="none">
            <path d={path(l.pts)} fill="none" stroke={`url(#${id}l${i})`} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
            {l.pts.map((p, n) => <circle key={n} cx={p.x} cy={p.y} r="4" fill="#fff" stroke={PALETTE[(i + 4) % PALETTE.length]} strokeWidth="2" />)}
          </g>
        ))}
      </svg>
      <ul className="legend-list">
        {bars.map((f) => <li key={f.code}><i className="sw" style={{ background: gradientCss(color(f)) }} />{f.name}</li>)}
        {lines.map((l, i) => <li key={l.f.code}><i className="sw line" style={{ background: `linear-gradient(90deg, ${PALETTE[(i + 1) % PALETTE.length]}, ${PALETTE[(i + 2) % PALETTE.length]})` }} />{pcts.length ? `${l.f.name} (правая шкала)` : `Тренд: ${l.f.name}`}</li>)}
      </ul>
      {tip && (
        <div className="chart-tip" role="tooltip" style={{ left: Math.min(tip.x + 14, (box.current?.clientWidth ?? 600) - 240), top: Math.max(0, tip.y - 12) }}>
          <b>{periodLabel(periods[tip.i])}</b>
          <ul>{data.fields.filter((f) => f.series[periods[tip.i]] != null).map((f) => <li key={f.code}><i className="sw" style={{ background: gradientCss(color(f)) }} />{f.name}: <b>{formatCell(f.series[periods[tip.i]], { ...f, negative_style: "plain" }).text}</b></li>)}</ul>
        </div>
      )}
    </div>
  );
}
