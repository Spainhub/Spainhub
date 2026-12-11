import { useState } from "react";
import { api, ApiError } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import { Button, Card, EmptyState, ErrorState, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";

interface Item { code: string; title: string; marketplace: number | string; ours: number | string; diff: number | string; status: "ok" | "diff" }
interface WbReport { account: string; report_id: string; date_from: string; date_to: string; rows_loaded: number; payout: number | string; status: "ok" | "diff" | "missing"; items: Item[] }
interface Ozon { account: string; date_from: string; date_to: string; sales: { amount: number | string; fee: number | string }; returns: { amount: number | string; fee: number | string }; services: { name: string; amount: number | string }[]; accrued: number | string; opening_balance: number | string; closing_balance: number | string; payments: number | string; items: Item[]; status: "ok" | "diff" }
interface Data { wildberries: WbReport[]; ozon: Ozon[]; fetched_at: string | null; note: string }
interface Refresh { results: { account: string; ok: boolean; message: string }[] }

const money = (v: number | string) => Number(v).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const ru = (iso: string) => iso.split("-").reverse().join(".");
const iso = (d: Date) => d.toISOString().slice(0, 10);
function lastMonth(): [string, string] {
  const n = new Date();
  return [iso(new Date(Date.UTC(n.getFullYear(), n.getMonth() - 1, 1))), iso(new Date(Date.UTC(n.getFullYear(), n.getMonth(), 0)))];
}

function Items({ items }: { items: Item[] }) {
  return (
    <table className="data-table">
      <thead><tr><th>Показатель</th><th className="num">Маркетплейс</th><th className="num">У нас</th><th className="num">Разница</th></tr></thead>
      <tbody>{items.map((i) => (
        <tr key={i.code} className={i.status === "diff" ? "row-warn" : undefined}>
          <td>{i.title}</td><td className="num">{money(i.marketplace)}</td><td className="num">{money(i.ours)}</td>
          <td className="num">{i.status === "diff" ? <b>⚠ {money(i.diff)}</b> : "✓"}</td>
        </tr>
      ))}</tbody>
    </table>
  );
}

export default function ReconciliationPage() {
  const { orgId, isOrgAdmin } = useAuth();
  const org = orgId!;
  const [def] = useState(lastMonth);
  const [from, setFrom] = useState(def[0]);
  const [to, setTo] = useState(def[1]);
  const [busy, setBusy] = useState(false);
  const [msgs, setMsgs] = useState<Refresh["results"]>([]);
  const [err, setErr] = useState<string | null>(null);
  const data = useAsync(() => api.get<Data>(`/orgs/${org}/reconciliation`, { date_from: from, date_to: to }), [org, from, to]);

  async function refresh() {
    setBusy(true); setErr(null);
    try {
      const r = await api.post<Refresh>(`/orgs/${org}/reconciliation/refresh`, { date_from: from, date_to: to });
      setMsgs(r.results);
      data.reload();
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось получить сводки"); } finally { setBusy(false); }
  }

  const d = data.data;
  const empty = d && !d.wildberries.length && !d.ozon.length;
  return (
    <>
      <PageHeader title="Сверка с маркетплейсами" subtitle="Итоги самих маркетплейсов против наших расчётов: где цифры расходятся, там данные неполные или классификация неверна."
        actions={isOrgAdmin ? <Button onClick={refresh} disabled={busy}>{busy ? "Загрузка…" : "Получить сводки"}</Button> : undefined} />
      <Card>
        <div className="form-two">
          <label>С <input type="date" aria-label="С" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label>По <input type="date" aria-label="По" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        </div>
      </Card>
      {err && <Notice kind="error">{err}</Notice>}
      {msgs.filter((m) => !m.ok).map((m, i) => <Notice key={i} kind="warn"><b>{m.account}</b>: {m.message}</Notice>)}
      {data.loading && <Spinner />}
      {data.error && <ErrorState message="Не удалось загрузить сверку" onRetry={data.reload} />}
      {empty && <EmptyState title="Сводок пока нет" hint={isOrgAdmin ? "Нажмите «Получить сводки»: WB отдаёт список отчётов не чаще раза в минуту." : "Попросите администратора получить сводки."} />}
      {d?.wildberries.map((r) => (
        <Card key={`${r.account}${r.report_id}`} title={`WB · ${r.account} · отчёт ${r.report_id} (${ru(r.date_from)}–${ru(r.date_to)})`}>
          {r.status === "missing" && <Notice kind="warn">Строки этого отчёта у нас не загружены — обновите данные магазина.</Notice>}
          <p className="muted small">Строк загружено: {r.rows_loaded} · к выплате по данным WB: {money(r.payout)} ₽</p>
          <Items items={r.items} />
        </Card>
      ))}
      {d?.ozon.map((r) => (
        <Card key={`${r.account}${r.date_from}`} title={`Ozon · ${r.account} · ${ru(r.date_from)}–${ru(r.date_to)}`}>
          <table className="data-table">
            <tbody>
              <tr><td>Продажи / комиссия</td><td className="num">{money(r.sales.amount)} / {money(r.sales.fee)}</td></tr>
              <tr><td>Возвраты / комиссия</td><td className="num">{money(r.returns.amount)} / {money(r.returns.fee)}</td></tr>
              {r.services.map((s) => <tr key={s.name}><td>{s.name}</td><td className="num">{money(s.amount)}</td></tr>)}
              <tr><td><b>Начислено</b></td><td className="num"><b>{money(r.accrued)}</b></td></tr>
              <tr><td>Выплачено</td><td className="num">{money(r.payments)}</td></tr>
              <tr><td>Баланс: на начало / на конец</td><td className="num">{money(r.opening_balance)} / {money(r.closing_balance)}</td></tr>
            </tbody>
          </table>
          <Items items={r.items} />
        </Card>
      ))}
      {d && !empty && <p className="muted small">{d.note}{d.fetched_at && ` Сводки получены ${new Date(d.fetched_at).toLocaleString("ru-RU")}.`}</p>}
    </>
  );
}
