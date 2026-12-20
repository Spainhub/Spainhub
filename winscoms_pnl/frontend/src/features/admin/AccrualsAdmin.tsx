import { useState } from "react";
import { api, ApiError } from "../../api/client";
import type { Organization } from "../../api/types";
import { Badge, Button, Card, ErrorState, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatDateTime, formatMoney } from "../../utils/format";

const A = "/admin/accruals";
interface Cls { code: string; title: string; note: string | null; position: number }
interface Line { line_code: string; type_id: number | null; name: string | null; description: string | null; scopes: string[]; sources: string[]; count: number; amount: string; currency: string | null; class_code: string | null }
interface Catalog { lines: Line[]; unclassified: number; types_without_lines: { type_id: number; name: string | null }[] }
interface Acc { id: string; name: string; org_id: string; org: string; last_sync_at: string | null; status: string; lines: number }
interface Report { rows: { amount: string; lines: number; currency: string; period?: string | null; dims: Record<string, string> }[]; totals: { currency: string; amount: string; lines: number }[]; truncated: boolean }

const DIMS: Record<string, string> = { organization: "Кабинет", account: "Магазин", source: "Источник", scope: "Вид строки", class: "Статья", type: "Тип начисления", line_code: "Ключ строки", category: "Категория начисления", product: "Товар (артикул)", sku: "SKU", posting: "Отправление", currency: "Валюта" };
const PERIODS: Record<string, string> = { none: "Без разбивки по времени", day: "По дням", week: "По неделям", month: "По месяцам", year: "По годам" };
const SOURCES: Record<string, string> = { by_day: "Начисления за день", posting: "Начисления по отправлениям" };
const err = (x: unknown, d: string) => (x instanceof ApiError ? x.message : d);
const iso = (d: Date) => d.toISOString().slice(0, 10);

function Classes({ onChanged }: { onChanged: () => void }) {
  const q = useAsync(() => api.get<Cls[]>(`${A}/classes`), []);
  const [f, setF] = useState({ code: "", title: "" });
  const [msg, setMsg] = useState<string | null>(null);
  async function add(e: React.FormEvent) {
    e.preventDefault(); setMsg(null);
    try { await api.put(`${A}/classes`, [{ code: f.code.trim(), title: f.title.trim(), position: (q.data?.length ?? 0) * 10 + 10 }]); setF({ code: "", title: "" }); q.reload(); onChanged(); }
    catch (x) { setMsg(err(x, "Не удалось сохранить статью")); }
  }
  async function remove(c: Cls) {
    if (!window.confirm(`Удалить статью «${c.title}»? Привязки к ней снимутся, строки начислений останутся и вернутся в «Не классифицировано».`)) return;
    try { await api.del(`${A}/classes/${c.code}`); q.reload(); onChanged(); } catch (x) { setMsg(err(x, "Не удалось удалить")); }
  }
  return (
    <Card title="Статьи">
      <p className="muted small">Статья — группа начислений для отчётов («Комиссия», «Логистика», «Реклама»…). Вы создаёте их сами; программа ничего не относит к статье без вашей привязки.</p>
      <form className="form-grid cols" onSubmit={add} aria-label="Новая статья">
        <label>Код <input aria-label="Код статьи" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} required pattern="[A-Za-z0-9_\-]+" maxLength={40} /></label>
        <label>Название <input aria-label="Название статьи" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} required maxLength={200} /></label>
        <Button type="submit" variant="primary">Добавить статью</Button>
      </form>
      {msg && <Notice kind="error">{msg}</Notice>}
      {q.loading && !q.data && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      <ul className="plain-list">{q.data?.map((c) => <li key={c.code} className="org-row"><span><b>{c.title}</b> <span className="muted small">{c.code}</span></span>
        <span className="row-actions"><Button variant="ghost" className="sm danger-text" aria-label={`Удалить статью ${c.title}`} onClick={() => remove(c)}>Удалить</Button></span></li>)}</ul>
    </Card>
  );
}

