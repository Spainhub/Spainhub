import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { DashKpi, Dashboard as Dash } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import ComboChart from "../../components/ComboChart";
import PieChart from "../../components/PieChart";
import StackedBars, { BarItem, PALETTE } from "../../components/StackedBars";
import { Card, EmptyState, ErrorState, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { usePeriod } from "../../period/PeriodContext";
import { formatCell } from "../../utils/calcFormat";
import { isNegative, pctChange } from "../../utils/decimal";
import { formatDate, formatPercent, periodLabel } from "../../utils/format";
import SetupChecklist from "./SetupChecklist";

export const MP_COLORS: Record<string, string> = { wildberries: "#a23ee6", ozon: "#1d6bff" };
const num = (v: string | null | undefined) => (v === null || v === undefined ? null : Number(v));

/** Ключевой показатель: итог по всем магазинам; подробности (по маркетплейсам, прошлый период) — во всплывающей подсказке. */
export function Kpi({ k, prevLabel }: { k: DashKpi; prevLabel: string }) {
  const shown = formatCell(k.total, k);
  const pc = k.total !== null && k.previous !== null ? pctChange(k.total, k.previous) : null;
  return (
    <div className="kpi has-tip" tabIndex={0} data-testid={`kpi-${k.code}`}>
      <div className="kpi-title">{k.name}</div>
      <div className={`kpi-value ${shown.negative ? "neg" : ""} ${k.total === null ? "muted" : ""}`}>{shown.text}</div>
      {k.total === null && k.by_marketplace.some((m) => m.value !== null) && <div className="kpi-note">{k.by_marketplace.filter((m) => m.value !== null).map((m) => `${m.title}: ${formatCell(m.value, k).text}`).join(" · ")}</div>}
      {pc !== null && !/^-?0\.0+$/.test(pc) && <div className="kpi-delta">{isNegative(pc) ? "▼" : "▲"} {formatPercent(pc.replace("-", ""))}</div>}
      <div className="tip" role="tooltip">
        {k.description && <p>{k.description}</p>}
        <table><tbody>
          {k.by_marketplace.map((m) => <tr key={m.marketplace}><th><i className="sw" style={{ background: MP_COLORS[m.marketplace] }} />{m.title}</th><td>{formatCell(m.value, k).text}</td></tr>)}
          <tr><th>{prevLabel}</th><td>{formatCell(k.previous, k).text}</td></tr>
        </tbody></table>
        {k.errors.map((e) => <p key={e} className="warn-text small">{e}</p>)}
      </div>
    </div>
  );
}

export default function Dashboard() {
  const { orgId, me } = useAuth();
  const org = orgId!;
  const { period, valid, store, filtersJson } = usePeriod();
  const q = useAsync(() => api.get<Dash>(`/orgs/${org}/reports/dashboard`, { date_from: period.from, date_to: period.to, granularity: period.gran, account_id: store || undefined, filters: filtersJson }),
    [org, period.from, period.to, period.gran, store, filtersJson], valid);
  const d = valid ? q.data : null;
  const noAccounts = q.errorStatus === 409;
  const dynKpis = useMemo(() => (d?.kpis ?? []).filter((k) => k.output_type !== "percent"), [d]);

  const storeBars: BarItem[] = useMemo(() => {
    if (!d) return [];
    return d.stores.map((s) => ({
      id: s.id, label: s.name, sublabel: s.title,
      segs: d.chart_fields.map((f, i) => ({ key: f.code, label: f.name, color: f.color ?? PALETTE[i % PALETTE.length], value: num(s.values[f.code]), text: formatCell(s.values[f.code], { ...f, negative_style: "plain" }).text })),
    }));
  }, [d]);

  const pieFields = useMemo(() => d?.pie?.fields ?? [], [d]);
  const [pieCode, setPieCode] = useState("");
  const pieField = pieFields.find((f) => f.code === pieCode) ?? pieFields[0];
  const storePie: Dash["pie"] = useMemo(() => {                    // круговая: доля каждого магазина в итоге выбранного показателя
    if (!d || !pieField) return null;
    const slices = d.stores.map((s, i) => ({ code: s.id, name: s.name, color: PALETTE[i % PALETTE.length], unit: pieField.unit, output_type: pieField.output_type, decimals: pieField.decimals, value: s.values[pieField.code] ?? "0" }));
    return { slices };
  }, [d, pieField]);

  const kpi = dynKpis[0];                                         // динамика — по первому виджету (без переключателей)
  const dynBars: BarItem[] = useMemo(() => {
    if (!d || !kpi) return [];
    return d.periods.map((p) => ({
      id: p, label: periodLabel(p),
      segs: kpi.by_marketplace.map((m) => ({ key: m.marketplace, label: m.title, color: MP_COLORS[m.marketplace] ?? "#888", value: num(kpi.series_by_marketplace[m.marketplace]?.[p]), text: formatCell(kpi.series_by_marketplace[m.marketplace]?.[p], { ...kpi, negative_style: "plain" }).text })),
    }));
  }, [d, kpi]);

  return (
    <>
      {valid && q.loading && !d && <Spinner />}
      {q.error && !noAccounts && <ErrorState message={q.error} onRetry={q.reload} />}
      {noAccounts && <EmptyState title="Магазины ещё не подключены" hint="Подключите Wildberries или Ozon, чтобы увидеть сводку."><Link className="btn btn-primary" to="/connections">+ Добавить магазин</Link></EmptyState>}
      {d && !d.has_formulas && (
        <EmptyState title="Показатели дашборда не настроены" hint="Ключевые показатели и диаграммы строятся по формулам, которые задаёт администратор: Администрирование → Расчёты (отметьте «Показывать на дашборде»).">
          {me?.user.is_platform_admin && <Link className="btn btn-primary" to="/admin">Настроить расчёты</Link>}
        </EmptyState>
      )}
      {d && d.has_formulas && !d.has_data && <Notice kind="warn">За выбранный период нет данных. <Link to="/connections">Проверить загрузку</Link></Notice>}
      {d && d.has_formulas && (
        <>
          <section className="kpis" aria-label="Ключевые показатели">
            {d.kpis.map((k) => <Kpi key={k.code} k={k} prevLabel={`Пред. период (${formatDate(d.previous_from).slice(0, 5)}–${formatDate(d.previous_to).slice(0, 5)})`} />)}
          </section>
          <div className="dash-charts">
            <Card title="По магазинам" className="chart-card">
              <StackedBars bars={storeBars} label="Показатели по магазинам" />
            </Card>
            {d.periods.length > 1 && dynKpis.length > 0 && (
              <Card title={`Динамика: ${kpi.name}`} className="chart-card">
                <StackedBars bars={dynBars} label={`Динамика: ${kpi?.name ?? ""}`} />
              </Card>
            )}
            {d.combo && (
              <Card title="Сравнение по периодам" className="chart-card"><ComboChart data={d.combo} label="Сравнение показателей по периодам" /></Card>
            )}
            {storePie && pieField && (
              <Card title="Доли магазинов" className="chart-card">
                {pieFields.length > 1 && (
                  <select className="pie-field" aria-label="Показатель круговой диаграммы" value={pieField.code} onChange={(e) => setPieCode(e.target.value)}>
                    {pieFields.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
                  </select>
                )}
                <PieChart data={storePie} label={`Доли магазинов: ${pieField.name}`} />
              </Card>
            )}
          </div>
        </>
      )}
      <SetupChecklist org={org} hasFormulas={!!d?.has_formulas} />
    </>
  );
}
