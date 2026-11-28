import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { CalcValues, Marketplace, SellerAccount } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import ReportTable from "../../components/ReportTable";
import { EmptyState, ErrorState, Field, Spinner } from "../../components/ui";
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
  const { period, valid } = usePeriod();
  const [mp, setMp] = useState<Marketplace>("wildberries");
  const [account, setAccount] = useState("");

  const accounts = useAsync(() => api.get<SellerAccount[]>(`/orgs/${org}/seller-accounts`), [org]);
  const mine = (accounts.data ?? []).filter((a) => a.marketplace === mp);
  const has = (m: Marketplace) => (accounts.data ?? []).some((a) => a.marketplace === m);
  const picked = useRef(false);
  useEffect(() => {                                   // по умолчанию — маркетплейс, у которого есть магазины
    if (accounts.data && !picked.current) {
      picked.current = true;
      if (!has("wildberries") && has("ozon")) setMp("ozon");
    }
  }, [accounts.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const data = useAsync(
    () => api.get<CalcValues>(`/orgs/${org}/reports/calculations`, { marketplace: mp, date_from: period.from, date_to: period.to, granularity: period.gran, account_id: account || undefined }),
    [org, mp, account, period.from, period.to, period.gran],
    !!accounts.data && has(mp) && valid,
  );
  const r = has(mp) && valid ? data.data : null;
  const isAdmin = !!me?.user.is_platform_admin;

  return (
    <>
      <div className="mp-bar">
        <div className="mp-tabs" role="tablist" aria-label="Маркетплейс">
          {MP_TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={mp === t.id} className={mp === t.id ? "active" : ""} onClick={() => { setMp(t.id); setAccount(""); }}>
              <i className="sw" style={{ background: t.color }} />{t.title}
              {accounts.data && <small>{accounts.data.filter((a) => a.marketplace === t.id).length || "—"}</small>}
            </button>
          ))}
        </div>
        {mine.length > 1 && (
          <Field label="Магазин">
            <select value={account} onChange={(e) => setAccount(e.target.value)}>
              <option value="">Все магазины</option>
              {mine.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </Field>
        )}
      </div>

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
