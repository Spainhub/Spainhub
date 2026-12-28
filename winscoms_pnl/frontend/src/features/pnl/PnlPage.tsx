import DataStatus, { CogsCoverage, Coverage } from "../../components/DataStatus";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, download } from "../../api/client";
import type { CalcValues, Marketplace, SellerAccount } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import ReportTable from "../../components/ReportTable";
import TraceModal, { type TraceQuery } from "../../components/TraceModal";
import { EmptyState, ErrorState, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { usePeriod } from "../../period/PeriodContext";

const MP_TABS: { id: "" | Marketplace; title: string; color: string | null }[] = [
  { id: "", title: "Все", color: null },
  { id: "wildberries", title: "Wildberries", color: "#a23ee6" },
  { id: "ozon", title: "Ozon", color: "#1d6bff" },
];

/** P&L: таблица целиком из расчётных полей администратора. Период — общий фильтр (сверху), показатели — строки, периоды — колонки. */
export default function PnlPage() {
  const { orgId, me } = useAuth();
  const org = orgId!;
  const { period, valid, stores, setStores, marketplace: mp, setMarketplace: setMp, filtersJson } = usePeriod();

  const cogs = useAsync(() => api.get<CogsCoverage>(`/orgs/${org}/reports/cogs-coverage`, { date_from: period.from, date_to: period.to, account_ids: stores.length ? stores.join(",") : undefined }), [org, period.from, period.to, stores], valid);
  const cov = useAsync(() => api.get<Coverage>(`/orgs/${org}/reports/data-coverage`, { date_from: period.from, date_to: period.to }), [org, period.from, period.to], valid);
  const accounts = useAsync(() => api.get<SellerAccount[]>(`/orgs/${org}/seller-accounts`), [org]);
  const mpStores = (accounts.data ?? []).filter((a) => (!mp || a.marketplace === mp) && stores.includes(a.id)).map((a) => a.id);   // выбранные магазины (среди магазинов текущего маркетплейса)
  const accountIds = mpStores.length ? mpStores.join(",") : undefined;
  const has = (m: "" | Marketplace) => (accounts.data ?? []).some((a) => !m || a.marketplace === m);
  const api_mp = mp || "all";                           // «Все» — сводка общих полей по всем магазинам

  const data = useAsync(
    () => api.get<CalcValues>(`/orgs/${org}/reports/calculations`, { marketplace: api_mp, date_from: period.from, date_to: period.to, granularity: period.gran, account_ids: accountIds, filters: filtersJson }),
    [org, mp, accountIds, filtersJson, period.from, period.to, period.gran],
    !!accounts.data && has(mp) && valid,
  );
  const r = has(mp) && valid ? data.data : null;
  const isAdmin = !!me?.user.is_platform_admin;
  const [trace, setTrace] = useState<TraceQuery | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportErr, setExportErr] = useState("");
  const exportXlsx = async () => {
    setExporting(true); setExportErr("");
    try {
      const query: Record<string, string> = { marketplace: api_mp, date_from: period.from, date_to: period.to, granularity: period.gran };
      if (accountIds) query.account_ids = accountIds;
      if (filtersJson) query.filters = filtersJson;
      await download(`/orgs/${org}/reports/calculations/export`, `pnl_${api_mp}_${period.from}_${period.to}.xlsx`, query);
    } catch (e) { setExportErr(e instanceof Error ? e.message : "Не удалось выгрузить файл"); }
    finally { setExporting(false); }
  };

  return (
    <>
      <div className="mp-bar">
        <div className="mp-tabs" role="tablist" aria-label="Маркетплейс">
          {MP_TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={mp === t.id} className={mp === t.id ? "active" : ""} onClick={() => { setMp(t.id); setStores([]); }}>
              {t.color && <i className="sw" style={{ background: t.color }} />}{t.title}
              {accounts.data && <small>{accounts.data.filter((a) => !t.id || a.marketplace === t.id).length || "—"}</small>}
            </button>
          ))}
        </div>
        {r && r.fields.length > 0 && <button type="button" className="btn" onClick={exportXlsx} disabled={exporting}>{exporting ? "Готовим файл…" : "Экспорт в Excel"}</button>}
      </div>
      {exportErr && <ErrorState message={exportErr} />}

      {accounts.data && has(mp) && !(r && r.fields.length > 0) && <DataStatus accounts={accounts.data} selected={stores} marketplace={mp || undefined} coverage={valid ? cov.data : null} periodTo={period.to} cogs={valid ? cogs.data : null} />}
      {accounts.error && <ErrorState message={accounts.error} onRetry={accounts.reload} />}
      {accounts.data && !has(mp) && (
        <EmptyState title={mp ? `Магазины ${MP_TABS.find((t) => t.id === mp)!.title} не подключены` : "Магазины ещё не подключены"} hint="Подключите магазин, чтобы увидеть его отчёт.">
          <Link className="btn btn-primary" to="/connections">+ Добавить магазин</Link>
        </EmptyState>
      )}
      {has(mp) && valid && data.loading && !r && <Spinner label="Считаем отчёт…" />}
      {has(mp) && valid && data.error && <ErrorState message={data.error} onRetry={data.reload} />}
      {r && r.fields.length === 0 && (
        <EmptyState title={mp ? "Для этого отчёта не заданы расчёты" : "Общие формулы не заданы"} hint={mp ? "Состав строк отчёта задаёт администратор: Администрирование → Расчёты." : "Сводный отчёт строится по общим формулам: Администрирование → Расчёты → «Общие формулы»."}>
          {isAdmin && <Link className="btn btn-primary" to="/admin">Настроить расчёты</Link>}
        </EmptyState>
      )}
      {r && r.fields.length > 0 && <div className={`pnl-${mp || "all"}`}><ReportTable onCell={mp ? (code, p) => setTrace({ org, marketplace: mp, code, period: p, from: period.from, to: period.to, gran: period.gran, accountIds, filters: filtersJson }) : undefined} lead={accounts.data && has(mp) ? <DataStatus accounts={accounts.data} selected={stores} marketplace={mp || undefined} coverage={valid ? cov.data : null} periodTo={period.to} cogs={valid ? cogs.data : null} /> : undefined} data={r} label={mp ? `Отчёт ${MP_TABS.find((t) => t.id === mp)!.title}` : "Отчёт по всем маркетплейсам"} /></div>}
      {trace && <TraceModal q={trace} onClose={() => setTrace(null)} />}
    </>
  );
}
