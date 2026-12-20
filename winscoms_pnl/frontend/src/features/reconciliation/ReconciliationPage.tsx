import { Fragment, useState } from "react";
import { api, ApiError } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import { Button, Card, EmptyState, ErrorState, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";

interface Item { code: string; title: string; marketplace: number | string; ours: number | string; diff: number | string; status: "ok" | "diff"; pct?: number | null; hint?: string | null }
interface Info { code: string; title: string; value: string | number; text: boolean }
interface Lst { code: string; title: string; rows: { name: string; value: number | string }[] }
interface WbReport { account: string; report_id: string; date_from: string; date_to: string; rows_loaded: number; payout: number | string; status: "ok" | "diff" | "missing"; items: Item[]; info: Info[]; lists: Lst[]; diff_total: number | string; account_id: string }
interface Ozon { account: string; date_from: string; date_to: string; accrued: number | string; info: Info[]; lists: Lst[]; items: Item[]; status: "ok" | "diff"; computed_accrued: number | string; self_check_diff: number | string }
interface Summary { wb_reports: number; wb_ok: number; wb_diff: number; wb_missing: number; wb_unmatched: number; ozon_windows: number; ozon_ok: number; ozon_diff: number; wb_diff_total: number | string }
interface Unmatched { account: string; report_id: string; rows: number; date_from: string; date_to: string }
interface Data { summary: Summary; unmatched: Unmatched[]; wildberries: WbReport[]; ozon: Ozon[]; fetched_at: string | null; note: string }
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
    <table className="data-table recon-table">
      <thead><tr><th>Показатель</th><th className="num">Маркетплейс, ₽</th><th className="num">У нас, ₽</th><th className="num">Разница, ₽</th><th className="num">%</th></tr></thead>
      <tbody>{items.map((i) => (
        <tr key={i.code} className={i.status === "diff" ? "row-warn" : undefined}>
          <td>{i.title}{i.status === "diff" && i.hint && <div className="muted small">{i.hint}</div>}</td>
          <td className="num">{money(i.marketplace)}</td><td className="num">{money(i.ours)}</td>
          <td className="num">{i.status === "diff" ? <b>⚠ {money(i.diff)}</b> : <span className="ok-mark" title="В пределах допуска 1 ₽">✓</span>}</td>
          <td className="num muted">{i.status === "diff" && i.pct != null ? `${i.pct.toFixed(1)}%` : ""}</td>
        </tr>
      ))}</tbody>
    </table>
  );
}

function Breakdown({ info, lists, caption }: { info: Info[]; lists: Lst[]; caption: string }) {
  if (!info.length && !lists.length) return null;
  return (
    <table className="data-table recon-table">
      <caption className="small muted">{caption}</caption>
      <tbody>
        {info.map((i) => <tr key={i.code}><td>{i.title}</td><td className="num">{i.text ? String(i.value) : money(i.value)}</td></tr>)}
        {lists.map((l) => <Fragment key={l.code}><tr><td colSpan={2}><b>{l.title}</b></td></tr>{l.rows.map((x, n) => <tr key={`${l.code}${n}`}><td className="indent">{x.name}</td><td className="num">{money(x.value)}</td></tr>)}</Fragment>)}
      </tbody>
    </table>
  );
}

const STATUS = { ok: { t: "Совпало", c: "ok" }, diff: { t: "Расхождение", c: "warn" }, missing: { t: "Не загружен", c: "error" } } as const;
function Status({ s }: { s: "ok" | "diff" | "missing" }) { return <span className={`badge badge-${STATUS[s].c}`}>{STATUS[s].t}</span>; }

