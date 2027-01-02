import { FormEvent, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { BiConfig, BiData, BiKind, BiReportDef, Organization } from "../../api/types";
import BiView, { DIM_TITLES } from "../../components/BiView";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import type { GeneralField } from "./GeneralTab";

interface Catalog { dimensions: { key: string; title: string; reports: string[] }[]; kinds: BiKind[]; granularities: string[] }
export const KIND_LABEL: Record<BiKind, string> = { bar: "Столбцы с накоплением", columns: "Столбцы рядом", line: "Линия по периодам", pie: "Круговая (доли)", pivot: "Сводная таблица", table: "Таблица", kpi: "Карточки показателей", abc: "ABC-анализ (Парето)", waterfall: "Водопад (от выручки к результату)", xyz: "XYZ-анализ (стабильность спроса)", abcxyz: "Матрица ABC-XYZ" };
const GRAN: Record<string, string> = { day: "по дням", week: "по неделям", month: "по месяцам", quarter: "по кварталам" };
const iso = (d: Date) => d.toISOString().slice(0, 10);
const EMPTY: Draft = { id: "", title: "", kind: "pivot", wide: true, position: 0, is_active: true, config: { rows: "vendor_code", columns: "measures", measures: [], granularity: "month", sort: null, top_n: 20, other: true, totals: true, heat: false } };
type Draft = Omit<BiReportDef, "id"> & { id: string };

/** Конструктор отчётов для суперадмина: вид, строки/столбцы, показатели, топ-N. Предпросмотр — на данных выбранной организации (режим просмотра). */
export default function BiTab() {
  const cat = useAsync(() => api.get<Catalog>("/admin/bi/catalog"), []);
  const list = useAsync(() => api.get<BiReportDef[]>("/admin/bi/reports"), []);
  const fields = useAsync(() => api.get<GeneralField[]>("/admin/calculations/general"), []);
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const [f, setF] = useState<Draft>(EMPTY);
  const [org, setOrg] = useState("");
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [prev, setPrev] = useState<{ data?: BiData; error?: string; loading?: boolean } | null>(null);
  const names = new Map((fields.data ?? []).map((x) => [x.code, x.name]));
  const cfg = f.config;
  const setCfg = (p: Partial<BiConfig>) => setF({ ...f, config: { ...cfg, ...p } });
  const run = async (fn: () => Promise<unknown>, ok: string) => { setMsg(null); try { await fn(); setMsg({ kind: "ok", text: ok }); list.reload(); return true; } catch (e) { setMsg({ kind: "error", text: e instanceof ApiError ? e.message : "Не удалось сохранить" }); return false; } };
  const body = () => ({ title: f.title, kind: f.kind, wide: f.wide, position: f.position, is_active: f.is_active, config: cfg });
  const save = async (e: FormEvent) => { e.preventDefault(); if (await run(() => (f.id ? api.put(`/admin/bi/reports/${f.id}`, body()) : api.post("/admin/bi/reports", body())), f.id ? "Отчёт сохранён" : "Отчёт добавлен")) { setF(EMPTY); setPrev(null); } };
  const toggle = (code: string) => setCfg({ measures: cfg.measures.includes(code) ? cfg.measures.filter((c) => c !== code) : [...cfg.measures, code] });
  const single = cfg.columns === "period" || f.kind === "pie" || f.kind === "abc" || f.kind === "xyz";                    // один показатель: матрица «строка × период» и круговая
  const dims = cat.data?.dimensions ?? [];
  const xyzOk = f.kind !== "xyz" && f.kind !== "abcxyz" || (cfg.rows !== "period" && cfg.measures.length === (f.kind === "xyz" ? 1 : 2) && (cfg.xyz_x ?? 10) < (cfg.xyz_y ?? 25));
  const valid = xyzOk && f.title.trim() !== "" && !(f.kind === "waterfall" && cfg.measures.length < 2) && !(f.kind === "abc" && (cfg.rows === "period" || cfg.columns !== "measures")) && cfg.measures.length > 0 && !(cfg.columns === "period" && cfg.measures.length !== 1) && !(cfg.rows === "period" && cfg.columns === "period");
  const show = async () => {
    if (!org) { setPrev({ error: "Выберите организацию для предпросмотра" }); return; }
    setPrev({ loading: true });
    const to = new Date(), from = new Date(to.getFullYear(), to.getMonth() - (f.kind === "xyz" || f.kind === "abcxyz" ? 5 : 2), 1);
    try { setPrev({ data: await api.post<BiData>(`/orgs/${org}/bi/preview?date_from=${iso(from)}&date_to=${iso(to)}`, { kind: f.kind, config: cfg }) }); }
    catch (e) { setPrev({ error: e instanceof ApiError ? e.message : "Не удалось построить" }); }
  };

  return (
    <Card title="Конструктор отчётов">
      <Notice kind="info">Отчёты видны всем клиентам в разделе «Аналитика» в одном оформлении. Показатели — общие поля из «Расчётов»; строки — период или разрез (артикул, магазин, бренд…). Клиент сам выбирает только период и магазины.</Notice>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      {(list.loading || cat.loading) && !list.data && <Spinner />}{list.error && <ErrorState message={list.error} onRetry={list.reload} />}
      {list.data && list.data.length === 0 && <EmptyState title="Отчётов пока нет" hint="Создайте первый ниже." />}
      {list.data && list.data.length > 0 && (
        <div className="table-wrap"><table className="plain" aria-label="Отчёты конструктора">
          <thead><tr><th>Отчёт</th><th>Вид</th><th>Строки</th><th>Показатели</th><th className="num">Порядок</th><th /></tr></thead>
          <tbody>{list.data.map((r) => (
            <tr key={r.id}><td>{r.title} {!r.is_active && <Badge tone="warn">скрыт</Badge>}</td><td>{KIND_LABEL[r.kind]}</td><td>{DIM_TITLES[r.config.rows] ?? r.config.rows}{r.config.columns === "period" ? " × периоды" : ""}</td>
              <td>{r.config.measures.map((c) => names.get(c) ?? c).join(", ")}</td><td className="num">{r.position}</td>
              <td className="nowrap"><Button className="sm" onClick={() => { setF({ ...r }); setPrev(null); }}>Изменить</Button>{" "}
                <Button variant="ghost" className="sm danger-text" onClick={() => { if (window.confirm(`Удалить отчёт «${r.title}»?`)) run(() => api.del(`/admin/bi/reports/${r.id}`), "Отчёт удалён"); }}>Удалить</Button></td></tr>))}</tbody>
        </table></div>
      )}
      <form onSubmit={save} className="widget-form" aria-label="Отчёт конструктора">
        <h3>{f.id ? "Изменить отчёт" : "Новый отчёт"}</h3>
        <div className="form-grid cols">
          <Field label="Название"><input value={f.title} maxLength={120} required onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Вид"><select aria-label="Вид отчёта" value={f.kind} onChange={(e) => { const kind = e.target.value as BiKind; setF({ ...f, kind, config: kind === "waterfall" ? { ...cfg, rows: "period", columns: "measures", top_n: 0 } : kind === "xyz" || kind === "abcxyz" ? { ...cfg, rows: cfg.rows === "period" ? "vendor_code" : cfg.rows, columns: kind === "xyz" ? "period" : "measures", granularity: cfg.granularity === "day" ? "month" : cfg.granularity, measures: cfg.measures.slice(0, kind === "xyz" ? 1 : 2), top_n: 0, xyz_x: cfg.xyz_x ?? 10, xyz_y: cfg.xyz_y ?? 25 } : kind === "abc" ? { ...cfg, rows: cfg.rows === "period" ? "vendor_code" : cfg.rows, columns: "measures", measures: cfg.measures.slice(0, 1), top_n: 0 } : cfg }); }}>{(cat.data?.kinds ?? Object.keys(KIND_LABEL) as BiKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}</select></Field>
          {f.kind !== "waterfall" && <Field label="Строки"><select aria-label="Строки" value={cfg.rows} onChange={(e) => setCfg({ rows: e.target.value, columns: e.target.value === "period" ? "measures" : cfg.columns })}>
            {f.kind !== "abc" && f.kind !== "xyz" && f.kind !== "abcxyz" && <option value="period">Период</option>}{dims.map((d) => <option key={d.key} value={d.key}>{d.title}{d.reports.length === 1 ? ` (${d.reports[0] === "ozon" ? "Ozon" : "WB"})` : ""}</option>)}</select></Field>}
          {f.kind !== "waterfall" && f.kind !== "xyz" && f.kind !== "abcxyz" && <Field label="Столбцы"><select aria-label="Столбцы" value={cfg.columns} onChange={(e) => setCfg({ columns: e.target.value as BiConfig["columns"], measures: e.target.value === "period" ? cfg.measures.slice(0, 1) : cfg.measures })}>
            <option value="measures">Показатели</option><option value="period" disabled={cfg.rows === "period"}>Периоды (один показатель)</option></select></Field>}
          {f.kind !== "waterfall" && (cfg.rows === "period" || cfg.columns === "period" || f.kind === "xyz" || f.kind === "abcxyz") && <Field label="Периоды"><select aria-label="Детализация" value={cfg.granularity} onChange={(e) => setCfg({ granularity: e.target.value as BiConfig["granularity"] })}>{Object.entries(GRAN).filter(([k]) => !(f.kind === "xyz" || f.kind === "abcxyz") || k !== "day").map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>}
          {(f.kind === "xyz" || f.kind === "abcxyz") && <><Field label="Граница X, %"><input type="number" min={1} max={99} value={cfg.xyz_x ?? 10} onChange={(e) => setCfg({ xyz_x: Number(e.target.value) || 10 })} /></Field><Field label="Граница Y, %"><input type="number" min={2} max={100} value={cfg.xyz_y ?? 25} onChange={(e) => setCfg({ xyz_y: Number(e.target.value) || 25 })} /></Field></>}
          {cfg.rows !== "period" && f.kind !== "abc" && f.kind !== "xyz" && f.kind !== "abcxyz" && f.kind !== "waterfall" && <Field label="Топ строк (0 — все)"><input type="number" min={0} max={200} value={cfg.top_n} onChange={(e) => setCfg({ top_n: Number(e.target.value) || 0 })} /></Field>}
          <Field label="Порядок"><input type="number" value={f.position} onChange={(e) => setF({ ...f, position: Number(e.target.value) || 0 })} /></Field>
        </div>
        <fieldset className="access-sections" aria-label="Показатели отчёта">
          {(fields.data ?? []).filter((x) => x.is_active).map((x) => <label key={x.code} className="check"><input type={single ? "radio" : "checkbox"} name="measure" checked={cfg.measures.includes(x.code)}
            onChange={() => single ? setCfg({ measures: [x.code] }) : toggle(x.code)} /> {x.name}</label>)}
        </fieldset>
        {f.kind === "abcxyz" && <p className="muted small">Отметьте ровно два показателя в нужном порядке: первый — для ABC (обычно «Выручка»), второй — для XYZ (обычно «Продано, шт.»). Сейчас: {cfg.measures.map((c, i) => `${i === 0 ? "ABC" : "XYZ"} — ${names.get(c) ?? c}`).join("; ") || "ничего не выбрано"}.</p>}
        {(f.kind === "xyz" || f.kind === "abcxyz") && <p className="muted small">XYZ считает вариацию по периодам: для осмысленного результата нужно 6 и больше месяцев (предпросмотр берёт последние 6).</p>}
        {f.kind === "waterfall" && (
          <div className="widget-steps" aria-label="Шаги водопада">
            <p className="muted small">Порядок — как отмечены показатели: первый — начало (например, «Выручка»), остальные — шаги. Отметьте шаги, которые нужно вычесть (расходы).</p>
            {cfg.measures.map((c, i) => <label key={c} className="check">{i + 1}. {names.get(c) ?? c}{i > 0 && <> — <input type="checkbox" aria-label={`Вычесть ${names.get(c) ?? c}`} checked={(cfg.negate ?? []).includes(c)} onChange={(e) => setCfg({ negate: e.target.checked ? [...(cfg.negate ?? []), c] : (cfg.negate ?? []).filter((x) => x !== c) })} /> вычесть</>}</label>)}
          </div>
        )}
        <div className="check-row">
          {cfg.rows !== "period" && <label className="check"><input type="checkbox" checked={cfg.other} onChange={(e) => setCfg({ other: e.target.checked })} /> Остальное в «Прочее»</label>}
          {(f.kind === "pivot" || f.kind === "table") && <label className="check"><input type="checkbox" checked={cfg.totals} onChange={(e) => setCfg({ totals: e.target.checked })} /> Итоги</label>}
          {f.kind === "pivot" && <label className="check"><input type="checkbox" checked={cfg.heat} onChange={(e) => setCfg({ heat: e.target.checked })} /> Тепловая заливка</label>}
          <label className="check"><input type="checkbox" checked={f.wide} onChange={(e) => setF({ ...f, wide: e.target.checked })} /> На всю ширину</label>
          <label className="check"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Показывать клиентам</label>
        </div>
        <div className="log-filters">
          <select aria-label="Организация для предпросмотра" value={org} onChange={(e) => setOrg(e.target.value)}><option value="">Предпросмотр на организации…</option>{orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
          <Button type="button" disabled={!valid} onClick={show}>Показать (последние {f.kind === "xyz" || f.kind === "abcxyz" ? 6 : 3} мес.)</Button>
        </div>
        {prev?.loading && <Spinner />}{prev?.error && <Notice kind="error">{prev.error}</Notice>}
        {prev?.data && <div className="bi-preview"><BiView d={prev.data} title={f.title || "Предпросмотр"} /></div>}
        <div className="form-actions">{f.id && <Button type="button" onClick={() => { setF(EMPTY); setPrev(null); }}>Отмена</Button>}<Button type="submit" variant="primary" disabled={!valid}>{f.id ? "Сохранить отчёт" : "Добавить отчёт"}</Button></div>
      </form>
    </Card>
  );
}
