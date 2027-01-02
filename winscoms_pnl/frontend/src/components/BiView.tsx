import { useMemo } from "react";
import type { BiData, DashCombo, DashPie } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { periodLabel } from "../utils/format";
import ComboChart from "./ComboChart";
import PieChart from "./PieChart";
import XyzView from "./XyzView";
import Waterfall, { buildSteps } from "./Waterfall";
import StackedBars, { BarItem, PALETTE } from "./StackedBars";
import { EmptyState } from "./ui";

const num = (v: string | null | undefined) => (v === null || v === undefined || v === "" ? null : Number(v));
const colLabel = (k: string, label: string) => (k === "total" ? label : periodLabel(k));

/** Единый просмотр отчёта конструктора: вид выбирает суперадмин, оформление (палитра, кегли, форматы) — общее. Данные — как есть из /bi/…/data. */
export default function BiView({ d, title }: { d: BiData; title: string }) {
  const cfg = d.config;
  const cols = d.columns;
  const byPeriod = cfg.columns === "period";
  const m0 = d.measures[0];
  const bars: BarItem[] = useMemo(() => d.kind !== "bar" ? [] : d.table.map((r) => ({
    id: r.key, label: r.label, segs: byPeriod
      ? cols.filter((c) => c.key !== "total").map((c, i) => ({ key: c.key, label: colLabel(c.key, c.label), color: PALETTE[i % PALETTE.length], value: num(r.cells[c.key]?.[m0.code]), text: formatCell(r.cells[c.key]?.[m0.code], { ...m0, negative_style: "plain" }).text }))
      : d.measures.map((m, i) => ({ key: m.code, label: m.name, color: m.color ?? PALETTE[i % PALETTE.length], value: num(r.cells.total?.[m.code]), text: formatCell(r.cells.total?.[m.code], { ...m, negative_style: "plain" }).text })),
  })), [d, byPeriod, cols, m0]);
  const line: DashCombo | null = useMemo(() => {
    if (d.kind !== "line" && d.kind !== "columns") return null;
    const asLine = (m: typeof m0) => d.kind === "line" || m.output_type === "percent";      // «рядом»: суммы — столбцы, проценты — линия
    if (byPeriod) {                                                    // ряд — строка отчёта (артикул, магазин…), ось — периоды
      const periods = cols.filter((c) => c.key !== "total").map((c) => c.key);
      return { periods, fields: d.table.map((r, i) => ({ ...m0, code: r.key, name: r.label, color: PALETTE[i % PALETTE.length], line: asLine(m0), series: Object.fromEntries(periods.map((p) => [p, r.cells[p]?.[m0.code] ?? null])) })) };
    }
    return { periods: d.table.map((r) => r.key), fields: d.measures.map((m) => ({ ...m, line: asLine(m), series: Object.fromEntries(d.table.map((r) => [r.key, r.cells.total?.[m.code] ?? null])) })) };
  }, [d, byPeriod, cols, m0]);
  const pie: DashPie | null = useMemo(() => d.kind !== "pie" ? null : { slices: d.table.map((r, i) => ({ ...m0, code: r.key, name: r.label, color: PALETTE[i % PALETTE.length], value: r.cells.total?.[m0.code] ?? "0" })).filter((s) => Number(s.value) > 0) }, [d, m0]);

  if ((d.kind === "xyz" || d.kind === "abcxyz") && d.xyz) return <XyzView d={d} title={title} dimTitle={dimTitle(d.rows)} />;
  if (d.kind === "waterfall") return <Waterfall steps={buildSteps(d.measures, d.totals, d.config.negate ?? [])} label={title} />;
  if (d.kind === "abc" && d.abc) {
    const rows = d.table.filter((r) => d.abc!.rows[r.key]);
    const pareto: DashCombo = { periods: rows.map((r) => r.label), fields: [
      { ...m0, series: Object.fromEntries(rows.map((r) => [r.label, r.cells.total?.[m0.code] ?? null])) },
      { code: "cum", name: "Накопленная доля", color: "#f26a1b", unit: "%", output_type: "percent", decimals: 1, line: true, series: Object.fromEntries(rows.map((r) => [r.label, d.abc!.rows[r.key].cum])) }] };
    const n = d.abc.counts;
    return (
      <>
        <p className="muted small bi-note">Класс A — строки, дающие первые 80 % показателя «{m0.name}» ({n.A}); B — до 95 % ({n.B}); C — остальные ({n.C}).</p>
        {rows.length > 0 && rows.length <= 60 && <ComboChart data={pareto} label={`${title}: Парето`} />}
        <div className="table-wrap"><table className="plain bi-table" aria-label={title}>
          <thead><tr><th>№</th><th>{dimTitle(d.rows)}</th><th className="num">{m0.name}</th><th className="num">Доля</th><th className="num">Накопленная</th><th>Класс</th></tr></thead>
          <tbody>{rows.map((r, i) => { const a = d.abc!.rows[r.key]; return (
            <tr key={r.key}><td>{i + 1}</td><td>{r.label}</td><td className="num">{formatCell(r.cells.total?.[m0.code], { ...m0, negative_style: "plain" }).text}</td>
              <td className="num">{a.share.replace(".", ",")} %</td><td className="num">{a.cum.replace(".", ",")} %</td>
              <td><span className={`badge ${a.cls === "A" ? "badge-ok" : a.cls === "B" ? "badge-warn" : ""}`}>{a.cls}</span></td></tr>); })}</tbody>
        </table></div>
      </>
    );
  }
  if (d.kind === "kpi") {
    return (
      <div className="kpis" aria-label={title}>{d.measures.map((m) => { const s = formatCell(d.totals[m.code], { ...m, negative_style: "plain" }); return (
        <div key={m.code} className="kpi"><div className="kpi-title">{m.name}</div><div className={`kpi-value ${s.negative ? "neg" : ""}`}>{s.text}</div></div>); })}</div>
    );
  }
  if (d.table.length === 0) return <EmptyState title="Нет данных за период" hint="Измените период или выбранные магазины." />;
  if (d.kind === "bar") return <StackedBars bars={bars} label={title} />;
  if ((d.kind === "line" || d.kind === "columns") && line) return <ComboChart data={line} label={title} />;
  if (d.kind === "pie" && pie) return <PieChart data={pie} label={title} nameHeader="Строка" valueHeader={m0.name} />;

  // сводная таблица / таблица: строки × (показатели | периоды); «Итого» — отдельная строка и столбец; тепловая заливка — по столбцу
  const heat = d.kind === "pivot" && cfg.heat;
  const heads = byPeriod ? cols.map((c) => ({ key: c.key, label: colLabel(c.key, c.label), m: m0 })) : d.measures.map((m) => ({ key: m.code, label: m.name, m }));
  const cell = (r: BiData["table"][number], h: { key: string; m: typeof m0 }) => byPeriod ? r.cells[h.key]?.[m0.code] : r.cells.total?.[h.key];
  const maxOf = (h: { key: string; m: typeof m0 }) => Math.max(0, ...d.table.filter((r) => r.key !== "__other__").map((r) => Math.abs(num(cell(r, h)) ?? 0)));
  return (
    <div className="table-wrap"><table className="plain bi-table" aria-label={title}>
      <thead><tr><th>{dimTitle(d.rows)}</th>{heads.map((h) => <th key={h.key} className="num">{h.label}</th>)}</tr></thead>
      <tbody>
        {d.table.map((r) => (
          <tr key={r.key}><td>{r.label}</td>{heads.map((h) => {
            const v = cell(r, h); const mx = heat && h.m.output_type !== "percent" ? maxOf(h) : 0; const n = Math.abs(num(v) ?? 0);
            return <td key={h.key} className={`num ${heat && mx > 0 && r.key !== "__other__" ? "heat" : ""}`} style={heat && mx > 0 ? ({ "--heat": (n / mx).toFixed(2) } as React.CSSProperties) : undefined}>{formatCell(v, { ...h.m, negative_style: "plain" }).text}</td>;
          })}</tr>))}
        {cfg.totals && !byPeriod && <tr className="bi-total"><td>Итого</td>{heads.map((h) => <td key={h.key} className="num">{formatCell(d.totals[h.key], { ...h.m, negative_style: "plain" }).text}</td>)}</tr>}
        {cfg.totals && byPeriod && <tr className="bi-total"><td>Итого</td>{heads.map((h) => <td key={h.key} className="num">{h.key === "total" ? formatCell(d.totals[m0.code], { ...m0, negative_style: "plain" }).text : ""}</td>)}</tr>}
      </tbody>
    </table>{d.hidden_rows > 0 && <p className="muted small bi-note">Показаны крупнейшие строки; ещё {d.hidden_rows} свёрнуты в «Прочее».</p>}</div>
  );
}

export const DIM_TITLES: Record<string, string> = { period: "Период", store: "Магазин", vendor_code: "Артикул", brand: "Бренд", operation: "Вид операции", doc_type: "Тип документа", category: "Категория", accrual_class: "Класс начисления" };
const dimTitle = (k: string) => DIM_TITLES[k] ?? k;
