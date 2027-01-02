import { useState } from "react";
import { api, download } from "../../api/client";
import BiView from "../../components/BiView";
import type { BiData, BiReportDef } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { Card, EmptyState, ErrorState, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { usePeriod } from "../../period/PeriodContext";

/** Отчёт конструктора: настройки задаёт суперадмин, клиент меняет только период и магазины (общая панель фильтров). */
function BiBlock({ r, org }: { r: BiReportDef; org: string }) {
  const { period, valid, stores, dashMp, filtersJson } = usePeriod();
  const [busyX, setBusyX] = useState(false);
  const q = useAsync(() => api.get<BiData>(`/orgs/${org}/bi/reports/${r.id}/data`, { date_from: period.from, date_to: period.to, account_ids: stores.length ? stores.join(",") : undefined, marketplace: dashMp || undefined, filters: filtersJson || undefined }),
    [org, r.id, period.from, period.to, stores, dashMp, filtersJson], valid);
  return (
    <Card title={r.title} className={`chart-card ${r.wide ? "span-2" : ""}`} actions={q.data && r.kind !== "kpi" && r.kind !== "pie" && r.kind !== "waterfall" ? (
      <button type="button" className="btn-text" disabled={busyX} onClick={async () => { setBusyX(true); try { await download(`/orgs/${org}/bi/reports/${r.id}/export`, `report_${period.from}_${period.to}.xlsx`, { date_from: period.from, date_to: period.to, ...(stores.length ? { account_ids: stores.join(",") } : {}), ...(dashMp ? { marketplace: dashMp } : {}), ...(filtersJson ? { filters: filtersJson } : {}) }); } finally { setBusyX(false); } }}>Excel</button>) : undefined}>
      {q.loading && !q.data && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      {q.data && <BiView d={q.data} title={r.title} />}
    </Card>
  );
}

/** Аналитика: только отчёты, которые суперадмин собрал и опубликовал в «Администрирование → Конструктор отчётов». Своих блоков у страницы нет. */
export default function AnalyticsPage() {
  const { orgId } = useAuth();
  const org = orgId!;
  const { valid } = usePeriod();
  const bi = useAsync(() => api.get<BiReportDef[]>(`/orgs/${org}/bi/reports`), [org]);
  return (
    <>
      {bi.loading && !bi.data && <Spinner />}
      {bi.error && <ErrorState message={bi.error} onRetry={bi.reload} />}
      {bi.data && bi.data.length === 0 && <EmptyState title="Отчёты ещё не опубликованы" hint="Здесь появятся диаграммы и сводные таблицы, которые настроит администратор сервиса." />}
      {bi.data && bi.data.length > 0 && valid && <div className="dash-charts">{bi.data.map((r) => <BiBlock key={r.id} r={r} org={org} />)}</div>}
    </>
  );
}
