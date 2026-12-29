import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useAsync } from "../hooks";
import { formatDate } from "../utils/format";
import { Badge, Card, Notice } from "./ui";

export interface Subscription {
  plan: { code: string; title: string; max_accounts: number | null; max_members: number | null; history_days: number | null; price_month: string | null; currency: string; note: string | null } | null;
  status: "active" | "suspended"; effective_status: "active" | "suspended" | "expired"; paid_until: string | null; days_left: number | null; pay_url: string; usage: { accounts: number; members: number };
}
const lim = (used: number, max: number | null | undefined) => (max == null ? `${used} (без ограничения)` : `${used} из ${max}`);

/** Тариф кабинета и использование лимитов. Платежей пока нет: тариф и срок выставляет администратор платформы. */
export function useSubscription() {
  const { orgId, viewOrg } = useAuth();
  return useAsync(() => api.get<Subscription>(`/orgs/${orgId}/subscription`), [orgId, viewOrg?.id], !!orgId);
}

const SOON_DAYS = 7;
const daysWord = (n: number) => (n % 10 === 1 && n % 100 !== 11 ? "день" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "дня" : "дней");
const payLink = (url: string, text: string) => <a className="btn sm" href={url} target="_blank" rel="noopener noreferrer">{text}</a>;

/** Предупреждение в кабинете: подписка приостановлена/истекла (режим просмотра) или скоро закончится. Оплата — на сайте. */
export function SubscriptionBanner() {
  const s = useSubscription().data;
  if (!s) return null;
  if (s.effective_status !== "active") {
    return <Notice kind="warn">{s.effective_status === "expired" ? `Срок подписки истёк ${s.paid_until ? formatDate(s.paid_until) : ""}.` : "Подписка приостановлена."} Данные доступны для просмотра, изменения закрыты. {payLink(s.pay_url, "Оплатить на сайте")}</Notice>;
  }
  if (s.days_left !== null && s.days_left <= SOON_DAYS) {
    return <Notice kind="warn">Подписка заканчивается {s.days_left === 0 ? "сегодня" : `через ${s.days_left} ${daysWord(s.days_left)}`} ({formatDate(s.paid_until!)}). {payLink(s.pay_url, "Продлить на сайте")}</Notice>;
  }
  return null;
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
      <div className="sub-usage">
        <div><span className="muted small">Магазины</span><b>{lim(s.usage.accounts, p?.max_accounts)}</b></div>
        <div><span className="muted small">Участники</span><b>{lim(s.usage.members, p?.max_members)}</b></div>
        <div><span className="muted small">История отчётов</span><b>{p?.history_days ? `${p.history_days} дн.` : "без ограничения"}</b></div>
      </div>
      {p?.note && <p className="muted small">{p.note}</p>}
      <p className="muted small">Оплатить или продлить подписку, а также сменить тариф — на сайте. {payLink(s.pay_url, "Перейти к оплате")}</p>
    </Card>
  );
}
