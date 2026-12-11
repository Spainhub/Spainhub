import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { Marketplace, NormalizationSummary, SellerAccount, SyncJob } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Modal, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatDateTime } from "../../utils/format";

const JOB_LABEL: Record<SyncJob["status"], [string, "neutral" | "ok" | "warn" | "error" | "accent"]> = {
  queued: ["В очереди", "neutral"], running: ["Выполняется", "accent"], succeeded: ["Готово", "ok"],
  failed: ["Ошибка", "error"], partial: ["Частично", "warn"], cancelled: ["Отменено", "neutral"],
};
const ACC_LABEL: Record<SellerAccount["status"], [string, "ok" | "error" | "neutral"]> = {
  active: ["Подключён", "ok"], auth_error: ["Нужен новый токен", "error"], disconnected: ["Отключён", "neutral"],
};

const MP_TITLE: Record<Marketplace, string> = { wildberries: "Wildberries", ozon: "Ozon" };

/** Режим загрузки Ozon, который видит пользователь: чем сейчас копятся данные. */
function ozonModeLabel(acc: SellerAccount): string | null {
  if (acc.marketplace !== "ozon") return null;
  if (acc.ozon_mode === "premium") return "Premium: данные по дням + отчёты по месяцам";
  if (acc.ozon_mode === "base") return "Базовый: данные по месяцам (отчёт за месяц появляется не позднее 10-го числа следующего)";
  return "Определится при первой загрузке";
}

function AddAccount({ orgId, onDone, marketplace, setMarketplace }: { orgId: string; onDone: () => void; marketplace: Marketplace; setMarketplace: (m: Marketplace) => void }) {
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [clientId, setClientId] = useState("");
  const [entity, setEntity] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ozon = marketplace === "ozon";
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api.post(`/orgs/${orgId}/seller-accounts`, { marketplace, name: name.trim(), token: token.trim(), client_id: ozon ? clientId.trim() : undefined, legal_entity: entity.trim() || undefined });
      setName(""); setEntity(""); setToken(""); setClientId(""); onDone();
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось добавить"); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="form-grid" aria-label="Добавить магазин">
      <div className="segmented" role="radiogroup" aria-label="Маркетплейс">
        {(["wildberries", "ozon"] as Marketplace[]).map((m) => (
          <button key={m} type="button" role="radio" aria-checked={marketplace === m} className={marketplace === m ? "active" : ""} onClick={() => setMarketplace(m)}>{MP_TITLE[m]}</button>
        ))}
      </div>
      <Field label="Название магазина" hint="Для вас, например «Основной магазин»"><input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} autoFocus /></Field>
      <Field label="Юрлицо / ИП" hint="Необязательно: по нему отчёты можно фильтровать, если у вас несколько юрлиц"><input value={entity} onChange={(e) => setEntity(e.target.value)} maxLength={200} aria-label="Юрлицо" /></Field>
      {ozon && <Field label="Client-Id Ozon" hint="Числовой идентификатор из раздела API ключей личного кабинета Ozon"><input inputMode="numeric" value={clientId} onChange={(e) => setClientId(e.target.value)} required maxLength={64} pattern="[0-9A-Za-z_\-]+" /></Field>}
      <Field label={ozon ? "Api-Key Ozon" : "API-токен Wildberries"} hint={ozon ? "Ключ с доступом к финансовым отчётам. После сохранения он не показывается и хранится в зашифрованном виде." : "Токен категории «Финансы». После сохранения он не показывается и хранится в зашифрованном виде."}>
        <input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} required minLength={10} />
      </Field>
      {err && <Notice kind="error">{err}</Notice>}
      <p className="muted small autoimport">После добавления ключа данные за последние 3 месяца загрузятся автоматически, дальше обновление идёт каждый день.</p>
      <div className="form-actions"><Button type="submit" variant="primary" disabled={busy}>{busy ? "Проверяем ключ…" : "Подключить магазин"}</Button></div>
    </form>
  );
}

