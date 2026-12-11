import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { DashKpi, Dashboard as Dash, SellerAccount } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import DataStatus, { CogsCoverage, Coverage } from "../../components/DataStatus";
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
import { MP_COLORS, SPLITS, Split, parts, splitFields } from "./breakdown";

export { MP_COLORS };
const num = (v: string | null | undefined) => (v === null || v === undefined ? null : Number(v));

/** Ключевой показатель: итог по всем магазинам; подробности (по маркетплейсам, прошлый период) — во всплывающей подсказке. */
export function Kpi({ k, prevLabel }: { k: DashKpi; prevLabel: string }) {
  const shown = formatCell(k.total, k);
  const pc = k.total !== null && k.previous !== null ? pctChange(k.total, k.previous) : null;
  return (
    <div className="kpi has-tip" tabIndex={0} data-testid={`kpi-${k.code}`}>
      <div className="kpi-title">{k.name}{k.errors.length > 0 && <span className="warn-mark" role="img" aria-label={k.errors.join("; ")} title={k.errors.join("; ")}> ⚠</span>}</div>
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
  const accs = useAsync(() => api.get<SellerAccount[]>(`/orgs/${org}/seller-accounts`), [org]);
  const cogs = useAsync(() => api.get<CogsCoverage>(`/orgs/${org}/reports/cogs-coverage`, { date_from: period.from, date_to: period.to, account_ids: stores.length ? stores.join(",") : undefined }), [org, period.from, period.to, stores], valid);
  const cov = useAsync(() => api.get<Coverage>(`/orgs/${org}/reports/data-coverage`, { date_from: period.from, date_to: period.to }), [org, period.from, period.to], valid);
  const d = valid ? q.data : null;
  const noAccounts = q.errorStatus === 409;
  const [dynCode, setDynCode] = useState("");
  const [dynSplit, setDynSplit] = useState<Split>("total");
  const [cmpSplit, setCmpSplit] = useState<Split>("total");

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
    const extras = pieFields.slice(1);                                  // остальные отмеченные поля — отдельные столбцы справа от «Доли»
    const slices = d.stores.map((s, i) => ({ code: s.id, name: s.name, color: PALETTE[i % PALETTE.length], unit: pieField.unit, output_type: pieField.output_type, decimals: pieField.decimals, value: s.values[pieField.code] ?? "0", sub: s.title, subColor: MP_COLORS[s.marketplace],
      extra: Object.fromEntries(extras.map((e) => [e.code, s.values[e.code] ?? null])) }));
    return { slices, extras };
  }, [d, pieField, pieFields]);

  const dynFields = useMemo(() => d?.dynamics?.fields ?? [], [d]);
  const dyn = dynFields.find((f) => f.code === dynCode) ?? dynFields[0];     // динамика — выбранное поле; по умолчанию первое отмеченное
  const split: Split = dyn?.output_type === "percent" ? "total" : dynSplit;   // проценты по частям не складываются в столбец — только итог
  const dynBars: BarItem[] = useMemo(() => {
    if (!d || !dyn) return [];
    const ps = parts(dyn, split, d.stores);
    return d.periods.map((p) => ({
      id: p, label: periodLabel(p),
      segs: ps.map((x, i) => ({ key: x.key, label: x.label, color: x.color ?? dyn.color ?? PALETTE[i % PALETTE.length], value: num(x.series[p]), text: formatCell(x.series[p], { ...dyn, negative_style: "plain" }).text })),
    }));
  }, [d, dyn, split]);
  const combo = useMemo(() => (d?.combo ? { ...d.combo, fields: splitFields(d.combo.fields, cmpSplit, d.stores) } : null), [d, cmpSplit]);
  const splitSelect = (label: string, value: Split, on: (v: Split) => void, noPercent = false) => (
    <select className="chart-split" aria-label={label} value={noPercent ? "total" : value} disabled={noPercent} onChange={(e) => on(e.target.value as Split)}>
      {SPLITS.filter((o) => o.value !== "entity" || d?.stores.some((x) => x.legal_entity)).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );

  return (
    <>
      {accs.data && d && d.has_formulas && <DataStatus accounts={accs.data} selected={stores} marketplace={dashMp || undefined} coverage={valid ? cov.data : null} periodTo={period.to} cogs={valid ? cogs.data : null} />}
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
            {d.periods.length > 1 && dyn && (
              <Card title="Динамика" className="chart-card span-2" actions={<>
                {dynFields.length > 1 && <select className="chart-split" aria-label="Показатель динамики" value={dyn.code} onChange={(e) => setDynCode(e.target.value)}>{dynFields.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}</select>}
                {splitSelect("Разбивка динамики", dynSplit, setDynSplit, dyn.output_type === "percent")}
              </>}>
                <StackedBars bars={dynBars} label={`Динамика: ${dyn.name}`} zoomable />
              </Card>
            )}
            {combo && (
              <Card title="Сравнение по периодам" className="chart-card span-2" actions={splitSelect("Разбивка сравнения", cmpSplit, setCmpSplit)}>
                <ComboChart data={combo} label="Сравнение показателей по периодам" />
              </Card>
            )}
          </div>
        </>
      )}
      <SetupChecklist org={org} hasFormulas={!!d?.has_formulas} />
    </>
  );
}
