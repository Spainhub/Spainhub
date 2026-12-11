import { Link } from "react-router-dom";
import type { SellerAccount } from "../api/types";
import { Notice } from "./ui";

const STALE_MS = 48 * 3600 * 1000;
const fmt = (iso: string) => new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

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
export default function DataStatus({ accounts, selected, marketplace }: { accounts: SellerAccount[]; selected?: string[]; marketplace?: string }) {
  const scope = accounts.filter((a) => a.status !== "disconnected" && (!marketplace || a.marketplace === marketplace) && (!selected?.length || selected.includes(a.id)));
  if (!scope.length) return null;
  const bad = scope.map((a) => ({ a, issues: issuesOf(a) })).filter((x) => x.issues.length);
  if (!bad.length) {
    const last = scope.map((a) => a.last_sync_at).filter((x): x is string => !!x).sort()[0];
    return last ? <p className="muted small data-status" data-testid="data-status">Данные актуальны: {scope.length > 1 ? "самое раннее обновление магазинов" : "обновлено"} {fmt(last)}</p> : null;
  }
  return (
    <Notice kind="warn">
      <b>Отчёт может быть неполным:</b>
      <ul className="data-issues">{bad.map(({ a, issues }) => <li key={a.id}><b>{a.name}</b> — {issues.join("; ")}</li>)}</ul>
      <Link to="/connections">Проверить загрузку</Link>
    </Notice>
  );
}
