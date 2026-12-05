import { useMemo } from "react";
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
      <div className="kpi-foot">                                                         {/* бейдж изменения — всегда внизу карточки, одинаково у всех */}
      {pc !== null && !/^-?0\.0+$/.test(pc) && (
        <div className={`kpi-delta ${isNegative(pc) ? "down" : "up"}`} title="Изменение к предыдущему периоду">
          <svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false"><path d={isNegative(pc) ? "M5 9 1 2h8z" : "M5 1l4 7H1z"} fill="currentColor" /></svg>
          <span>{formatPercent(pc.replace("-", ""))}</span><span className="sr-only">{isNegative(pc) ? " снижение" : " рост"}</span>
        </div>
      )}
      </div>
      <div className="tip" role="tooltip">
        {k.description && <p>{k.description}</p>}
        <table><tbody>
          {k.by_marketplace.map((m) => <tr key={m.marketplace}><th><i className="sw" style={{ background: MP_COLORS[m.marketplace] }} />{m.title}</th><td>{formatCell(m.value, k).text}</td></tr>)}
          <tr><th>{prevLabel}</th><td>{formatCell(k.previous, k).text}</td></tr>
        </tbody></table>
        {k.errors.map((e) => <p key={e} className="warn-text small">{e}</p>)}
        <p className="muted small">Поле <code>{`{${k.code}}`}</code></p>
      </div>
    </div>
  );
}

export default function Dashboard() {
  const { orgId, me } = useAuth();
  const org = orgId!;
  const { period, valid, stores, dashMp, filtersJson } = usePeriod();
  const q = useAsync(() => api.get<Dash>(`/orgs/${org}/reports/dashboard`, { date_from: period.from, date_to: period.to, granularity: period.gran, account_ids: stores.length ? stores.join(",") : undefined, marketplace: dashMp || undefined, filters: filtersJson }),
    [org, period.from, period.to, period.gran, stores, dashMp, filtersJson], valid);
  const d = valid ? q.data : null;
  const noAccounts = q.errorStatus === 409;
  const dynKpis = useMemo(() => (d?.kpis ?? []).filter((k) => k.output_type !== "percent"), [d]);

  const storeBars: BarItem[] = useMemo(() => {
    if (!d) return [];
    return d.stores.map((s) => ({
      id: s.id, label: s.name, sublabel: s.title, subColor: MP_COLORS[s.marketplace],
      segs: d.chart_fields.map((f, i) => ({ key: f.code, label: f.name, color: f.color ?? PALETTE[i % PALETTE.length], value: num(s.values[f.code]), text: formatCell(s.values[f.code], { ...f, negative_style: "plain" }).text })),
    }));
  }, [d]);

  const pieFields = useMemo(() => d?.pie?.fields ?? [], [d]);
  const pieField = pieFields[0];                                     // показатель круговой — первое поле с отметкой «круговая» (порядок задаёт администратор)
  const storePie: Dash["pie"] = useMemo(() => {                    // круговая: доля каждого магазина в итоге выбранного показателя
    if (!d || !pieField) return null;
    const slices = d.stores.map((s, i) => ({ code: s.id, name: s.name, color: PALETTE[i % PALETTE.length], unit: pieField.unit, output_type: pieField.output_type, decimals: pieField.decimals, value: s.values[pieField.code] ?? "0", sub: s.title, subColor: MP_COLORS[s.marketplace] }));
    return { slices };
  }, [d, pieField]);

  const kpi = dynKpis[0];                                         // динамика — по первому виджету (без переключателей)
  const dynBars: BarItem[] = useMemo(() => {
    if (!d || !kpi) return [];
    return d.periods.map((p) => ({
      id: p, label: periodLabel(p),
      segs: [{ key: kpi.code, label: kpi.name, color: kpi.color ?? PALETTE[0], value: num(kpi.series[p]), text: formatCell(kpi.series[p], { ...kpi, negative_style: "plain" }).text }],      // агрегат по выбранным магазинам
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
            {storePie && pieField && (
              <Card title="Доли магазинов" className="chart-card">
                <PieChart data={storePie} label={`Доли магазинов: ${pieField.name}`} nameHeader="Магазин" valueHeader={pieField.name} />
              </Card>
            )}
            {d.periods.length > 1 && dynKpis.length > 0 && (
              <Card title="Динамика" className="chart-card span-2">
                <StackedBars bars={dynBars} label={`Динамика: ${kpi?.name ?? ""}`} zoomable />
              </Card>
            )}
            {d.combo && (
              <Card title="Сравнение по периодам" className="chart-card span-2"><ComboChart data={d.combo} label="Сравнение показателей по периодам" /></Card>
            )}
          </div>
        </>
      )}
      <SetupChecklist org={org} hasFormulas={!!d?.has_formulas} />
    </>
  );
}
