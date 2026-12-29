import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useAsync } from "../hooks";
import { formatDate } from "../utils/format";
import { Badge, Card, Notice } from "./ui";

export interface Subscription {
  plan: { code: string; title: string; max_accounts: number | null; max_members: number | null; history_days: number | null; price_month: string | null; currency: string; note: string | null } | null;
  status: "active" | "suspended"; effective_status: "active" | "suspended" | "expired"; paid_until: string | null; usage: { accounts: number; members: number };
}
const lim = (used: number, max: number | null | undefined) => (max == null ? `${used} (без ограничения)` : `${used} из ${max}`);

/** Тариф кабинета и использование лимитов. Платежей пока нет: тариф и срок выставляет администратор платформы. */
export function useSubscription() {
  const { orgId, viewOrg } = useAuth();
  return useAsync(() => api.get<Subscription>(`/orgs/${orgId}/subscription`), [orgId, viewOrg?.id], !!orgId);
}

export function SubscriptionBanner() {
  const s = useSubscription().data;
  if (!s || s.effective_status === "active") return null;
  return <Notice kind="warn">{s.effective_status === "expired" ? `Срок подписки истёк ${s.paid_until ? formatDate(s.paid_until) : ""}.` : "Подписка приостановлена."} Данные доступны для просмотра, изменения закрыты — обратитесь к администратору платформы.</Notice>;
}

export default function SubscriptionCard() {
  const q = useSubscription();
  const s = q.data;
  if (!s) return null;
  const p = s.plan;
  return (
    <Card title="Тариф">
      <p>
        <b>{p?.title ?? "—"}</b> {s.effective_status === "active" ? <Badge tone="ok">активна</Badge> : <Badge tone="warn">{s.effective_status === "expired" ? "истекла" : "приостановлена"}</Badge>}
        {s.paid_until && <span className="muted small"> · оплачено до {formatDate(s.paid_until)}</span>}
      </p>
      <ul className="plain-list">
        <li>Магазины: {lim(s.usage.accounts, p?.max_accounts)}</li>
        <li>Участники: {lim(s.usage.members, p?.max_members)}</li>
        <li>История отчётов: {p?.history_days ? `за последние ${p.history_days} дн.` : "без ограничения"}</li>
      </ul>
      {p?.note && <p className="muted small">{p.note}</p>}
      <p className="muted small">Сменить тариф или продлить подписку — через администратора платформы.</p>
    </Card>
  );
}
