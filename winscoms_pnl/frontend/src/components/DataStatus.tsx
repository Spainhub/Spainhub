import { useState } from "react";
import { Link } from "react-router-dom";
import type { SellerAccount } from "../api/types";

const STALE_MS = 48 * 3600 * 1000;
const fmt = (iso: string) => new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export interface CogsCoverage { units_total: number; units_costed: number; share: number | null; missing_products: number; missing: { marketplace: string; nm_id: number | null; vendor_code: string | null; units: number }[] }
export interface Coverage { days_in_period: number; accounts: Record<string, { first_date: string; last_date: string; days_with_data: number }> }
const LAG_DAYS = 7;                                                  // отчёты маркетплейсов приходят с задержкой — меньшее отставание не считается проблемой
const ruDate = (iso: string) => iso.split("-").reverse().join(".").slice(0, 5);

/** Покрытие периода данными: данные магазина заканчиваются раньше конца периода или за период их нет совсем. */
export function coverageIssue(a: SellerAccount, cov: Coverage | null | undefined, to: string | undefined, today = new Date().toISOString().slice(0, 10)): string | null {
  if (!cov || !to) return null;
  const c = cov.accounts[a.id];
  if (!c) return a.last_sync_at ? "за выбранный период данных нет" : null;                 // «ещё не загружались» уже сообщается отдельно
  if (c.days_with_data === 0) return `за выбранный период данных нет (данные есть с ${ruDate(c.first_date)} по ${ruDate(c.last_date)})`;
  const end = to < today ? to : today;
  const lag = (Date.parse(end) - Date.parse(c.last_date)) / 86400_000;
  return lag > LAG_DAYS ? `данные только до ${ruDate(c.last_date)} — период после этой даты не заполнен` : null;
}

/** Проблемы с данными магазина, которые влияют на достоверность цифр: ключ, ошибка последней загрузки, давность обновления. */
export function issuesOf(a: SellerAccount, now = Date.now()): string[] {
  const out: string[] = [];
  if (a.status === "auth_error") out.push("ключ недействителен — данные не обновляются");
  const j = a.last_job;
  if (j && (j.status === "failed" || j.status === "partial")) out.push(`последняя загрузка ${j.status === "failed" ? "завершилась ошибкой" : "прошла частично"}${j.error_message ? `: ${j.error_message}` : ""}`);
  if (!a.last_sync_at) out.push("данные ещё не загружались");
  else if (now - new Date(a.last_sync_at).getTime() > STALE_MS) out.push(`не обновлялись с ${fmt(a.last_sync_at)}`);
  return out;
}

/** Полнота данных рядом с цифрами: пользователь видит, по каким магазинам отчёт может быть неполным. */
export default function DataStatus({ accounts, selected, marketplace, coverage, periodTo, cogs }: { accounts: SellerAccount[]; selected?: string[]; marketplace?: string; coverage?: Coverage | null; periodTo?: string; cogs?: CogsCoverage | null }) {
  const scope = accounts.filter((a) => a.status !== "disconnected" && (!marketplace || a.marketplace === marketplace) && (!selected?.length || selected.includes(a.id)));
  if (!scope.length) return null;
  const bad = scope.map((a) => ({ a, issues: [...issuesOf(a), ...[coverageIssue(a, coverage, periodTo)].filter((x): x is string => !!x)] })).filter((x) => x.issues.length);
  const cogsNote = cogs && cogs.share !== null && cogs.share < 1
    ? `Себестоимость задана для ${Math.floor(cogs.share * 100)}% проданных единиц (товаров без неё: ${cogs.missing_products}${cogs.missing[0] ? `, например ${cogs.missing.slice(0, 3).map((m) => m.vendor_code ?? m.nm_id).join(", ")}` : ""}) — прибыль завышена.`
    : null;
  if (!bad.length && !cogsNote) {
    const last = scope.map((a) => a.last_sync_at).filter((x): x is string => !!x).sort()[0];
    return last ? <p className="muted small data-status" data-testid="data-status">Данные актуальны: {scope.length > 1 ? "самое раннее обновление магазинов" : "обновлено"} {fmt(last)}</p> : null;
  }
  const count = bad.length + (cogsNote ? 1 : 0);
  const sig = `${bad.map((x) => x.a.id + x.issues.join()).join("|")}${cogsNote ?? ""}`;
  return <Collapsed count={count} sig={sig}>
    <ul className="data-issues">
      {bad.map(({ a, issues }) => <li key={a.id}><b>{a.name}</b> — {issues.join("; ")}</li>)}
      {cogsNote && <li>{cogsNote} <Link to="/costs">Задать себестоимость</Link></li>}
    </ul>
    {bad.length > 0 && <Link to="/connections">Проверить загрузку</Link>}
  </Collapsed>;
}

const KEY = "winscoms.data-status";
const read = (): { open: boolean; hidden: string } => { try { return { open: false, hidden: "", ...JSON.parse(localStorage.getItem(KEY) ?? "{}") }; } catch { return { open: false, hidden: "" }; } };
const write = (v: { open: boolean; hidden: string }) => { try { localStorage.setItem(KEY, JSON.stringify(v)); } catch { /* хранилище недоступно — состояние только на время страницы */ } };

/** Предупреждение, которое не закрывает дашборд: по умолчанию одна тонкая строка, детали раскрываются, а скрытое возвращается значком. Новые замечания снова показываются. */
function Collapsed({ count, sig, children }: { count: number; sig: string; children: React.ReactNode }) {
  const [st, setSt] = useState(read);
  const upd = (p: Partial<typeof st>) => setSt((v) => { const n = { ...v, ...p }; write(n); return n; });
  if (st.hidden === sig) return <button type="button" className="notice-chip" onClick={() => upd({ hidden: "" })} title="Показать замечания к данным">⚠ Замечания к данным: {count}</button>;
  return (
    <div className="notice notice-warn notice-slim" role="status">
      <div className="notice-bar">
        <button type="button" className="notice-toggle" aria-expanded={st.open} onClick={() => upd({ open: !st.open })}>
          <span aria-hidden>⚠</span> <b>Отчёт может быть неполным:</b> <span className="muted">замечаний — {count}</span> <span aria-hidden>{st.open ? "▴" : "▾"}</span>
        </button>
        <button type="button" className="notice-close" aria-label="Скрыть замечания" title="Скрыть, пока не появятся новые" onClick={() => upd({ hidden: sig })}>×</button>
      </div>
      {st.open && <div className="notice-body">{children}</div>}
    </div>
  );
}
