import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { Marketplace, MarketplaceOverview, Metric, MetricKey, Metrics, Overview } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import GroupedBars, { BarGroup, BarSeries } from "../../components/GroupedBars";
import { Badge, Card, EmptyState, ErrorState, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { diff, isNegative, pctChange } from "../../utils/decimal";
import { addDays, formatMoney, formatPercent, isoDate, periodLabel } from "../../utils/format";
import { presets } from "../pnl/PnlPage";
import CalcValuesCard from "../../components/CalcValues";
import SetupChecklist from "./SetupChecklist";

export const MP_COLORS: Record<string, string> = { wildberries: "#a23ee6", ozon: "#1d6bff" };
const MAIN: { key: "revenue" | "logistics" | "profit"; title: string; costLike?: boolean }[] = [
  { key: "revenue", title: "Выручка" },
  { key: "logistics", title: "Логистика", costLike: true },
  { key: "profit", title: "Прибыль" },
];
const EXTRA: { key: MetricKey; title: string; kind: "money" | "pct" | "int"; costLike?: boolean }[] = [
  { key: "sales_gross", title: "Продажи до возвратов", kind: "money" },
  { key: "returns", title: "Возвраты", kind: "money", costLike: true },
  { key: "units_sold", title: "Продано, шт.", kind: "int" },
  { key: "units_returned", title: "Возвращено, шт.", kind: "int", costLike: true },
  { key: "return_rate_pct", title: "Доля возвратов", kind: "pct", costLike: true },
  { key: "avg_price", title: "Средняя цена продажи", kind: "money" },
  { key: "commission", title: "Комиссия маркетплейса", kind: "money", costLike: true },
  { key: "commission_pct", title: "Комиссия, % от продаж", kind: "pct", costLike: true },
  { key: "marketplace_costs", title: "Затраты маркетплейса", kind: "money", costLike: true },
  { key: "cogs", title: "Себестоимость", kind: "money", costLike: true },
  { key: "profit_margin_pct", title: "Маржа прибыли", kind: "pct" },
  { key: "payout", title: "Начислено к выплате*", kind: "money" },
];

const fmt = (m: Metric, kind: "money" | "pct" | "int", decimals = 0) =>
  m.value === null ? "—" : kind === "pct" ? formatPercent(m.value) : kind === "int" ? formatMoney(m.value, { decimals: 0 }) : formatMoney(m.value, { decimals });

function reason(m: Metric): string {
  if (m.status === "missing") return m.notes[0] ?? "Нет данных за период";
  return m.notes[0] ?? "Недостаточно данных для расчёта";
}

export function Kpi({ title, now, before, costLike, testId }: { title: string; now: Metric; before?: Metric; costLike?: boolean; testId?: string }) {
  const ok = now.value !== null;
  const d = ok && before?.value != null ? diff(now.value, before.value) : null;
  const pc = ok && before?.value != null ? pctChange(now.value, before.value) : null;
  const good = d !== null && (costLike ? isNegative(d) : !isNegative(d));
  return (
    <div className="kpi" data-testid={testId ?? `kpi-${title}`}>
      <div className="kpi-title">{title}</div>
      {ok ? (
        <>
          <div className={`kpi-value ${isNegative(now.value) ? "neg" : ""}`}>{formatMoney(now.value, { decimals: 0 })}<small> ₽</small></div>
          {now.status === "incomplete" && <div className="kpi-note warn-text" title={now.notes.join("\n")}>Данные неполные{now.notes[0] ? `: ${now.notes[0]}` : ""}</div>}
          {pc !== null && d !== null && !/^-?0\.0+$/.test(d) && <div className={`kpi-delta ${good ? "good" : "bad"}`}>{isNegative(pc) ? "" : "+"}{formatPercent(pc)} к предыдущему периоду</div>}
        </>
      ) : (
        <>
          <div className="kpi-value muted">—</div>
          <div className="kpi-note">{reason(now)}</div>
          {now.status === "blocked" && now.preliminary !== null && <div className="kpi-note muted">Предварительно: {formatMoney(now.preliminary, { decimals: 0 })} ₽</div>}
        </>
      )}
    </div>
  );
}

function MarketplaceCard({ m, totalRevenue }: { m: MarketplaceOverview; totalRevenue: string | null }) {
  const rev = m.metrics.revenue.value, tot = totalRevenue;
  const sharePct = rev !== null && tot && Number(tot) > 0 ? ((Number(rev) / Number(tot)) * 100).toFixed(1).replace(".", ",") : null;
  return (
    <Card className="mp-card" title={<span className="mp-title"><i className="sw" style={{ background: MP_COLORS[m.marketplace] }} />{m.title}<small className="muted"> · магазинов: {m.accounts}</small></span>}
      actions={<>{m.calculated && m.calculated.length > 0 && <Badge tone="accent" title={`По формулам администратора: ${m.calculated.join(", ")}`}>по формулам</Badge>}{sharePct && <Badge tone="neutral">{sharePct}% выручки</Badge>}</>}>
      {!m.has_data && <Notice kind="warn">За период нет загруженных данных. <Link to="/connections">Проверить загрузку</Link></Notice>}
      <div className="kpis kpis-3" data-testid={`mp-${m.marketplace}`}>
        {MAIN.map((k) => <Kpi key={k.key} title={k.title} now={m.metrics[k.key]} before={m.previous[k.key]} costLike={k.costLike} testId={`kpi-${m.marketplace}-${k.key}`} />)}
      </div>
      {m.needs_attention > 0 && <p className="warn-text small">{m.needs_attention} строк отчёта требуют внимания — итоги могут быть неполными.</p>}
    </Card>
  );
}

export function ComparisonChart({ ov }: { ov: Overview }) {
  const series: BarSeries[] = ov.marketplaces.map((m) => ({ id: m.marketplace, title: m.title, color: MP_COLORS[m.marketplace] ?? "#888" }));
  const groups: BarGroup[] = MAIN.map((k) => ({
    label: k.title,
    values: ov.marketplaces.map((m) => ({ series: m.marketplace, value: m.metrics[k.key].value, note: reason(m.metrics[k.key]) })),
  }));
  return (
    <>
      <GroupedBars groups={groups} series={series} label="Сравнение маркетплейсов: выручка, логистика и прибыль" />
      <ul className="legend-list">{series.map((s) => <li key={s.id}><i className="sw" style={{ background: s.color }} /> {s.title}</li>)}<li className="muted small">н/д — нет данных</li></ul>
    </>
  );
}

export function Dynamics({ ov }: { ov: Overview }) {
  const series: BarSeries[] = ov.marketplaces.map((m) => ({ id: m.marketplace, title: m.title, color: MP_COLORS[m.marketplace] ?? "#888" }));
  const periods = ov.periods.slice(-8);
  const groups: BarGroup[] = periods.map((p) => ({
    label: periodLabel(p),
    values: ov.marketplaces.map((m) => ({ series: m.marketplace, value: m.series[p]?.revenue.value ?? null, note: m.series[p]?.revenue.notes[0] })),
  }));
  return <GroupedBars groups={groups} series={series} label="Динамика выручки по маркетплейсам" />;
}

function ExtraTable({ ov }: { ov: Overview }) {
  const cols: { id: string; title: string; metrics: Metrics }[] = [
    ...ov.marketplaces.map((m) => ({ id: m.marketplace, title: m.title, metrics: m.metrics })),
    { id: "total", title: "Всего", metrics: ov.total.metrics },
  ];
  return (
    <div className="table-wrap">
      <table className="plain extra" aria-label="Дополнительные показатели">
        <thead><tr><th>Показатель</th>{cols.map((c) => <th key={c.id} className="num">{c.title}</th>)}</tr></thead>
        <tbody>
          {EXTRA.map((e) => (
            <tr key={e.key}>
              <th scope="row">{e.title}</th>
              {cols.map((c) => {
                const m = c.metrics[e.key];
                return <td key={c.id} className={`num ${isNegative(m.value) ? "neg" : ""}`} title={m.notes.join("\n") || undefined}>
                  {m.value === null ? <span className="cell-missing">нет данных</span> : fmt(m, e.kind, e.kind === "money" ? 0 : 2)}
                  {m.value !== null && m.status === "incomplete" && <Badge tone="warn" title={m.notes.join("\n")}>неполно</Badge>}
                </td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function Dashboard() {
  const { orgId } = useAuth();
  const org = orgId!;
  const ps = presets();
  const last30 = { id: "30", label: "Последние 30 дней", from: addDays(isoDate(new Date()), -29), to: isoDate(new Date()) };
  const options = [last30, ...ps];
  const [sel, setSel] = useState(last30.id);
  const cur = options.find((o) => o.id === sel)!;
  const q = useAsync(() => api.get<Overview>(`/orgs/${org}/reports/overview`, { date_from: cur.from, date_to: cur.to, granularity: "month" }), [org, sel]);
  const [mpFilter, setMpFilter] = useState<"all" | Marketplace>("all");
  const full = q.data;
  const one = full && mpFilter !== "all" ? full.marketplaces.find((m) => m.marketplace === mpFilter) : undefined;
  // фильтр по маркетплейсу: «итого» становится показателями выбранного маркетплейса
  const ov: Overview | null | undefined = full && one
    ? { ...full, marketplaces: [one], total: { metrics: one.metrics, previous: one.previous, series: one.series } }
    : full;
  const noSettings = q.errorStatus === 409 && /учётная политика/i.test(q.error ?? "");
  const noAccounts = q.errorStatus === 409 && !noSettings;
  const blocked = ov && ov.marketplaces.some((m) => MAIN.some((k) => m.metrics[k.key].value === null));
  const multi = (ov?.marketplaces.length ?? 0) > 1;

  return (
    <>
      <PageHeader title="Дашборд" subtitle="Все ваши магазины в одном окне: выручка, логистика и прибыль по маркетплейсам и в целом"
        actions={<>
          {full && full.marketplaces.length > 1 && (
            <select aria-label="Маркетплейс" value={mpFilter} onChange={(e) => setMpFilter(e.target.value as "all" | Marketplace)}>
              <option value="all">Все маркетплейсы</option>
              {full.marketplaces.map((m) => <option key={m.marketplace} value={m.marketplace}>{m.title}</option>)}
            </select>
          )}
          <select aria-label="Период" value={sel} onChange={(e) => setSel(e.target.value)}>{options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}</select>
        </>} />
      <SetupChecklist org={org} />
      {q.loading && <Spinner />}
      {q.error && !noSettings && !noAccounts && <ErrorState message={q.error} onRetry={q.reload} />}
      {noAccounts && <EmptyState title="Магазины ещё не подключены" hint="Подключите Wildberries или Ozon, чтобы увидеть сводку."><Link className="btn btn-primary" to="/connections">Подключить магазин</Link></EmptyState>}
      {ov && !ov.has_any_data && (
        <EmptyState title="За выбранный период нет данных" hint="Выберите другой период или дождитесь загрузки отчётов."><Link className="btn btn-secondary" to="/connections">Перейти к подключениям</Link></EmptyState>
      )}
      {ov && ov.has_any_data && (
        <>
          {blocked && <Notice kind="warn">Часть показателей не рассчитана: не хватает данных (себестоимость, логистика Ozon). Они показаны как «—» с причиной — нули мы не подставляем. <Link to="/expenses?tab=costs">Заполнить себестоимость</Link></Notice>}
          <section aria-label="Итого по всем магазинам">
            <h2 className="section-title">{one ? one.title : "Итого по всем магазинам"}</h2>
            <div className="kpis kpis-3" data-testid="total-kpis">
              {MAIN.map((k) => <Kpi key={k.key} title={k.title} now={ov.total.metrics[k.key]} before={ov.total.previous[k.key]} costLike={k.costLike} testId={`kpi-total-${k.key}`} />)}
            </div>
          </section>
          {!one && <section aria-label="По маркетплейсам">
            <h2 className="section-title">По маркетплейсам</h2>
            <div className={multi ? "mp-grid" : ""}>{ov.marketplaces.map((m) => <MarketplaceCard key={m.marketplace} m={m} totalRevenue={ov.total.metrics.revenue.value} />)}</div>
          </section>}
          {!one && <Card title="Сравнение маркетплейсов" className="chart-card"><ComparisonChart ov={ov} /></Card>}
          {ov.periods.length > 1 && <Card title="Динамика выручки"><Dynamics ov={ov} /></Card>}
          <Card title="Дополнительные показатели"><ExtraTable ov={ov} />
            <p className="muted small">* Начислено к выплате — справочная сумма по данным маркетплейса (WB: forPay, Ozon: total); это не выручка и не прибыль. Прибыль = выручка − затраты маркетплейса − себестоимость (валовая); налоги и операционные расходы — в P&L отчёте.</p>
          </Card>
          {ov.marketplaces.map((m) => <CalcValuesCard key={m.marketplace} orgId={org} marketplace={m.marketplace} from={cur.from} to={cur.to} granularity="total" quiet title={`Расчётные показатели — ${m.title}`} />)}
          <p className="muted small">Период: {ov.date_from} — {ov.date_to}, сравнение с {ov.previous_from} — {ov.previous_to}. Подробности — в <Link to="/pnl">P&L отчёте</Link>.</p>
        </>
      )}
    </>
  );
}
