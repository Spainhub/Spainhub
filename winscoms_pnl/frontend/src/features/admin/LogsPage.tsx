import { useState } from "react";
import { api } from "../../api/client";
import type { LogEvents, LogUploads, LogUser, Organization, SyncJob, UserActivity } from "../../api/types";
import { PageHeader } from "../../components/PageHeader";
import { Badge, Button, Card, EmptyState, ErrorState, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatDateTime } from "../../utils/format";
import { ROLE_LABEL } from "../../utils/roles";

const PAGE = 20;
const JOB: Record<SyncJob["status"], [string, "neutral" | "ok" | "warn" | "error" | "accent"]> = {
  queued: ["В очереди", "neutral"], running: ["Выполняется", "accent"], succeeded: ["Готово", "ok"], failed: ["Ошибка", "error"], partial: ["Частично", "warn"], cancelled: ["Отменено", "neutral"],
};
const KIND: Record<string, string> = { initial: "Первичная", daily: "Ежедневная", manual: "Ручная" };
const ACTIVITY: Record<UserActivity, [string, "neutral" | "ok" | "warn" | "error" | "accent"]> = {
  online: ["В сети", "ok"], today: ["Сегодня", "accent"], inactive: ["Давно не заходил", "neutral"], never: ["Не входил", "neutral"], disabled: ["Отключён", "error"],
};
const ACTION: Record<string, string> = {
  "auth.login": "Вход", "auth.login_failed": "Неудачный вход", "auth.logout": "Выход",
  "user.created": "Создан пользователь", "user.password_reset": "Сброс пароля", "user.active_changed": "Доступ включён / отключён", "user.email_changed": "Изменён логин",
  "user.deleted": "Удалён пользователь", "organization.renamed": "Переименован личный кабинет", "organization.viewed": "Суперадминистратор открыл личный кабинет (просмотр)", "organization.created": "Создана организация",
  "membership.added": "Добавлен в организацию", "membership.access_changed": "Изменены доступы участника", "membership.role_changed": "Изменены права", "membership.removed": "Удалён из организации",
  "seller_account.created": "Подключён магазин", "seller_account.token_replaced": "Заменён ключ", "seller_account.disconnected": "Магазин отключён",
  "sync.started": "Запущена загрузка", "sync.retried": "Повтор загрузки", "org_settings.updated": "Изменена учётная политика", "costs.imported": "Загружена себестоимость",
  "manual_entry.created": "Добавлен расход", "manual_entry.updated": "Изменён расход", "manual_entry.deleted": "Удалён расход",
  "calculation.created": "Создан расчёт", "calculation.updated": "Изменён расчёт", "calculation.deleted": "Удалён расчёт", "calculation.reordered": "Изменён порядок расчётов",
  "report_filter.created": "Создан фильтр отчёта", "report_filter.updated": "Изменён фильтр отчёта", "report_filter.deleted": "Удалён фильтр отчёта",
};
const HIDE = new Set(["user_id", "account_id", "job_id"]);

function Pager({ total, offset, onChange }: { total: number; offset: number; onChange: (o: number) => void }) {
  if (total <= PAGE) return null;
  return (
    <div className="pager">
      <span className="muted small">{offset + 1}–{Math.min(offset + PAGE, total)} из {total}</span>
      <Button className="sm" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - PAGE))}>Назад</Button>
      <Button className="sm" disabled={offset + PAGE >= total} onClick={() => onChange(offset + PAGE)}>Вперёд</Button>
    </div>
  );
}

