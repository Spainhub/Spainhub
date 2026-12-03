import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, download } from "../../api/client";
import type { CalcValues, Marketplace, SellerAccount } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import ReportTable from "../../components/ReportTable";
import { EmptyState, ErrorState, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { usePeriod } from "../../period/PeriodContext";

const MP_TABS: { id: Marketplace; title: string; color: string }[] = [
  { id: "wildberries", title: "Wildberries", color: "#a23ee6" },
  { id: "ozon", title: "Ozon", color: "#1d6bff" },
];

/** P&L: таблица целиком из расчётных полей администратора. Период — общий фильтр (сверху), показатели — строки, периоды — колонки. */
export default function PnlPage() {
  const { orgId, me } = useAuth();
  const org = orgId!;
  const { period, valid, store, setStore, marketplace: mp, setMarketplace: setMp, filtersJson } = usePeriod();

  const accounts = useAsync(() => api.get<SellerAccount[]>(`/orgs/${org}/seller-accounts`), [org]);
  const storeAcc = (accounts.data ?? []).find((a) => a.id === store);
  const has = (m: Marketplace) => (accounts.data ?? []).some((a) => a.marketplace === m);
  const picked = useRef(false);
  useEffect(() => {                                   // по умолчанию — маркетплейс, у которого есть магазины
    if (accounts.data && !picked.current) {
      picked.current = true;
      if (!has("wildberries") && has("ozon")) setMp("ozon");
    }
  }, [accounts.data]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (storeAcc && storeAcc.marketplace !== mp) setMp(storeAcc.marketplace); }, [store]); // eslint-disable-line react-hooks/exhaustive-deps   // выбрали магазин другого маркетплейса — показываем его вкладку

  const data = useAsync(
    () => api.get<CalcValues>(`/orgs/${org}/reports/calculations`, { marketplace: mp, date_from: period.from, date_to: period.to, granularity: period.gran, account_id: store || undefined, filters: filtersJson }),
    [org, mp, store, filtersJson, period.from, period.to, period.gran],
    !!accounts.data && has(mp) && valid && (!storeAcc || storeAcc.marketplace === mp),
  );
  const r = has(mp) && valid && (!storeAcc || storeAcc.marketplace === mp) ? data.data : null;
  const isAdmin = !!me?.user.is_platform_admin;
  const [exporting, setExporting] = useState(false);
  const [exportErr, setExportErr] = useState("");
  const exportXlsx = async () => {
    setExporting(true); setExportErr("");
    try {
      const query: Record<string, string> = { marketplace: mp, date_from: period.from, date_to: period.to, granularity: period.gran };
      if (store) query.account_id = store;
      if (filtersJson) query.filters = filtersJson;
      await download(`/orgs/${org}/reports/calculations/export`, `pnl_${mp}_${period.from}_${period.to}.xlsx`, query);
    } catch (e) { setExportErr(e instanceof Error ? e.message : "Не удалось выгрузить файл"); }
    finally { setExporting(false); }
  };

  return (
    <>
      <div className="mp-bar">
        <div className="mp-tabs" role="tablist" aria-label="Маркетплейс">
          {MP_TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={mp === t.id} className={mp === t.id ? "active" : ""} onClick={() => { setMp(t.id); if (storeAcc && storeAcc.marketplace !== t.id) setStore(""); }}>
              <i className="sw" style={{ background: t.color }} />{t.title}
              {accounts.data && <small>{accounts.data.filter((a) => a.marketplace === t.id).length || "—"}</small>}
            </button>
          ))}
        </div>
        {r && r.fields.length > 0 && <button type="button" className="btn" onClick={exportXlsx} disabled={exporting}>{exporting ? "Готовим файл…" : "Экспорт в Excel"}</button>}
      </div>
      {exportErr && <ErrorState message={exportErr} />}

      {accounts.error && <ErrorState message={accounts.error} onRetry={accounts.reload} />}
      {accounts.data && !has(mp) && (
        <EmptyState title={`Магазины ${MP_TABS.find((t) => t.id === mp)!.title} не подключены`} hint="Подключите магазин, чтобы увидеть его отчёт.">
          <Link className="btn btn-primary" to="/connections">+ Добавить магазин</Link>
        </EmptyState>
      )}
      {has(mp) && valid && data.loading && !r && <Spinner label="Считаем отчёт…" />}
      {has(mp) && valid && data.error && <ErrorState message={data.error} onRetry={data.reload} />}
      {r && r.fields.length === 0 && (
        <EmptyState title="Для этого отчёта не заданы расчёты" hint="Состав строк отчёта задаёт администратор: Администрирование → Расчёты.">
          {isAdmin && <Link className="btn btn-primary" to="/admin">Настроить расчёты</Link>}
        </EmptyState>
      )}
      {r && r.fields.length > 0 && <ReportTable data={r} label={`Отчёт ${MP_TABS.find((t) => t.id === mp)!.title}`} />}
    </>
  );
}