/** Свёрнутая карточка: заголовок со статусом всегда виден, детали — по клику; отчёты с расхождением открыты сразу. */
function Fold({ title, status, open, children }: { title: string; status: "ok" | "diff" | "missing"; open: boolean; children: React.ReactNode }) {
  const [o, setO] = useState(open);
  return (
    <section className="card recon-fold">
      <button type="button" className="recon-head" aria-expanded={o} onClick={() => setO(!o)}><span>{title}</span><span><Status s={status} /> <span aria-hidden>{o ? "▴" : "▾"}</span></span></button>
      {o && <div className="recon-body">{children}</div>}
    </section>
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
  const [onlyDiff, setOnlyDiff] = useState(false);
  const [sel, setSel] = useState<string>("");                                  // "" — последний отчёт, "all" — все, иначе ключ отчёта
  const wbAll = (d?.wildberries ?? []).filter((r) => !onlyDiff || r.status !== "ok");
  const ozAll = (d?.ozon ?? []).filter((r) => !onlyDiff || r.status !== "ok");
  const options = [
    ...wbAll.map((r) => ({ key: `wb:${r.account_id}:${r.report_id}`, end: r.date_to, label: `WB · ${r.account} · отчёт ${r.report_id} · ${ru(r.date_from)}–${ru(r.date_to)}${r.status === "ok" ? "" : r.status === "diff" ? " · расхождение" : " · не загружен"}` })),
    ...ozAll.map((r) => ({ key: `oz:${r.account}:${r.date_from}`, end: r.date_to, label: `Ozon · ${r.account} · ${ru(r.date_from)}–${ru(r.date_to)}${r.status === "ok" ? "" : " · расхождение"}` })),
  ].sort((a, b) => (a.end < b.end ? 1 : a.end > b.end ? -1 : 0));
  const current = sel === "all" ? "all" : options.some((o) => o.key === sel) ? sel : options[0]?.key ?? "";     // по умолчанию — самый свежий отчёт
  const wb = wbAll.filter((r) => current === "all" || current === `wb:${r.account_id}:${r.report_id}`);
  const oz = ozAll.filter((r) => current === "all" || current === `oz:${r.account}:${r.date_from}`);
  const sm = d?.summary;
  return (
    <>
      <PageHeader title="Сверка с маркетплейсами" subtitle="Итоги самих маркетплейсов против наших расчётов. Расхождение значит, что данные загружены не полностью или классифицированы иначе."
        actions={isOrgAdmin ? <Button onClick={refresh} disabled={busy}>{busy ? "Загрузка…" : "Получить сводки"}</Button> : undefined} />
      <Card>
        <div className="filter-grid" role="group" aria-label="Параметры сверки">
          <Field label="С"><input type="date" aria-label="С" value={from} onChange={(e) => { setFrom(e.target.value); setSel(""); }} /></Field>
          <Field label="По"><input type="date" aria-label="По" value={to} onChange={(e) => { setTo(e.target.value); setSel(""); }} /></Field>
          <Field label="Отчёт">
            <select aria-label="Отчёт" value={current} onChange={(e) => setSel(e.target.value)} disabled={!options.length}>
              {options.length > 1 && <option value="all">Все отчёты ({options.length})</option>}
              {options.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
              {!options.length && <option value="">Нет отчётов за период</option>}
            </select>
          </Field>
        </div>
        <div className="filter-foot">
          <label className="check"><input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} /> Только с расхождениями</label>
          <details className="recon-help">
          <summary>Как читать сверку</summary>
          <ul className="small">
            <li><b>Wildberries</b>: для каждого еженедельного отчёта WB показывает итоги; мы суммируем загруженные строки того же отчёта и сравниваем. Допуск — 1 ₽ (округления WB).</li>
            <li><b>Ozon</b>: баланс показывает начисления, комиссии, услуги и выплаты за месяц. Он строится по начислениям, а наш отчёт — по реализации, поэтому небольшое расхождение на стыке месяцев — норма.</li>
            <li>«Не загружен» — сводка WB есть, а строк отчёта у нас нет: обновите данные магазина в «Подключениях».</li>
            <li>Сводки WB отдаёт не чаще раза в минуту на токен.</li>
          </ul>
          </details>
        </div>
      </Card>
      {err && <Notice kind="error">{err}</Notice>}
      {msgs.filter((m) => !m.ok).map((m, i) => <Notice key={i} kind="warn"><b>{m.account}</b>: {m.message}</Notice>)}
      {data.loading && <Spinner />}
      {data.error && <ErrorState message="Не удалось загрузить сверку" onRetry={data.reload} />}
      {empty && <EmptyState title="Сводок пока нет" hint={isOrgAdmin ? "Нажмите «Получить сводки»: WB отдаёт список отчётов не чаще раза в минуту." : "Попросите администратора получить сводки."} />}
      {sm && !empty && (
        <div className="recon-summary" aria-label="Итоги сверки">
          <div className="recon-tile"><span className="muted small">Отчёты WB</span><b>{sm.wb_reports}</b><span className="small">совпало {sm.wb_ok} · расхождений {sm.wb_diff} · не загружено {sm.wb_missing}</span></div>
          <div className="recon-tile"><span className="muted small">Сумма расхождений WB</span><b>{money(sm.wb_diff_total)} ₽</b><span className="small">по модулю, по строкам с расхождением</span></div>
          <div className="recon-tile"><span className="muted small">Периоды Ozon</span><b>{sm.ozon_windows}</b><span className="small">совпало {sm.ozon_ok} · расхождений {sm.ozon_diff}</span></div>
          <div className="recon-tile"><span className="muted small">Строки без сводки WB</span><b>{sm.wb_unmatched}</b><span className="small">есть у нас, WB-сводки нет</span></div>
        </div>
      )}
      {wb.map((r) => (
        <Fold key={`${r.account}${r.report_id}`} status={r.status} open={r.status !== "ok"} title={`WB · ${r.account} · отчёт ${r.report_id} · ${ru(r.date_from)}–${ru(r.date_to)}`}>
          {r.status === "missing" && <Notice kind="warn">Строки этого отчёта у нас не загружены — обновите данные магазина.</Notice>}
          <p className="muted small">Строк загружено: {r.rows_loaded} · к выплате на банк по данным WB: <b>{money(r.payout)} ₽</b>{r.status === "diff" && <> · сумма расхождений {money(r.diff_total)} ₽</>}</p>
          <Items items={r.items} />
          <Breakdown info={r.info} lists={r.lists} caption="Данные WB" />
        </Fold>
      ))}
      {oz.map((r) => (
        <Fold key={`${r.account}${r.date_from}`} status={r.status} open={r.status !== "ok"} title={`Ozon · ${r.account} · ${ru(r.date_from)}–${ru(r.date_to)}`}>
          <Breakdown info={r.info} lists={r.lists} caption="Разбивка баланса Ozon" />
          {Math.abs(Number(r.self_check_diff)) > 1 && <Notice kind="warn">Статьи баланса в сумме дают {money(r.computed_accrued)} ₽, а Ozon указывает «Начислено» {money(r.accrued)} ₽ (разница {money(r.self_check_diff)} ₽): в ответе есть статьи, которые мы не учитываем.</Notice>}
          <Items items={r.items} />
        </Fold>
      ))}
      {d && d.unmatched.length > 0 && (
        <Card title="Строки, для которых нет сводки WB">
          <p className="muted small">Эти отчёты загружены к нам, но в списке WB за период не найдены: нажмите «Получить сводки» или расширьте период.</p>
          <table className="data-table"><thead><tr><th>Магазин</th><th>Отчёт</th><th>Период строк</th><th className="num">Строк</th></tr></thead>
            <tbody>{d.unmatched.map((u) => <tr key={u.account + u.report_id}><td>{u.account}</td><td>{u.report_id}</td><td>{u.date_from && ru(u.date_from)}–{u.date_to && ru(u.date_to)}</td><td className="num">{u.rows}</td></tr>)}</tbody></table>
        </Card>
      )}
      {d && !empty && <p className="muted small">{d.note}{d.fetched_at && ` Сводки получены ${new Date(d.fetched_at).toLocaleString("ru-RU")}.`}</p>}
    </>
  );
}
