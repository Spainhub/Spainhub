import { useEffect, useMemo, useState } from "react";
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
      {k.total === null && <div className="kpi-note">{k.by_marketplace.map((m) => `${m.title}: ${formatCell(m.value, k).text}`).join(" · ") || "Нет данных за период"}</div>}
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
  const { period, valid, store } = usePeriod();
  const q = useAsync(() => api.get<Dash>(`/orgs/${org}/reports/dashboard`, { date_from: period.from, date_to: period.to, granularity: period.gran, account_id: store || undefined }),
    [org, period.from, period.to, period.gran, store], valid);
  const d = valid ? q.data : null;
  const noAccounts = q.errorStatus === 409;
  const [kpiCode, setKpiCode] = useState<string>("");
  const dynKpis = useMemo(() => (d?.kpis ?? []).filter((k) => k.output_type !== "percent"), [d]);
  useEffect(() => { if (dynKpis.length && !dynKpis.some((k) => k.code === kpiCode)) setKpiCode(dynKpis[0].code); }, [dynKpis, kpiCode]);

  const storeBars: BarItem[] = useMemo(() => {
    if (!d) return [];
    return d.stores.map((s) => ({
      id: s.id, label: s.name, sublabel: s.title,
      segs: d.chart_fields.map((f, i) => ({ key: f.code, label: f.name, color: f.color ?? PALETTE[i % PALETTE.length], value: num(s.values[f.code]), text: formatCell(s.values[f.code], { ...f, negative_style: "plain" }).text })),
    }));
  }, [d]);

  const kpi = dynKpis.find((k) => k.code === kpiCode);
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
              <Card title="Динамика" className="chart-card" actions={
                <div className="chips" role="group" aria-label="Показатель динамики">
                  {dynKpis.map((k) => <button key={k.code} type="button" className={`chip ${k.code === kpiCode ? "chip-on" : ""}`} aria-pressed={k.code === kpiCode} onClick={() => setKpiCode(k.code)}>{k.name}</button>)}
                </div>}>
                <StackedBars bars={dynBars} label={`Динамика: ${kpi?.name ?? ""}`} />
              </Card>
            )}
            {d.combo && (
              <Card title="Сравнение по периодам" className="chart-card"><ComboChart data={d.combo} label="Сравнение показателей по периодам" /></Card>
            )}
            {d.pie && (
              <Card title="Структура" className="chart-card"><PieChart data={d.pie} label="Структура показателей" /></Card>
            )}
          </div>
        </>
      )}
      <SetupChecklist org={org} hasFormulas={!!d?.has_formulas} />
    </>
  );
}
