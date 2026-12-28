import { useState } from "react";
import { api, ApiError } from "../../api/client";
import type { Organization } from "../../api/types";
import { Button, Card, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";

interface Status { enabled: boolean; configured: boolean; model: string; calls_24h: number; last_call: string | null; last_error: string | null }
interface Suggestion { line_code: string; class_code: string; reason: string; name: string | null; amount: string; lines: number }
interface Suggest { suggestions: Suggestion[]; unmapped: number }
interface Preview { classes: { class_code: string; title: string; currency: string; before: { amount: string }; after: { amount: string }; delta: string; changed: boolean }[]; moved_total: number; totals_equal: boolean }

/** ИИ-помощник (DeepSeek): только предлагает. Привязку применяет суперадмин: предложения → «Что изменится» → «Применить». */
export default function AiTab() {
  const st = useAsync(() => api.get<Status>("/admin/ai/status"), []);
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const [org, setOrg] = useState("");
  const [res, setRes] = useState<Suggest | null>(null);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const [prev, setPrev] = useState<Preview | null>(null);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<void>) => { setBusy(true); setMsg(null); try { await fn(); } catch (e) { setMsg({ kind: "error", text: e instanceof ApiError ? e.message : "Не удалось выполнить" }); } setBusy(false); st.reload(); };
  const chosen = (res?.suggestions ?? []).filter((s) => pick[s.line_code]).map((s) => ({ line_code: s.line_code, class_code: s.class_code }));
  const q = org ? { org_id: org } : undefined;

  return (
    <Card title="ИИ-помощник">
      {st.loading && !st.data && <Spinner />}
      {st.data && (
        <p className="muted small">
          {st.data.enabled && st.data.configured ? <>Включён · модель {st.data.model} · обращений за сутки: {st.data.calls_24h}{st.data.last_error && <> · последняя ошибка: {st.data.last_error}</>}</> :
            "Выключен: на сервере задайте AI_ENABLED=true и DEEPSEEK_API_KEY. В запросы уходят только суммы и названия статей — без ключей, логинов и названий магазинов."}
        </p>
      )}
      {st.data?.enabled && st.data.configured && (
        <>
          <h3>Статьи для строк начислений Ozon</h3>
          <div className="row-gap">
            <select aria-label="Организация" value={org} onChange={(e) => setOrg(e.target.value)}>
              <option value="">Все организации</option>{orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            <Button disabled={busy} onClick={() => run(async () => { setPrev(null); const r = await api.post<Suggest>("/admin/ai/accruals/suggest-mapping", undefined, q); setRes(r); setPick(Object.fromEntries(r.suggestions.map((s) => [s.line_code, true]))); })}>
              {busy ? "Думаю…" : "Предложить статьи"}</Button>
          </div>
          {res && res.suggestions.length === 0 && <Notice kind="info">{res.unmapped === 0 ? "Все строки уже привязаны." : "ИИ не уверен ни в одной строке — привяжите вручную."}</Notice>}
          {res && res.suggestions.length > 0 && (
            <div className="table-wrap"><table className="plain" aria-label="Предложения ИИ">
              <thead><tr><th /><th>Строка</th><th>Статья</th><th>Почему</th><th className="num">Сумма</th></tr></thead>
              <tbody>{res.suggestions.map((s) => (
                <tr key={s.line_code}><td><input type="checkbox" aria-label={`Принять ${s.line_code}`} checked={!!pick[s.line_code]} onChange={() => { setPick({ ...pick, [s.line_code]: !pick[s.line_code] }); setPrev(null); }} /></td>
                  <td>{s.name ?? s.line_code} <span className="muted small">{s.line_code}</span></td><td><code>{s.class_code}</code></td><td className="small">{s.reason}</td><td className="num">{s.amount}</td></tr>))}</tbody>
            </table></div>
          )}
          {res && res.suggestions.length > 0 && (
            <div className="row-gap">
              <Button disabled={busy || chosen.length === 0} onClick={() => run(async () => setPrev(await api.post<Preview>("/admin/accruals/mapping/preview", chosen, q)))}>Что изменится</Button>
              <Button variant="primary" disabled={busy || !prev} onClick={() => run(async () => { await api.put("/admin/accruals/mapping", chosen); setMsg({ kind: "ok", text: `Привязано строк: ${chosen.length}` }); setRes(null); setPrev(null); })}>Применить выбранное</Button>
            </div>
          )}
          {prev && (
            <div className="table-wrap"><table className="plain" aria-label="Что изменится от привязки">
              <thead><tr><th>Статья</th><th className="num">Было</th><th className="num">Станет</th></tr></thead>
              <tbody>{prev.classes.filter((c) => c.changed).map((c) => <tr key={c.class_code + c.currency}><td>{c.title}</td><td className="num">{c.before.amount}</td><td className="num">{c.after.amount}</td></tr>)}</tbody>
            </table></div>
          )}
        </>
      )}
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
    </Card>
  );
}