function TokenHelp({ marketplace = "wildberries" }: { marketplace?: Marketplace }) {
  if (marketplace === "ozon") {
    return (
      <>
        <ol className="steps">
          <li>В личном кабинете Ozon Seller откройте раздел API-ключей и создайте ключ.</li>
          <li>Скопируйте <b>Client-Id</b> и <b>Api-Key</b> и вставьте их в форму.</li>
          <li>Сначала загружаются последние 3 полных месяца (отчёт о реализации по месяцам, доступен на базовом тарифе).</li>
          <li>Если у вас подписка <b>Premium Plus или Premium Pro</b>, дополнительно подтягиваются данные по дням (до 90 дней). Режим определяется автоматически — ничего настраивать не нужно.</li>
        </ol>
        <p className="muted small">Логистика, хранение и реклама Ozon в этом отчёте не содержатся — в сводке они помечены «нет данных».</p>
      </>
    );
  }
  return (
    <>
      <p className="help-lead"><b>Как создать токен в Wildberries</b></p>
      <ol className="steps">
        <li>Откройте <b>Настройки → Доступ к API (API-интеграции) → Создать токен</b>.</li>
        <li>Выберите <b>«Для ручной интеграции»</b>.</li>
        <li>Тип: <b>«Персональный токен»</b> (рекомендуется для WINSCOMS).</li>
        <li>Название: например, <b>WINSCOMS</b>.</li>
        <li>Категории: <b>Статистика, Финансы, Аналитика, Цены и скидки, Поставки, Контент</b> (и «Маркетплейс», если нужно).</li>
        <li>Доступ: <b>«Только чтение»</b>.</li>
        <li>Нажмите <b>«Создать»</b>, скопируйте ключ и вставьте его в поле слева.</li>
      </ol>
      <p className="small">Используйте персональный токен «Только чтение»: он даёт доступ ко всем данным (продажи, возвраты, логистика, реклама) без риска случайных изменений.</p>
      <details className="help-more">
        <summary>Дополнительно: отзывы и реклама</summary>
        <p className="small muted">Для автоматических ответов на отзывы и автобиддера нужны отдельные токены с соответствующими категориями доступа — этот токен для них не используется.</p>
      </details>
    </>
  );
}

const plural = (n: number, one: string, few: string, many: string) => { const m = n % 100, d = n % 10; return m >= 11 && m <= 14 ? many : d === 1 ? one : d >= 2 && d <= 4 ? few : many; };

/** Уведомление о загрузке: сколько строк не распознано. Строки сохранены и участвуют в формулах как есть. */
function AttentionNote({ n }: { n: number }) {
  return (
    <p className="attention-note" role="status">
      <span aria-hidden>⚠</span>
      {n} {plural(n, "строка", "строки", "строк")} {plural(n, "требует", "требуют", "требуют")} внимания: неизвестный тип операции или неподтверждённая запись. Формулы учитывают такие строки как есть, поэтому проверьте расчёты.
    </p>
  );
}

