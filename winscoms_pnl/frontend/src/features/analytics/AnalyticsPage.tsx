import { useMemo, useState } from "react";
import ComboChart from "../../components/ComboChart";
import PieChart from "../../components/PieChart";
import StackedBars, { BarItem, PALETTE } from "../../components/StackedBars";
import { MP_COLORS } from "../dashboard/breakdown";
import { Link } from "react-router-dom";
import { api, download } from "../../api/client";
import BiView from "../../components/BiView";
import type { BiData, BiReportDef, DashCombo, DashKpi, DashPie, DashWidget, Dashboard as Dash } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { Card, EmptyState, ErrorState, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { usePeriod } from "../../period/PeriodContext";
import { formatCell } from "../../utils/calcFormat";
import { isNegative, pctChange } from "../../utils/decimal";
import { formatPercent } from "../../utils/format";

const num = (v: string | null | undefined) => (v === null || v === undefined || v === "" ? null : Number(v));

/** Изменение показателя к прошлому периоду: абсолют и процент. Для процентных показателей — разница в п.п. */
function change(k: DashKpi): { abs: number; pct: string | null } | null {
  const a = num(k.total), b = num(k.previous);
  if (a === null || b === null) return null;
  return { abs: a - b, pct: k.output_type === "percent" ? null : pctChange(k.total, k.previous) };
}

function Delta({ pct }: { pct: string | null }) {
  if (pct === null) return <span className="muted">—</span>;
  const neg = isNegative(pct);
  return <span className={`kpi-delta ${neg ? "down" : "up"}`}>{neg ? "−" : "+"}{formatPercent(pct.replace("-", ""))}</span>;
}

/** Один блок, собранный суперадмином: вид диаграммы и поля заданы в «Администрирование → Аналитика». */
function Widget({ w, d }: { w: DashWidget; d: Dash }) {
  const bars: BarItem[] = useMemo(() => w.kind !== "stores" ? [] : d.stores.map((s) => ({
    id: s.id, label: s.name, sublabel: s.title, subColor: MP_COLORS[s.marketplace],
    segs: w.fields.map((f, i) => ({ key: f.code, label: f.name, color: f.color ?? PALETTE[i % PALETTE.length], value: num(s.values[f.code]), text: formatCell(s.values[f.code], { ...f, negative_style: "plain" }).text })),
  })), [w, d.stores]);
  return (
    <Card title={w.title} className={`chart-card ${w.wide ? "span-2" : ""}`}>
      {w.kind === "combo" && <ComboChart data={w.data as DashCombo} label={w.title} />}
      {w.kind === "pie" && <PieChart data={w.data as DashPie} label={w.title} />}
      {w.kind === "stores" && <StackedBars bars={bars} label={w.title} />}
    </Card>
  );
}

/** Отчёт конструктора: настройки задаёт суперадмин, клиент меняет только период и магазины (общая панель фильтров). */
function BiBlock({ r, org }: { r: BiReportDef; org: string }) {
  const { period, valid, stores, dashMp, filtersJson } = usePeriod();
  const [busyX, setBusyX] = useState(false);
  const q = useAsync(() => api.get<BiData>(`/orgs/${org}/bi/reports/${r.id}/data`, { date_from: period.from, date_to: period.to, account_ids: stores.length ? stores.join(",") : undefined, marketplace: dashMp || undefined, filters: filtersJson || undefined }),
    [org, r.id, period.from, period.to, stores, dashMp, filtersJson], valid);
  return (
    <Card title={r.title} className={`chart-card ${r.wide ? "span-2" : ""}`} actions={q.data && r.kind !== "kpi" && r.kind !== "pie" && r.kind !== "waterfall" ? (
      <button type="button" className="btn sm" disabled={busyX} onClick={async () => { setBusyX(true); try { await download(`/orgs/${org}/bi/reports/${r.id}/export`, `report_${period.from}_${period.to}.xlsx`, { date_from: period.from, date_to: period.to, ...(stores.length ? { account_ids: stores.join(",") } : {}), ...(dashMp ? { marketplace: dashMp } : {}), ...(filtersJson ? { filters: filtersJson } : {}) }); } finally { setBusyX(false); } }}>Excel</button>) : undefined}>
      {q.loading && !q.data && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      {q.data && <BiView d={q.data} title={r.title} />}
    </Card>
  );
}

/** Аналитика: всё считается по тем же формулам, что и дашборд (ни одной «зашитой» метрики). */
export default function AnalyticsPage() {
  const { orgId, me } = useAuth();
  const org = orgId!;
  const { period, valid, stores, dashMp, filtersJson } = usePeriod();
  const q = useAsync(() => api.get<Dash>(`/orgs/${org}/reports/dashboard`, { date_from: period.from, date_to: period.to, granularity: "total", account_ids: stores.length ? stores.join(",") : undefined, marketplace: dashMp || undefined, filters: filtersJson }),
    [org, period.from, period.to, stores, dashMp, filtersJson], valid);
  const d = valid ? q.data : null;
  const bi = useAsync(() => api.get<BiReportDef[]>(`/orgs/${org}/bi/reports`), [org]);
  const [sortBy, setSortBy] = useState("");
  const noAccounts = q.errorStatus === 409;

  const moves = useMemo(() => (d?.kpis ?? []).map((k) => ({ k, c: change(k) })).filter((x) => x.c && x.c.abs !== 0).sort((a, b) => Math.abs(b.c!.abs) - Math.abs(a.c!.abs)), [d]);
  const mps = useMemo(() => {
    const m = new Map<string, string>();
    d?.kpis.forEach((k) => k.by_marketplace.forEach((x) => m.set(x.marketplace, x.title)));
    return [...m.entries()];
  }, [d]);
  const fields = d?.chart_fields ?? [];
  const sortCode = sortBy || fields[0]?.code || "";
  const ranking = useMemo(() => [...(d?.stores ?? [])].sort((a, b) => (num(b.values[sortCode]) ?? -Infinity) - (num(a.values[sortCode]) ?? -Infinity)), [d, sortCode]);
  const sortField = fields.find((f) => f.code === sortCode);
  const maxAbs = Math.max(0, ...ranking.map((s) => Math.abs(num(s.values[sortCode]) ?? 0)));

  return (
    <>
      {valid && q.loading && !d && <Spinner />}
      {q.error && !noAccounts && <ErrorState message={q.error} onRetry={q.reload} />}
      {noAccounts && <EmptyState title="Магазины ещё не подключены" hint="Подключите Wildberries или Ozon, чтобы увидеть аналитику."><Link className="btn btn-primary" to="/connections">Подключить</Link></EmptyState>}
      {d && !d.has_formulas && <EmptyState title="Показатели не настроены" hint="Аналитика строится по формулам дашборда.">{me?.user.is_platform_admin && <Link className="btn btn-primary" to="/admin">Настроить расчёты</Link>}</EmptyState>}
      {d && d.has_formulas && !d.has_data && <Notice kind="warn">За выбранный период нет данных. <Link to="/connections">Проверить загрузку</Link></Notice>}
      {d && d.has_formulas && d.has_data && (
        <div className="dash-charts">
          {(d.structure?.length ?? 0) > 0 && (
            <Card title="Структура" className="chart-card span-2">
              <div className="table-wrap"><table className="plain" aria-label="Структура показателей">
                <thead><tr><th>Показатель</th><th className="num">Сумма</th><th aria-hidden="true" /><th className="num">К прошлому периоду</th></tr></thead>
                <tbody>{d.structure!.map((f) => {
                  const v = num(f.total);
                  const max = Math.max(...d.structure!.filter((x) => x.output_type !== "percent").map((x) => Math.abs(num(x.total) ?? 0)), 0);
                  return (
                    <tr key={f.code}><td>{f.name}</td><td className="num">{formatCell(f.total, { ...f, negative_style: "plain" }).text}</td>
                      <td style={{ width: 160 }}>{f.output_type !== "percent" && v !== null && max > 0 && <div className="rank-bar" style={{ width: `${Math.round((Math.abs(v) / max) * 100)}%`, background: f.color ?? undefined }} />}</td>
                      <td className="num"><Delta pct={f.output_type === "percent" ? null : pctChange(f.total, f.previous)} /></td></tr>);
                })}</tbody>
              </table></div>
            </Card>
          )}
          {(d.widgets ?? []).map((w) => <Widget key={w.id} w={w} d={d} />)}
          {(bi.data ?? []).map((r) => <BiBlock key={r.id} r={r} org={org} />)}
          <Card title="Что изменилось" className="chart-card span-2">
            {moves.length === 0 ? <p className="muted">Нет данных за прошлый период для сравнения.</p> : (
              <div className="table-wrap"><table className="plain" aria-label="Что изменилось к прошлому периоду">
                <thead><tr><th>Показатель</th><th className="num">Сейчас</th><th className="num">Было</th><th className="num">Изменение</th><th className="num">%</th></tr></thead>
                <tbody>{moves.map(({ k, c }) => (
                  <tr key={k.code}><td>{k.name}</td><td className="num">{formatCell(k.total, k).text}</td><td className="num">{formatCell(k.previous, k).text}</td>
                    <td className="num">{formatCell(String(c!.abs), k).text}</td><td className="num"><Delta pct={c!.pct} /></td></tr>))}</tbody>
              </table></div>)}
          </Card>
          {mps.length > 1 && (
            <Card title="Маркетплейсы" className="chart-card span-2">
              <div className="table-wrap"><table className="plain" aria-label="Сравнение маркетплейсов">
                <thead><tr><th>Показатель</th>{mps.map(([id, title]) => <th key={id} className="num">{title}</th>)}</tr></thead>
                <tbody>{d.kpis.map((k) => (
                  <tr key={k.code}><td>{k.name}</td>{mps.map(([id]) => { const v = k.by_marketplace.find((x) => x.marketplace === id)?.value ?? null; return <td key={id} className="num">{formatCell(v, k).text}</td>; })}</tr>))}</tbody>
              </table></div>
            </Card>
          )}
          {d.stores.length > 0 && fields.length > 0 && (
            <Card title="Рейтинг магазинов" className="chart-card span-2" actions={
              <select className="chart-split" aria-label="Сортировать по" value={sortCode} onChange={(e) => setSortBy(e.target.value)}>{fields.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}</select>}>
              <div className="table-wrap"><table className="plain" aria-label="Рейтинг магазинов">
                <thead><tr><th>Магазин</th>{fields.map((f) => <th key={f.code} className="num">{f.name}</th>)}<th aria-hidden="true" /></tr></thead>
                <tbody>{ranking.map((s) => {
                  const v = num(s.values[sortCode]);
                  return (
                    <tr key={s.id}><td>{s.name} <span className="muted small">{s.title}</span></td>
                      {fields.map((f) => <td key={f.code} className="num">{formatCell(s.values[f.code], { ...f, negative_style: "plain" }).text}</td>)}
                      <td style={{ width: 120 }}>{sortField?.output_type !== "percent" && v !== null && maxAbs > 0 && <div className="rank-bar" style={{ width: `${Math.round((Math.abs(v) / maxAbs) * 100)}%` }} />}</td></tr>);
                })}</tbody>
              </table></div>
            </Card>
          )}
        </div>
      )}
    </>
  );
}
