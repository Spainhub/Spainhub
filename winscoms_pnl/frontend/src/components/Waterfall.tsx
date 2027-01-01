import { useId } from "react";
import { compact } from "../utils/format";
import { formatCell } from "../utils/calcFormat";
import type { DashChartField } from "../api/types";

export interface Step { code: string; name: string; value: number; kind: "start" | "up" | "down" | "end"; text: string; from: number; to: number }

/** Шаги водопада: первый показатель — начало, остальные добавляются или (отмеченные negate) вычитаются по модулю, итог — бегущая сумма. */
export function buildSteps(measures: DashChartField[], totals: Record<string, string | null>, negate: string[]): Step[] {
  const out: Step[] = [];
  let run = 0;
  measures.forEach((m, i) => {
    const raw = Number(totals[m.code] ?? 0) || 0;
    const v = i === 0 ? raw : negate.includes(m.code) ? -Math.abs(raw) : raw;
    const from = i === 0 ? 0 : run;
    run = i === 0 ? raw : run + v;
    out.push({ code: m.code, name: m.name, value: v, kind: i === 0 ? "start" : v < 0 ? "down" : "up", text: formatCell(String(v), { ...m, negative_style: "plain" }).text, from, to: run });
  });
  out.push({ code: "__end__", name: "Итог", value: run, kind: "end", text: formatCell(String(run), { ...measures[0], negative_style: "plain" }).text, from: 0, to: run });
  return out;
}

const COLOR = { start: "#4f7cff", end: "#4f7cff", up: "#23a26d", down: "#d6457f" };
const W = 900, H = 300, PAD = { l: 8, r: 8, t: 26, b: 46 };

/** Водопад: столбцы-ступени от начального значения к итогу; зелёный — прибавка, красный — вычет. Под диаграммой — таблица тех же чисел. */
export default function Waterfall({ steps, label }: { steps: Step[]; label: string }) {
  const id = useId().replace(/:/g, "");
  const hi = Math.max(0, ...steps.flatMap((s) => [s.from, s.to])), lo = Math.min(0, ...steps.flatMap((s) => [s.from, s.to]));
  const span = hi - lo || 1;
  const y = (v: number) => PAD.t + ((hi - v) / span) * (H - PAD.t - PAD.b);
  const slot = (W - PAD.l - PAD.r) / steps.length, bw = Math.min(90, slot * 0.6);
  return (
    <>
      <svg viewBox={`0 0 ${W} ${H}`} className="waterfall" role="img" aria-label={label}>
        <line x1={PAD.l} x2={W - PAD.r} y1={y(0)} y2={y(0)} stroke="var(--border)" />
        {steps.map((s, i) => {
          const x = PAD.l + slot * i + (slot - bw) / 2, top = y(Math.max(s.from, s.to)), h = Math.max(2, Math.abs(y(s.from) - y(s.to)));
          const next = steps[i + 1];
          return (
            <g key={s.code}>
              <rect x={x} y={top} width={bw} height={h} rx={3} fill={COLOR[s.kind]} opacity={0.88}><title>{`${s.name}: ${s.text}`}</title></rect>
              {next && <line x1={x + bw} x2={x + slot} y1={y(s.to)} y2={y(s.to)} stroke="var(--muted)" strokeDasharray="3 3" strokeWidth={1} />}
              <text x={x + bw / 2} y={top - 6} textAnchor="middle" fontSize="11" fill="var(--text)">{(s.kind === "up" ? "+" : "") + compact(s.value)}</text>
              <text x={x + bw / 2} y={H - PAD.b + 16} textAnchor="middle" fontSize="11" fill="var(--muted)">{s.name.length > 16 ? s.name.slice(0, 15) + "…" : s.name}</text>
            </g>
          );
        })}
        <desc id={id}>{steps.map((s) => `${s.name}: ${s.text}`).join("; ")}</desc>
      </svg>
      <div className="table-wrap"><table className="plain bi-table" aria-label={`${label}: значения`}>
        <thead><tr><th>Шаг</th><th className="num">Значение</th></tr></thead>
        <tbody>{steps.map((s) => <tr key={s.code} className={s.kind === "end" ? "bi-total" : undefined}><td>{s.name}</td><td className="num">{s.kind === "up" ? "+" : ""}{s.text}</td></tr>)}</tbody>
      </table></div>
    </>
  );
}