function Account({ orgId, acc, canManage, reload }: { orgId: string; acc: SellerAccount; canManage: boolean; reload: () => void }) {
  const base = `/orgs/${orgId}/seller-accounts/${acc.id}`;
  const jobs = useAsync(() => api.get<SyncJob[]>(`${base}/sync-jobs`), [base]);
  const summary = useAsync(() => api.get<NormalizationSummary>(`${base}/normalization`), [base]);
  const [msg, setMsg] = useState<{ kind: "ok" | "error" | "info"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [newToken, setNewToken] = useState<string | null>(null);
  const [newClientId, setNewClientId] = useState(acc.client_id ?? "");
  const active = (jobs.data ?? []).some((j) => j.status === "queued" || j.status === "running");

  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => { jobs.reload(); summary.reload(); }, 10000);
    return () => clearInterval(t);
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps

  async function act(fn: () => Promise<void>) {
    setBusy(true); setMsg(null);
    try { await fn(); } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Ошибка" }); } finally { setBusy(false); }
  }
  const [label, tone] = ACC_LABEL[acc.status];

  return (
    <Card title={<>{acc.name} <Badge tone="neutral">{MP_TITLE[acc.marketplace] ?? acc.marketplace}</Badge> <Badge tone={tone}>{label}</Badge></>} className="account">
      <dl className="meta">
        <div><dt>Маркетплейс</dt><dd>{MP_TITLE[acc.marketplace] ?? acc.marketplace}</dd></div>
        <div><dt>Юрлицо</dt><dd>{canManage
          ? <input className="inline-edit" aria-label={`Юрлицо магазина ${acc.name}`} defaultValue={acc.legal_entity ?? ""} maxLength={200} placeholder="не указано"
              onBlur={(e) => { const v = e.target.value.trim(); if (v !== (acc.legal_entity ?? "")) act(async () => { await api.patch(base, { legal_entity: v }); reload(); }); }} />
          : (acc.legal_entity ?? "—")}</dd></div>
        {acc.client_id && <div><dt>Client-Id</dt><dd>{acc.client_id}</dd></div>}
        <div><dt>{acc.marketplace === "ozon" ? "Api-Key" : "Токен"}</dt><dd>•••• {acc.token_hint ?? ""}</dd></div>
        <div><dt>Проверен</dt><dd>{formatDateTime(acc.last_validated_at)}</dd></div>
        <div><dt>Последняя успешная загрузка</dt><dd>{formatDateTime(acc.last_sync_at)}</dd></div>
        {acc.marketplace === "ozon" && <div className="meta-wide"><dt>Режим загрузки</dt><dd data-testid="ozon-mode">{ozonModeLabel(acc)}</dd></div>}
      </dl>
      {jobs.data && jobs.data[0] && jobs.data[0].status !== "succeeded" && jobs.data[0].error_message && (
        <Notice kind={jobs.data[0].status === "failed" ? "error" : "warn"}>Последняя загрузка: {jobs.data[0].error_message}</Notice>
      )}
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      {summary.data && summary.data.needs_attention > 0 && <AttentionNote n={summary.data.needs_attention} />}
      {canManage && (
        <>
          <div className="actions">
            <Button variant="primary" disabled={busy || acc.status !== "active" || active} onClick={() => act(async () => { await api.post(`${base}/sync`, acc.marketplace === "ozon" ? {} : { months: 3 }); setMsg({ kind: "info", text: acc.marketplace === "ozon" ? "Загрузка запущена: последние 3 полных месяца, затем данные по дням (если доступен Premium). Дальше данные обновляются автоматически каждый день." : "Загрузка запущена: последние 3 месяца. Лимит Wildberries — 1 запрос в минуту, это займёт время." }); jobs.reload(); })}>Загрузить за 3 месяца</Button>
            <Button disabled={busy} onClick={() => act(async () => { const r = await api.post<{ valid: boolean; message: string }>(`${base}/validate`); setMsg({ kind: r.valid ? "ok" : "error", text: r.message }); reload(); })}>Проверить подключение</Button>
          </div>
        </>
      )}
      {newToken !== null && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); act(async () => { await api.put(`${base}/token`, { token: newToken.trim(), client_id: acc.marketplace === "ozon" ? newClientId.trim() || undefined : undefined }); setNewToken(null); setMsg({ kind: "ok", text: "Ключ проверен и заменён." }); reload(); }); }}>
          {acc.marketplace === "ozon" && <Field label="Client-Id Ozon"><input inputMode="numeric" value={newClientId} onChange={(e) => setNewClientId(e.target.value)} required maxLength={64} pattern="[0-9A-Za-z_\-]+" /></Field>}
          <Field label={acc.marketplace === "ozon" ? "Новый Api-Key" : "Новый токен"}><input type="password" autoComplete="off" value={newToken} onChange={(e) => setNewToken(e.target.value)} required minLength={10} /></Field>
          <div className="form-actions"><Button type="button" onClick={() => setNewToken(null)}>Отмена</Button><Button type="submit" variant="primary" disabled={busy}>Проверить и сохранить</Button></div>
        </form>
      )}
      {canManage && (
        <div className="account-foot">
          <Button variant="ghost" disabled={busy} onClick={() => setNewToken("")}>Заменить ключ</Button>
          <Button variant="ghost" className="danger-text" disabled={busy} onClick={() => { if (window.confirm(`Отключить «${acc.name}»? Ключ будет удалён, загрузка остановлена. Уже загруженные данные сохранятся.`)) act(async () => { await api.del(base); reload(); }); }}>Отключить</Button>
        </div>
      )}
      <h3>История загрузок</h3>
      {jobs.loading && !jobs.data && <Spinner />}
      {jobs.error && <ErrorState message={jobs.error} onRetry={jobs.reload} />}
      {jobs.data && jobs.data.length === 0 && <p className="muted">Загрузок ещё не было.</p>}
      {jobs.data && jobs.data.length > 0 && (
        <div className="table-wrap">
          <table className="plain">
            <thead><tr><th>Создано</th><th>Период</th><th>Статус</th><th className="num">Записей</th><th>Сообщение</th><th /></tr></thead>
            <tbody>
              {jobs.data.slice(0, 10).map((j) => {
                const [t, bt] = JOB_LABEL[j.status];
                return (
                  <tr key={j.id}>
                    <td className="nowrap">{formatDateTime(j.created_at)}</td><td className="nowrap">{j.period_from} — {j.period_to}</td>
                    <td><Badge tone={bt}>{t}</Badge></td>
                    <td className="num">{j.records_saved} / {j.records_fetched}</td>
                    <td className="small">{j.error_message ?? (j.status === "succeeded" ? "Все страницы получены" : "")}</td>
                    <td>{canManage && (j.status === "failed" || j.status === "partial") && <Button className="sm" disabled={busy} onClick={() => act(async () => { await api.post(`${base}/sync-jobs/${j.id}/retry`); jobs.reload(); })}>Повторить</Button>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {jobs.data && jobs.data.length > 10 && <p className="log-note">Показаны последние 10 записей из {jobs.data.length}.</p>}
    </Card>
  );
}

export default function ConnectionsPage() {
  const { orgId, isOrgAdmin } = useAuth();
  const org = orgId!;
  const list = useAsync(() => api.get<SellerAccount[]>(`/orgs/${org}/seller-accounts`), [org]);
  const [adding, setAdding] = useState(false);
  const [mp, setMp] = useState<Marketplace>("wildberries");
  const empty = list.data?.length === 0;
  return (
    <>
      <PageHeader title="Подключения" subtitle="Магазины на маркетплейсах, из которых загружаются финансовые отчёты. Все магазины организации видны в одном дашборде"
        actions={isOrgAdmin && !empty && list.data ? <Button variant="primary" onClick={() => setAdding(true)}>+ Добавить магазин</Button> : undefined} />
      {list.loading && !list.data && <Spinner />}
      {list.error && <ErrorState message={list.error} onRetry={list.reload} />}
      {empty && isOrgAdmin && (
        <div className="hero">
          <Card title="Подключите магазин">
            <p className="muted">Подключите Wildberries и/или Ozon: мы будем ежедневно загружать финансовые отчёты и считать по ним P&amp;L и сводку по всем магазинам. Ключ нужен только для чтения финансовых данных.</p>
            <div className="hero-grid"><AddAccount orgId={org} onDone={list.reload} marketplace={mp} setMarketplace={setMp} /><div><h3>Где взять ключи ({MP_TITLE[mp]})</h3><TokenHelp marketplace={mp} /></div></div>
          </Card>
        </div>
      )}
      {empty && !isOrgAdmin && <EmptyState title="Аккаунтов пока нет" hint="Подключить магазин может администратор организации." />}
      {list.data?.map((a) => <Account key={a.id} orgId={org} acc={a} canManage={isOrgAdmin} reload={list.reload} />)}
      {adding && (
        <Modal title="Добавить магазин" onClose={() => setAdding(false)}>
          <AddAccount orgId={org} onDone={() => { setAdding(false); list.reload(); }} marketplace={mp} setMarketplace={setMp} />
          <h3>Где взять ключи ({MP_TITLE[mp]})</h3><TokenHelp marketplace={mp} />
        </Modal>
      )}
    </>
  );
}
