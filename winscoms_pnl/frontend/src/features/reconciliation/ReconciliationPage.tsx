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

const PAGE = 10;                                                          // окно просмотра: не больше 10 строк
type Row = { key: string; mp: "wb" | "oz"; account: string; from: string; to: string; status: "ok" | "diff" | "missing"; diff: number; wb?: WbReport; oz?: Ozon };
const MPS = [{ id: "", title: "Все" }, { id: "wb", title: "Wildberries" }, { id: "oz", title: "Ozon" }] as const;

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
  const [mp, setMp] = useState<"" | "wb" | "oz">("");
  const [store, setStore] = useState("");
  const [openKey, setOpenKey] = useState("");
  const [page, setPage] = useState(0);
  const all: Row[] = [
    ...(d?.wildberries ?? []).map((r): Row => ({ key: `wb:${r.account_id}:${r.report_id}`, mp: "wb", account: r.account, from: r.date_from, to: r.date_to, status: r.status, diff: Math.abs(Number(r.diff_total)), wb: r })),
    ...(d?.ozon ?? []).map((r): Row => ({ key: `oz:${r.account}:${r.date_from}`, mp: "oz", account: r.account, from: r.date_from, to: r.date_to, status: r.status, diff: 0, oz: r })),
  ];
  const inMp = all.filter((r) => !mp || r.mp === mp);
  const stores = [...new Set(inMp.map((r) => r.account))].sort();
  const store_ = stores.includes(store) ? store : "";                      // выбранный магазин пропал из списка — показываем все
  const rows = inMp.filter((r) => (!store_ || r.account === store_) && (!onlyDiff || r.status !== "ok")).sort((a, b) => (a.to < b.to ? 1 : a.to > b.to ? -1 : 0));
  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const pg = Math.min(page, pages - 1);
  const shown = rows.slice(pg * PAGE, pg * PAGE + PAGE);
  const sm = d?.summary;
  const pick = (f: () => void) => { f(); setPage(0); setOpenKey(""); };
  return (
    <>
      <PageHeader title="Сверка с маркетплейсами" subtitle="Итоги самих маркетплейсов против наших расчётов. Расхождение значит, что данные загружены не полностью или классифицированы иначе."
        actions={isOrgAdmin ? <Button onClick={refresh} disabled={busy}>{busy ? "Загрузка…" : "Получить сводки"}</Button> : undefined} />
      {err && <Notice kind="error">{err}</Notice>}
      {msgs.filter((m) => !m.ok).map((m, i) => <Notice key={i} kind="warn"><b>{m.account}</b>: {m.message}</Notice>)}
      {sm && !empty && (
        <div className="recon-summary" aria-label="Итоги сверки">
          <div className="recon-tile"><span className="muted small">Отчёты WB</span><b>{sm.wb_reports}</b><span className="small">совпало {sm.wb_ok} · расхождений {sm.wb_diff} · не загружено {sm.wb_missing}</span></div>
          <div className="recon-tile"><span className="muted small">Сумма расхождений WB</span><b>{money(sm.wb_diff_total)} ₽</b><span className="small">по модулю, по строкам с расхождением</span></div>
          <div className="recon-tile"><span className="muted small">Периоды Ozon</span><b>{sm.ozon_windows}</b><span className="small">совпало {sm.ozon_ok} · расхождений {sm.ozon_diff}</span></div>
          <div className="recon-tile"><span className="muted small">Строки без сводки WB</span><b>{sm.wb_unmatched}</b><span className="small">есть у нас, WB-сводки нет</span></div>
        </div>
      )}
      <Card>
        <div className="recon-filters">
          <Field label="С"><input type="date" aria-label="С" value={from} onChange={(e) => pick(() => setFrom(e.target.value))} /></Field>
          <Field label="По"><input type="date" aria-label="По" value={to} onChange={(e) => pick(() => setTo(e.target.value))} /></Field>
          <label className="check"><input type="checkbox" checked={onlyDiff} onChange={(e) => pick(() => setOnlyDiff(e.target.checked))} /> Только с расхождениями</label>
        </div>
        <div className="mp-tabs recon-mp" role="tablist" aria-label="Маркетплейс">
          {MPS.map((t) => <button key={t.id} type="button" role="tab" aria-selected={mp === t.id} className={mp === t.id ? "active" : ""} onClick={() => pick(() => { setMp(t.id); setStore(""); })}>{t.title}</button>)}
        </div>
        {stores.length > 1 && (
          <div className="recon-stores" role="group" aria-label="Магазин">
            <button type="button" aria-pressed={!store_} className={!store_ ? "active" : ""} onClick={() => pick(() => setStore(""))}>Все магазины</button>
            {stores.map((n) => <button key={n} type="button" aria-pressed={store_ === n} className={store_ === n ? "active" : ""} onClick={() => pick(() => setStore(n))}>{n}</button>)}
          </div>
        )}
        {data.loading && !d && <Spinner />}
        {data.error && <ErrorState message="Не удалось загрузить сверку" onRetry={data.reload} />}
        {empty && <EmptyState title="Сводок пока нет" hint={isOrgAdmin ? "Нажмите «Получить сводки»: WB отдаёт список отчётов не чаще раза в минуту." : "Попросите администратора получить сводки."} />}
        {d && !empty && (rows.length === 0 ? <p className="muted small">Нет отчётов по выбранным условиям.</p> : (
          <>
            <table className="data-table recon-list" aria-label="Загруженные отчёты">
              <thead><tr><th>Маркетплейс</th><th>Магазин</th><th>Отчёт</th><th>Период</th><th>Статус</th><th /></tr></thead>
              <tbody>{shown.map((r) => {
                const o = openKey === r.key;
                return (
                  <Fragment key={r.key}>
                    <tr className={r.status !== "ok" ? "row-warn" : undefined}>
                      <td>{r.mp === "wb" ? "Wildberries" : "Ozon"}</td><td>{r.account}</td><td>{r.wb ? r.wb.report_id : "Баланс"}</td><td className="nowrap">{ru(r.from)}–{ru(r.to)}</td>
                      <td><Status s={r.status} /></td>
                      <td className="num"><button type="button" className="btn sm" aria-expanded={o} aria-label={`${o ? "Скрыть" : "Подробнее"}: ${r.mp === "wb" ? "WB" : "Ozon"} · ${r.account} · ${ru(r.from)}–${ru(r.to)}`} onClick={() => setOpenKey(o ? "" : r.key)}>{o ? "Скрыть" : "Подробнее"}</button></td>
                    </tr>
                    {o && <tr className="recon-detail"><td colSpan={6}>
                      {r.wb && <>
                        {r.wb.status === "missing" && <Notice kind="warn">Строки этого отчёта у нас не загружены — обновите данные магазина.</Notice>}
                        <p className="muted small">Строк загружено: {r.wb.rows_loaded} · к выплате на банк по данным WB: <b>{money(r.wb.payout)} ₽</b>{r.wb.status === "diff" && <> · сумма расхождений {money(r.wb.diff_total)} ₽</>}</p>
                        <Items items={r.wb.items} />
                        <Breakdown info={r.wb.info} lists={r.wb.lists} caption="Данные WB" />
                      </>}
                      {r.oz && <>
                        <Breakdown info={r.oz.info} lists={r.oz.lists} caption="Разбивка баланса Ozon" />
                        {Math.abs(Number(r.oz.self_check_diff)) > 1 && <Notice kind="warn">Статьи баланса в сумме дают {money(r.oz.computed_accrued)} ₽, а Ozon указывает «Начислено» {money(r.oz.accrued)} ₽ (разница {money(r.oz.self_check_diff)} ₽): в ответе есть статьи, которые мы не учитываем.</Notice>}
                        <Items items={r.oz.items} />
                      </>}
                    </td></tr>}
                  </Fragment>
                );
              })}</tbody>
            </table>
            {rows.length > PAGE && (
              <div className="recon-pager" aria-label="Страницы">
                <Button disabled={pg === 0} onClick={() => setPage(pg - 1)}>← Назад</Button>
                <span className="muted small">{pg * PAGE + 1}–{Math.min(rows.length, pg * PAGE + PAGE)} из {rows.length}</span>
                <Button disabled={pg >= pages - 1} onClick={() => setPage(pg + 1)}>Вперёд →</Button>
              </div>
            )}
          </>
        ))}
        <details className="recon-help">
          <summary>Как читать сверку</summary>
          <ul className="small">
            <li><b>Wildberries</b>: для каждого еженедельного отчёта WB показывает итоги; мы суммируем загруженные строки того же отчёта и сравниваем. Допуск — 1 ₽ (округления WB).</li>
            <li><b>Ozon</b>: баланс показывает начисления, комиссии, услуги и выплаты за месяц. Он строится по начислениям, а наш отчёт — по реализации, поэтому небольшое расхождение на стыке месяцев — норма.</li>
            <li>«Не загружен» — сводка WB есть, а строк отчёта у нас нет: обновите данные магазина в «Подключениях».</li>
            <li>Сводки WB отдаёт не чаще раза в минуту на токен.</li>
          </ul>
        </details>
      </Card>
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