function Uploads() {
  const [status, setStatus] = useState(""); const [org, setOrg] = useState(""); const [offset, setOffset] = useState(0);
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const q = useAsync(() => api.get<LogUploads>("/admin/logs/uploads", { status: status || undefined, organization_id: org || undefined, limit: PAGE, offset }), [status, org, offset]);
  const sum = q.data?.summary ?? {};
  return (
    <>
      <div className="log-summary" aria-label="Сводка по загрузкам">
        {(Object.keys(JOB) as SyncJob["status"][]).map((s) => <button key={s} type="button" className={`sum-chip ${status === s ? "on" : ""}`} onClick={() => { setStatus(status === s ? "" : s); setOffset(0); }}><b>{sum[s] ?? 0}</b> {JOB[s][0]}</button>)}
      </div>
      <div className="log-filters">
        <select aria-label="Организация" value={org} onChange={(e) => { setOrg(e.target.value); setOffset(0); }}><option value="">Все организации</option>{orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
        <Button onClick={q.reload}>Обновить</Button>
      </div>
      {q.loading && !q.data && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      {q.data && q.data.items.length === 0 && <EmptyState title="Загрузок нет" hint="Измените фильтры или дождитесь первой загрузки." />}
      {q.data && q.data.items.length > 0 && (
        <div className="table-wrap"><table className="plain" aria-label="Загрузки данных"><thead><tr><th>Создано</th><th>Организация / магазин</th><th>Вид</th><th>Период</th><th>Статус</th><th>Записей</th><th>Сообщение</th></tr></thead><tbody>
          {q.data.items.map((j) => (
            <tr key={j.id}>
              <td className="nowrap">{formatDateTime(j.created_at)}</td>
              <td><b>{j.organization_name}</b><div className="muted small">{j.account_name} · {j.marketplace === "ozon" ? "Ozon" : "Wildberries"}</div></td>
              <td>{KIND[j.kind] ?? j.kind}{j.mode && <div className="muted small">{j.mode === "premium" ? "Premium" : "Базовый"}</div>}</td>
              <td className="nowrap">{j.period_from} — {j.period_to}</td>
              <td><Badge tone={JOB[j.status][1]}>{JOB[j.status][0]}</Badge></td>
              <td className="nowrap">{j.records_saved} / {j.records_fetched}</td>
              <td className="small">{j.error_message}</td>
            </tr>
          ))}
        </tbody></table></div>
      )}
      {q.data && <Pager total={q.data.total} offset={offset} onChange={setOffset} />}
    </>
  );
}

function Users() {
  const q = useAsync(() => api.get<LogUser[]>("/admin/logs/users"), []);
  return (
    <>
      <div className="log-filters"><Button onClick={q.reload}>Обновить</Button><span className="muted small">«В сети» — активность за последние 5 минут</span></div>
      {q.loading && !q.data && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      {q.data && (
        <div className="table-wrap"><table className="plain" aria-label="Активность пользователей"><thead><tr><th>Пользователь</th><th>Организации и права</th><th>Статус</th><th>Последняя активность</th><th>Последний вход</th><th>Сессии</th><th>Неудачные входы за 24 ч</th></tr></thead><tbody>
          {q.data.map((u) => (
            <tr key={u.id}>
              <td><b>{u.email}</b>{u.full_name && <div className="muted small">{u.full_name}</div>}</td>
              <td className="small">{u.memberships.length ? u.memberships.map((m) => <div key={m.organization_name}>{m.organization_name} · {ROLE_LABEL[m.role]}</div>) : <span className="muted">—</span>}</td>
              <td><Badge tone={ACTIVITY[u.status][1]}>{ACTIVITY[u.status][0]}</Badge></td>
              <td className="nowrap">{u.last_seen_at ? formatDateTime(u.last_seen_at) : "—"}</td>
              <td className="nowrap">{u.last_login_at ? formatDateTime(u.last_login_at) : "—"}</td>
              <td>{u.active_sessions}</td>
              <td className={u.failed_logins_24h > 0 ? "warn-text" : ""}>{u.failed_logins_24h || "—"}</td>
            </tr>
          ))}
        </tbody></table></div>
      )}
    </>
  );
}

function Events() {
  const [action, setAction] = useState(""); const [offset, setOffset] = useState(0);
  const q = useAsync(() => api.get<LogEvents>("/admin/logs/events", { action: action || undefined, limit: PAGE, offset }), [action, offset]);
  const groups = [["", "Все действия"], ["auth", "Входы и выходы"], ["user", "Пользователи"], ["membership", "Права доступа"], ["seller_account", "Магазины и ключи"], ["sync", "Загрузки"], ["calculation", "Расчёты"], ["report_filter", "Фильтры отчётов"]];
  return (
    <>
      <div className="log-filters">
        <select aria-label="Тип действия" value={action} onChange={(e) => { setAction(e.target.value); setOffset(0); }}>{groups.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select>
        <Button onClick={q.reload}>Обновить</Button>
      </div>
      {q.loading && !q.data && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      {q.data && q.data.items.length === 0 && <EmptyState title="Событий нет" />}
      {q.data && q.data.items.length > 0 && (
        <div className="table-wrap"><table className="plain" aria-label="Журнал действий"><thead><tr><th>Когда</th><th>Действие</th><th>Кто</th><th>Организация</th><th>IP</th><th>Подробности</th></tr></thead><tbody>
          {q.data.items.map((e) => (
            <tr key={e.id}>
              <td className="nowrap">{formatDateTime(e.created_at)}</td>
              <td>{ACTION[e.action] ?? e.action}{ACTION[e.action] && <div className="muted small">{e.action}</div>}</td>
              <td>{e.actor_email ?? <span className="muted">—</span>}</td>
              <td>{e.organization_name ?? <span className="muted">—</span>}</td>
              <td className="nowrap small">{e.ip ?? "—"}</td>
              <td className="small">{Object.entries(e.details).filter(([k]) => !HIDE.has(k)).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
            </tr>
          ))}
        </tbody></table></div>
      )}
      {q.data && <Pager total={q.data.total} offset={offset} onChange={setOffset} />}
    </>
  );
}

/** Логи: только администратор платформы. Статус загрузок данных, активность пользователей и журнал действий. */
export default function LogsPage() {
  const [tab, setTab] = useState<"uploads" | "users" | "events">("uploads");
  const tabs: [typeof tab, string][] = [["uploads", "Загрузки данных"], ["users", "Активность пользователей"], ["events", "Журнал действий"]];
  return (
    <>
      <PageHeader title="Логи" subtitle="Состояние загрузок данных и активность пользователей по всем организациям" />
      <div className="tabs" role="tablist" aria-label="Разделы логов">
        {tabs.map(([id, t]) => <button key={id} role="tab" aria-selected={tab === id} className={tab === id ? "active" : ""} onClick={() => setTab(id)}>{t}</button>)}
      </div>
      <Card>{tab === "uploads" ? <Uploads /> : tab === "users" ? <Users /> : <Events />}</Card>
    </>
  );
}
