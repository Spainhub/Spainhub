import { FormEvent, useState } from "react";
import { api, ApiError } from "../../api/client";
import { Badge, Button, Card, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";

interface Plan { code: string; title: string; max_accounts: number | null; max_members: number | null; history_days: number | null; price_month: string | null; currency: string; note: string | null; position: number; is_active: boolean }
interface Row { organization_id: string; organization: string; plan_code: string | null; status: "active" | "suspended"; effective_status: string; paid_until: string | null; usage: { accounts: number; members: number } }
const numOrNull = (v: string) => (v.trim() === "" ? null : Number(v));
const show = (n: number | null) => (n == null ? "∞" : String(n));

/** Тарифы и подписки организаций. Платежей пока нет: тариф, статус и срок выставляет суперадмин вручную. */
export default function PlansTab() {
  const plans = useAsync(() => api.get<Plan[]>("/admin/plans"), []);
  const subs = useAsync(() => api.get<Row[]>("/admin/subscriptions"), []);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [f, setF] = useState({ code: "", title: "", max_accounts: "", max_members: "", history_days: "", price_month: "", note: "" });
  const run = async (fn: () => Promise<unknown>, ok: string) => { setMsg(null); try { await fn(); setMsg({ kind: "ok", text: ok }); plans.reload(); subs.reload(); } catch (e) { setMsg({ kind: "error", text: e instanceof ApiError ? e.message : "Не удалось выполнить" }); } };
  const savePlan = (e: FormEvent) => { e.preventDefault(); return run(() => api.put(`/admin/plans/${f.code}`, { title: f.title, max_accounts: numOrNull(f.max_accounts), max_members: numOrNull(f.max_members), history_days: numOrNull(f.history_days), price_month: f.price_month.trim() ? f.price_month.replace(",", ".") : null, note: f.note || null }), "Тариф сохранён"); };
  const edit = (p: Plan) => setF({ code: p.code, title: p.title, max_accounts: p.max_accounts?.toString() ?? "", max_members: p.max_members?.toString() ?? "", history_days: p.history_days?.toString() ?? "", price_month: p.price_month ?? "", note: p.note ?? "" });
  const assign = (r: Row, patch: Partial<{ plan_code: string; status: string; paid_until: string | null }>) =>
    run(() => api.put(`/admin/organizations/${r.organization_id}/subscription`, { plan_code: r.plan_code, status: r.status, paid_until: r.paid_until, ...patch }), `Подписка «${r.organization}» обновлена`);

  return (
    <>
      <Card title="Тарифы">
        <Notice kind="info">Платежей пока нет: тариф, статус и «оплачено до» выставляются вручную. Приостановленная или истёкшая подписка переводит кабинет в режим просмотра. Пустой лимит — без ограничения.</Notice>
        {plans.loading && !plans.data && <Spinner />}
        {plans.data && <div className="table-wrap"><table className="plain" aria-label="Тарифы">
          <thead><tr><th>Тариф</th><th className="num">Магазины</th><th className="num">Участники</th><th className="num">История, дн.</th><th className="num">Цена/мес</th><th /></tr></thead>
          <tbody>{plans.data.map((p) => (
            <tr key={p.code}><td>{p.title} <span className="muted small">{p.code}</span></td><td className="num">{show(p.max_accounts)}</td><td className="num">{show(p.max_members)}</td><td className="num">{show(p.history_days)}</td>
              <td className="num">{p.price_month ? `${p.price_month} ${p.currency}` : "—"}</td>
              <td><Button variant="ghost" className="sm" aria-label={`Изменить тариф ${p.title}`} onClick={() => edit(p)}>Изменить</Button>
                {!["pilot"].includes(p.code) && <Button variant="ghost" className="sm danger-text" aria-label={`Удалить тариф ${p.title}`} onClick={() => window.confirm(`Удалить тариф «${p.title}»?`) && run(() => api.del(`/admin/plans/${p.code}`), "Тариф удалён")}>Удалить</Button>}</td></tr>))}</tbody>
        </table></div>}
        <form className="form-grid cols" onSubmit={savePlan} aria-label="Тариф">
          <Field label="Код"><input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} required pattern="[a-z0-9_]+" maxLength={32} placeholder="business" /></Field>
          <Field label="Название"><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} required maxLength={100} /></Field>
          <Field label="Магазинов"><input inputMode="numeric" value={f.max_accounts} onChange={(e) => setF({ ...f, max_accounts: e.target.value })} placeholder="без ограничения" /></Field>
          <Field label="Участников"><input inputMode="numeric" value={f.max_members} onChange={(e) => setF({ ...f, max_members: e.target.value })} placeholder="без ограничения" /></Field>
          <Field label="История, дней"><input inputMode="numeric" value={f.history_days} onChange={(e) => setF({ ...f, history_days: e.target.value })} placeholder="без ограничения" /></Field>
          <Field label="Цена в месяц, ₽"><input inputMode="decimal" value={f.price_month} onChange={(e) => setF({ ...f, price_month: e.target.value })} /></Field>
          <Field label="Примечание"><input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} maxLength={500} /></Field>
          <Button type="submit" variant="primary">Сохранить тариф</Button>
        </form>
      </Card>
      <Card title="Подписки организаций">
        {subs.loading && !subs.data && <Spinner />}
        {subs.data && plans.data && <div className="table-wrap"><table className="plain" aria-label="Подписки организаций">
          <thead><tr><th>Организация</th><th>Тариф</th><th>Статус</th><th>Оплачено до</th><th className="num">Магазины / участники</th></tr></thead>
          <tbody>{subs.data.map((r) => (
            <tr key={r.organization_id}><td>{r.organization}</td>
              <td><select aria-label={`Тариф ${r.organization}`} value={r.plan_code ?? ""} onChange={(e) => assign(r, { plan_code: e.target.value })}>{plans.data!.map((p) => <option key={p.code} value={p.code}>{p.title}</option>)}</select></td>
              <td><select aria-label={`Статус ${r.organization}`} value={r.status} onChange={(e) => assign(r, { status: e.target.value })}><option value="active">Активна</option><option value="suspended">Приостановлена</option></select>
                {r.effective_status === "expired" && <> <Badge tone="warn">истекла</Badge></>}</td>
              <td><input type="date" aria-label={`Оплачено до ${r.organization}`} value={r.paid_until ?? ""} onChange={(e) => assign(r, { paid_until: e.target.value || null })} /></td>
              <td className="num">{r.usage.accounts} / {r.usage.members}</td></tr>))}</tbody>
        </table></div>}
      </Card>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
    </>
  );
}