function Mapping() {
  const cat = useAsync(() => api.get<Catalog>(`${A}/catalog`), []);
  const cls = useAsync(() => api.get<Cls[]>(`${A}/classes`), []);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  async function set(line: Line, code: string) {
    setMsg(null);
    try { await api.put(`${A}/mapping`, [{ line_code: line.line_code, class_code: code || null }]); cat.reload(); }
    catch (x) { setMsg({ kind: "error", text: err(x, "Не удалось сохранить привязку") }); }
  }
  return (
    <>
      <Classes onChanged={() => { cls.reload(); cat.reload(); }} />
      <Card title="Привязка строк начислений к статьям">
        <p className="muted small">Здесь все виды строк, которые реально пришли от Ozon. Типы берутся из справочника Ozon. <b>Источники пересекаются</b>: одно и то же начисление может прийти и «за день», и «по отправлениям» — выбирайте источник фильтром в конструкторе отчётов, иначе суммы удвоятся. Строки блока товара (<code>commission.*</code>, <code>delivery.total_accrued</code>) и итог начисления (<code>total</code>) — контрольные величины, а не отдельные расходы.</p>
        {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
        {cat.loading && !cat.data && <Spinner />}{cat.error && <ErrorState message={cat.error} onRetry={cat.reload} />}
        {cat.data && <>
          {cat.data.unclassified > 0 && <Notice kind="warn">Без статьи: {cat.data.unclassified}. Они попадают в «Не классифицировано».</Notice>}
          {cat.data.lines.length === 0 && <p className="muted">Начислений ещё нет: они появятся после очередной загрузки магазина Ozon.</p>}
          {cat.data.lines.length > 0 && <div className="table-wrap"><table className="plain"><thead><tr><th>Строка</th><th>Что это</th><th>Откуда</th><th className="num">Строк</th><th className="num">Сумма</th><th>Статья</th></tr></thead><tbody>
            {cat.data.lines.map((l) => (
              <tr key={l.line_code}>
                <td><code>{l.line_code}</code></td>
                <td>{l.name ?? <span className="muted">—</span>}{l.description && <div className="muted small">{l.description}</div>}</td>
                <td className="small">{l.sources.map((s) => SOURCES[s] ?? s).join(", ")}<div className="muted">{l.scopes.join(", ")}</div></td>
                <td className="num">{l.count}</td><td className="num">{formatMoney(l.amount)}</td>
                <td><select aria-label={`Статья для ${l.line_code}`} value={l.class_code ?? ""} onChange={(e) => set(l, e.target.value)}>
                  <option value="">Не классифицировано</option>{cls.data?.map((c) => <option key={c.code} value={c.code}>{c.title}</option>)}</select></td>
              </tr>))}
          </tbody></table></div>}
          {cat.data.types_without_lines.length > 0 && <details><summary className="muted small">Типы из справочника Ozon без строк ({cat.data.types_without_lines.length})</summary>
            <ul className="plain-list small">{cat.data.types_without_lines.map((t) => <li key={t.type_id}><code>type:{t.type_id}</code> {t.name}</li>)}</ul></details>}
        </>}
      </Card>
    </>
  );
}

function Builder() {
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const cls = useAsync(() => api.get<Cls[]>(`${A}/classes`), []);
  const dimsQ = useAsync(() => api.get<{ product_columns: string[] }>(`${A}/dimensions`), []);
  const cols = dimsQ.data?.product_columns ?? [];
  const today = new Date();
  const [f, setF] = useState({ keys: [] as string[], org: "", from: iso(new Date(today.getFullYear(), today.getMonth(), 1)), to: iso(today), period: "month", dims: ["class"] as string[], sources: [] as string[], classes: [] as string[] });
  const [res, setRes] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const toggle = (k: "dims" | "sources" | "classes" | "keys", v: string) => setF((s) => ({ ...s, [k]: s[k].includes(v) ? s[k].filter((x) => x !== v) : [...s[k], v] }));
  async function run(e: React.FormEvent) {
    e.preventDefault(); setMsg(null); setBusy(true);
    try {
      setRes(await api.post<Report>(`${A}/report`, { date_from: f.from, date_to: f.to, org_id: f.org || null, period: f.period, dimensions: f.dims, product_keys: f.keys,
        filters: { source: f.sources, class_code: f.classes } }));
    } catch (x) { setMsg(err(x, "Не удалось построить отчёт")); } finally { setBusy(false); }
  }
  return (
    <Card title="Конструктор отчёта по начислениям">
      <p className="muted small">Выберите период, кабинет и разрезы — программа просуммирует строки начислений. Валюты не смешиваются. Итоги внизу равны сумме всех выбранных строк, в том числе «Не классифицировано».</p>
      <form className="form-grid" onSubmit={run} aria-label="Конструктор отчёта">
        <div className="form-two">
          <label>С <input type="date" aria-label="Дата с" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} required /></label>
          <label>По <input type="date" aria-label="Дата по" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} required /></label>
        </div>
        <div className="form-two">
          <label>Кабинет <select aria-label="Кабинет отчёта" value={f.org} onChange={(e) => setF({ ...f, org: e.target.value })}><option value="">Все кабинеты</option>{orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
          <label>Время <select aria-label="Разбивка по времени" value={f.period} onChange={(e) => setF({ ...f, period: e.target.value })}>{Object.entries(PERIODS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        </div>
        <fieldset><legend>Разрезы (до 6)</legend>{Object.entries(DIMS).map(([k, v]) => <label key={k} className="check"><input type="checkbox" checked={f.dims.includes(k)} disabled={!f.dims.includes(k) && f.dims.length >= 6} onChange={() => toggle("dims", k)} /> {v}</label>)}</fieldset>
        {cols.length > 0 && <>
          <fieldset><legend>Свойства товара из отчёта «Товары» (разрезы)</legend>{cols.map((c) => <label key={c} className="check"><input type="checkbox" aria-label={`Свойство: ${c}`} checked={f.dims.includes(`attr:${c}`)} disabled={!f.dims.includes(`attr:${c}`) && f.dims.length >= 6} onChange={() => toggle("dims", `attr:${c}`)} /> {c}</label>)}</fieldset>
          {f.dims.some((d) => d.startsWith("attr:")) && <fieldset><legend>Колонки отчёта «Товары», в которых лежит SKU из начислений</legend>{cols.map((c) => <label key={c} className="check"><input type="checkbox" aria-label={`SKU в колонке: ${c}`} checked={f.keys.includes(c)} disabled={!f.keys.includes(c) && f.keys.length >= 3} onChange={() => toggle("keys", c)} /> {c}</label>)}<span className="muted small">Например «FBO Ozon SKU ID» и «FBS Ozon SKU ID». Товар ищется по любой из выбранных колонок.</span></fieldset>}
        </>}
        <fieldset><legend>Источник строк</legend>{Object.entries(SOURCES).map(([k, v]) => <label key={k} className="check"><input type="checkbox" checked={f.sources.includes(k)} onChange={() => toggle("sources", k)} /> {v}</label>)}<span className="muted small">Не выбрано — оба источника.</span></fieldset>
        <fieldset><legend>Статьи</legend>{[{ code: "_none", title: "Не классифицировано" }, ...(cls.data ?? [])].map((c) => <label key={c.code} className="check"><input type="checkbox" checked={f.classes.includes(c.code)} onChange={() => toggle("classes", c.code)} /> {c.title}</label>)}<span className="muted small">Не выбрано — все.</span></fieldset>
        <div className="form-actions"><Button type="submit" variant="primary" disabled={busy}>Построить</Button></div>
      </form>
      {msg && <Notice kind="error">{msg}</Notice>}
      {res && <>
        {res.truncated && <Notice kind="warn">Показаны не все строки отчёта: сузьте период или добавьте фильтры. Итоги ниже посчитаны по всем строкам.</Notice>}
        {res.rows.length === 0 ? <p className="muted">За выбранный период начислений нет.</p> :
          <div className="table-wrap"><table className="plain" aria-label="Результат отчёта"><thead><tr>
            {f.period !== "none" && <th>Период</th>}{f.dims.map((d) => <th key={d}>{DIMS[d] ?? d.replace("attr:", "")}</th>)}<th>Валюта</th><th className="num">Строк</th><th className="num">Сумма</th></tr></thead><tbody>
            {res.rows.map((r, i) => <tr key={i}>{f.period !== "none" && <td>{r.period ?? "без даты"}</td>}{f.dims.map((d) => <td key={d}>{r.dims[d]}</td>)}<td>{r.currency}</td><td className="num">{r.lines}</td><td className="num">{formatMoney(r.amount)}</td></tr>)}
          </tbody><tfoot>{res.totals.map((t) => <tr key={t.currency}><th colSpan={(f.period !== "none" ? 1 : 0) + f.dims.length}>Итого</th><th>{t.currency}</th><th className="num">{t.lines}</th><th className="num">{formatMoney(t.amount)}</th></tr>)}</tfoot></table></div>}
      </>}
    </Card>
  );
}

function Control() {
  const accs = useAsync(() => api.get<Acc[]>(`${A}/accounts`), []);
  const [id, setId] = useState("");
  const [day, setDay] = useState("");
  const [ep, setEp] = useState<"by_day" | "postings" | "products">("by_day");
  const cov = useAsync(() => (id ? api.get<Record<string, number | string | null>>(`${A}/coverage`, { account_id: id }) : Promise.resolve(null)), [id]);
  const raw = useAsync(() => (id ? api.get<{ total: number; items: { id: number; payload: unknown; lines: number; fetched_at: string }[] }>(`${A}/raw`, { endpoint: ep, account_id: id, day: ep === "by_day" ? day || undefined : undefined, limit: 20 }) : Promise.resolve(null)), [id, day, ep]);
  const [msg, setMsg] = useState<string | null>(null);
  async function rebuild() {
    setMsg(null);
    try { const r = await api.post<{ lines: number }>(`${A}/rebuild?account_id=${id}`); setMsg(`Строки пересобраны из сырых данных: ${r.lines}.`); cov.reload(); } catch (x) { setMsg(err(x, "Не удалось пересобрать")); }
  }
  const c = cov.data;
  return (
    <Card title="Контроль загрузки и сырые данные">
      <label>Магазин Ozon <select aria-label="Магазин Ozon" value={id} onChange={(e) => setId(e.target.value)}><option value="">—</option>
        {accs.data?.map((a) => <option key={a.id} value={a.id}>{a.org} · {a.name} ({a.lines} строк)</option>)}</select></label>
      {msg && <Notice kind="ok">{msg}</Notice>}
      {c && <>
        <ul className="plain-list small" aria-label="Покрытие данных">
          <li>Дней начислений загружено: <b>{c.accrual_days}</b> {c.first_day && <span className="muted">({c.first_day} — {c.last_day})</span>}</li>
          <li>Отправлений загружено: <b>{c.postings_loaded}</b>, из них без данных у Ozon: {c.postings_empty}, ожидают догрузки: <b>{c.postings_pending}</b></li>
          <li>Товаров в последнем отчёте «Товары»: <b>{c.products}</b> {c.products_loaded && <span className="muted">(загружен {c.products_loaded})</span>}</li>
          <li>Строк с замечаниями (нет суммы или типа): <b>{c.lines_with_issues}</b> {Number(c.lines_with_issues) > 0 && <Badge tone="warn">проверьте сырые данные</Badge>}</li>
          <li>Начислений, где итог не равен сумме строк по типам: <b>{c.records_total_differs_from_parts}</b> <span className="muted">(ориентир для сверки: состав итога у Ozon может включать и другие блоки)</span></li>
        </ul>
        <div className="form-actions"><Button onClick={rebuild}>Пересобрать строки из сырых данных</Button></div>
        <div className="form-two">
          <label>Сырые данные <select aria-label="Вид сырых данных" value={ep} onChange={(e) => setEp(e.target.value as typeof ep)}><option value="by_day">Начисления за день</option><option value="postings">Начисления по отправлениям</option><option value="products">Отчёт «Товары»</option></select></label>
          {ep === "by_day" && <label>День <input type="date" aria-label="День сырых данных" value={day} onChange={(e) => setDay(e.target.value)} /></label>}
        </div>
        {raw.data && <><p className="muted small">Сырых записей: {raw.data.total} (показаны первые 20)</p>
          {raw.data.items.map((r) => <details key={r.id}><summary className="small">Запись {r.id}{ep !== "products" ? ` · ${r.lines} строк` : ""} · {formatDateTime(r.fetched_at)}</summary><pre aria-label={`Содержимое записи ${r.id}`} className="small">{JSON.stringify(r.payload, null, 2)}</pre></details>)}</>}
      </>}
    </Card>
  );
}

export default function AccrualsAdmin() {
  const [tab, setTab] = useState<"map" | "report" | "control">("map");
  const tabs = [["map", "Статьи и привязка"], ["report", "Конструктор отчёта"], ["control", "Контроль и сырые данные"]] as const;
  return (
    <>
      <div className="tabs" role="tablist" aria-label="Начисления Ozon">{tabs.map(([k, t]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}>{t}</button>)}</div>
      {tab === "map" ? <Mapping /> : tab === "report" ? <Builder /> : <Control />}
    </>
  );
}
