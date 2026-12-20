import { useId, useRef, useState } from "react";
import { useWidth } from "./useWidth";
import ZoomBar, { useZoom } from "./ZoomBar";
import type { DashCombo } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { compact, periodLabel } from "../utils/format";
import { delta } from "../utils/delta";
import { LegendToggle, PALETTE, gradientCss, labelStep, useHidden } from "./StackedBars";

type F = DashCombo["fields"][number];
const PAD = { l: 4, r: 4, t: 22, b: 34 };
const num = (v: string | null | undefined) => (v === null || v === undefined ? null : Number(v));

/** Комбинированная диаграмма: столбцы с градиентной заливкой и линия поверх.
 *  Столбцы — поля без процентов (несколько полей — рядом). Линия: проценты (правая шкала); если процентных полей нет —
 *  линия тренда по вершинам первого ряда столбцов. Подробности по периоду — во всплывающей подсказке. */
export default function ComboChart({ data, label }: { data: DashCombo; label: string }) {
  const id = useId().replace(/:/g, "");
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ i: number; x: number; y: number } | null>(null);
  const isLine = (f: F) => f.line ?? f.output_type === "percent";         // линия — сравниваемый показатель (задаёт администратор); проценты — всегда линией
  const { hidden, toggle } = useHidden();
  const allBars = data.fields.filter((f) => !isLine(f));
  const allLines = data.fields.filter(isLine);
  const bars = allBars.filter((f) => !hidden.has(f.code));                // скрытые кликом по легенде ряды на диаграмму не попадают
  const pcts = allLines.filter((f) => !hidden.has(f.code));
  const filled = data.periods.filter((p) => data.fields.some((f) => { const v = num(f.series[p]); return v !== null && v !== 0; }));      // колонки без данных (пустые месяцы) не рисуем
  const { zoom, setZoom } = useZoom(filled.length);
  const periods = filled.slice(zoom.start, zoom.start + zoom.count);
  const width = useWidth(box, periods.length);
  if (!periods.length || !data.fields.some((f) => Object.values(f.series).some((v) => v !== null))) return null;

  const lineColor = (f: F, _i?: number) => f.color ?? PALETTE[(allLines.indexOf(f) + 1) % PALETTE.length];       // линия — своим цветом поля
  const color = (f: F) => f.color ?? PALETTE[data.fields.indexOf(f) % PALETTE.length];
  const W = Math.max(width, periods.length * 64 + PAD.l + PAD.r);
  const H = Math.round(Math.min(340, Math.max(230, W * 0.22)));
  const plotH = H - PAD.t - PAD.b, plotW = W - PAD.l - PAD.r;
  const barVals = bars.flatMap((f) => periods.map((p) => num(f.series[p]))).filter((v): v is number => v !== null);
  const max = Math.max(1e-9, ...barVals, 0), min = Math.min(0, ...barVals);
  const y = (v: number) => PAD.t + ((max - v) / (max - min)) * plotH;
  const pctVals = pcts.flatMap((f) => periods.map((p) => num(f.series[p]))).filter((v): v is number => v !== null);
  const pMax = Math.max(1e-9, ...pctVals, 0), pMin = Math.min(0, ...pctVals);
  const yr = (v: number) => PAD.t + ((pMax - v) / (pMax - pMin)) * plotH;
  const slot = plotW / periods.length, k = Math.max(1, bars.length), bw = Math.min(64, (slot * 0.68) / k);
  const cx = (i: number) => PAD.l + slot * i + slot / 2;
  const step = labelStep(slot, Math.max(...periods.map((p) => periodLabel(p).length)));

  // линии: процентные ряды (правая шкала) или тренд первого ряда столбцов (левая шкала)
  const lines = pcts.map((f) => ({ f, pts: periods.map((p, i) => ({ i, v: num(f.series[p]) })).filter((q) => q.v !== null).map((q) => ({ x: cx(q.i), y: yr(q.v as number) })) }));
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
      <ul className="legend-list top">
        {allBars.map((f) => <LegendToggle key={f.code} off={hidden.has(f.code)} onToggle={() => toggle(f.code)}><i className="sw" style={{ background: gradientCss(color(f)) }} />{f.name}</LegendToggle>)}
        {allLines.map((f) => <LegendToggle key={f.code} off={hidden.has(f.code)} onToggle={() => toggle(f.code)}><i className="sw line" style={{ background: lineColor(f) }} />{`${f.name} (линия, правая шкала)`}</LegendToggle>)}
      </ul>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="stacked combo" role="img" aria-label={label}>
        <defs>
          {bars.map((f, i) => (
            <linearGradient key={f.code} id={`${id}b${i}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color(f)} stopOpacity="0.95" /><stop offset="100%" stopColor={color(f)} stopOpacity="0.28" /></linearGradient>
          ))}
          {lines.map((l, i) => (
            <linearGradient key={`a${l.f.code}`} id={`${id}a${i}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={lineColor(l.f, i)} stopOpacity="0.32" /><stop offset="100%" stopColor={lineColor(l.f, i)} stopOpacity="0.02" /></linearGradient>
          ))}
        </defs>
        {ticks.map((t) => (
          <g key={t}><line x1={PAD.l} x2={W - PAD.r} y1={y(t)} y2={y(t)} className="gb-axis" strokeDasharray={t === 0 ? undefined : "3 3"} /><text x={PAD.l + 2} y={y(t) - 4} className="gb-val gb-axis-val">{compact(t)}</text></g>
        ))}
        {pcts.length > 0 && [pMin, (pMin + pMax) / 2, pMax].map((t) => <text key={t} x={W - PAD.r - 2} y={yr(t) - 4} textAnchor="end" className="gb-val gb-axis-val">{pcts.every((f) => f.output_type === "percent") ? `${t.toFixed(0)}%` : compact(t)}</text>)}
        {lines.map((l, i) => l.pts.length > 1 && (
          <path key={`area${l.f.code}`} d={`${path(l.pts)} L${l.pts[l.pts.length - 1].x},${PAD.t + plotH} L${l.pts[0].x},${PAD.t + plotH} Z`} fill={`url(#${id}a${i})`} stroke="none" pointerEvents="none" />
        ))}
        {periods.map((p, i) => (
          <g key={p}>
            {bars.map((f, j) => {
              const v = num(f.series[p]);
              if (v === null || v === 0) return null;
              const x = cx(i) - (bw * k) / 2 + bw * j;
              return <rect key={f.code} x={x + 1} y={Math.min(y(v), y(0))} width={Math.max(2, bw - 2)} height={Math.max(1, Math.abs(y(v) - y(0)))} rx={3} fill={`url(#${id}b${j})`} />;
            })}
            {i % step === 0 && <text x={cx(i)} y={H - PAD.b + 17} textAnchor="middle" className="gb-label">{periodLabel(p)}</text>}
            <rect x={PAD.l + slot * i} y={PAD.t} width={slot} height={plotH} fill="transparent" tabIndex={0} aria-label={`${periodLabel(p)}: ${data.fields.map((f) => `${f.name} ${formatCell(f.series[p], { ...f, negative_style: "plain" }).text}`).join(", ")}`}
              onMouseEnter={(e) => show(e, i)} onMouseMove={(e) => show(e, i)} onFocus={(e) => { const r = (e.target as SVGRectElement).getBoundingClientRect(); show({ clientX: r.left + r.width / 2, clientY: r.top + 20 }, i); }} onBlur={() => setTip(null)} />
          </g>
        ))}
        {lines.map((l, i) => (
          <g key={l.f.code} pointerEvents="none">
            <path d={path(l.pts)} fill="none" stroke={lineColor(l.f, i)} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
            {l.pts.map((p, n) => <circle key={n} cx={p.x} cy={p.y} r="4" fill="#fff" stroke={lineColor(l.f, i)} strokeWidth="2" />)}
          </g>
        ))}
      </svg>
      <ZoomBar n={filled.length} zoom={zoom} onChange={setZoom} label={`Масштаб и прокрутка: ${label}`} />
      {tip && (
        <div className="chart-tip" role="tooltip" style={{ left: Math.min(tip.x + 14, (box.current?.clientWidth ?? 600) - 240), top: Math.max(0, tip.y - 12) }}>
          <b>{periodLabel(periods[tip.i])}</b>
          <ul>{data.fields.filter((f) => !hidden.has(f.code) && f.series[periods[tip.i]] != null).map((f) => {
            const cur = periods[tip.i], pi = data.periods.indexOf(cur) - 1, prev = pi >= 0 ? data.periods[pi] : null;
            const d = prev ? delta(num(f.series[cur]), num(f.series[prev]), f.output_type === "percent") : null;
            return <li key={f.code}><i className="sw" style={{ background: gradientCss(color(f)) }} />{f.name}: <b>{formatCell(f.series[cur], { ...f, negative_style: "plain" }).text}</b>{d && <span className={`delta ${d.dir}`} title={`К периоду ${periodLabel(prev as string)}`}>{d.text}</span>}</li>;
          })}</ul>
        </div>
      )}
    </div>
  );
}
