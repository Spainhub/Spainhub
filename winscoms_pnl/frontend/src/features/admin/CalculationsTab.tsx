import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { ReportFilterKind, ReportFilterAdmin, CalcDef, CalcDisplay, CalcFieldInfo, CalcFilter, CalcOutput, CalcValidation, CalcVersion, FilterOp, NegativeStyle, Organization, RowStyle } from "../../api/types";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Modal, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import GeneralTab from "./GeneralTab";
import { formatCell } from "../../utils/calcFormat";
import { addDays, formatDateTime, isoDate } from "../../utils/format";

const REPORTS = [{ id: "wildberries", title: "Wildberries", color: "#a23ee6" }, { id: "ozon", title: "Ozon", color: "#1d6bff" }, { id: "general", title: "Общие формулы", color: null }];   // «Общие формулы» — показатели по всем маркетплейсам
const OUTPUTS: { id: CalcOutput; title: string }[] = [
  { id: "number", title: "Число" }, { id: "integer", title: "Целое число" }, { id: "currency", title: "Деньги, ₽" }, { id: "percent", title: "Процент" },
];
const ROW_STYLES: { id: RowStyle; title: string }[] = [
  { id: "normal", title: "Обычная строка" }, { id: "subtotal", title: "Итоговая (жирная)" }, { id: "memo", title: "Справочная (серая, курсив)" }, { id: "header", title: "Заголовок раздела (без формулы)" },
];
const NEG: { id: NegativeStyle; title: string }[] = [{ id: "red", title: "Красным: −1 234" }, { id: "parens", title: "В скобках: (1 234)" }, { id: "plain", title: "Обычным: -1 234" }];
const TYPE_TITLE = { number: "число", string: "текст", date: "дата" } as const;
const OPS = ["+", "−", "×", "÷", "(", ")"];
const OP_TEXT: Record<string, string> = { "+": " + ", "−": " - ", "×": " * ", "÷": " / ", "(": "(", ")": ")" };
const SNIPPETS = [
  { label: "SUMIFS", text: 'SUMIFS([сумма], [поле1], "критерий1", [поле2], "критерий2")', hint: "сумма строк, подходящих под ВСЕ критерии" },
  { label: "SUMIF", text: 'SUMIF([сумма], [поле], "критерий")', hint: "сумма строк, подходящих под один критерий" },
  { label: "SUM", text: "SUM([поле1] * [поле2])", hint: "сумма построчного выражения" },
  { label: "COUNTIFS", text: 'COUNTIFS([поле], "критерий")', hint: "число строк по условиям" },
  { label: "COUNT", text: "COUNT()", hint: "число строк" },
  { label: "IF", text: "IF([поле] > 0, [поле], 0)", hint: "условие: > >= < <= = <>" },
  { label: "ABS", text: "ABS([поле])", hint: "модуль" },
  { label: "ROUND", text: "ROUND([поле], 2)", hint: "округление" },
  { label: "MIN", text: "MIN([a], [b])", hint: "меньшее" },
  { label: "MAX", text: "MAX([a], [b])", hint: "большее" },
];

const FILTER_OPS: { id: FilterOp; title: string; hint: string }[] = [
  { id: "=", title: "равно", hint: "" }, { id: "<>", title: "не равно", hint: "" }, { id: "in", title: "любое из списка", hint: "значения через «;»" },
  { id: ">", title: "больше", hint: "" }, { id: ">=", title: "больше или равно", hint: "" }, { id: "<", title: "меньше", hint: "" }, { id: "<=", title: "меньше или равно", hint: "" },
];

interface Draft extends CalcDisplay { filters: CalcFilter[]; code: string; name: string; expression: string; is_active: boolean; isNew: boolean; version?: number }
const blank: Draft = {
  code: "", name: "", expression: "", output_type: "number", is_active: true, isNew: true, row_style: "normal", level: 0, decimals: null, unit: null,
  negative_style: "red", show_total: true, description: null, color: null, on_dashboard: false, in_chart: false, in_combo: false, combo_line: false, in_pie: false, in_analytics: false, in_dynamics: false, hidden: false, filters: [],
};
const fromDef = (d: CalcDef, isNew = false): Draft => ({
  code: isNew ? `${d.code}_copy` : d.code, name: isNew ? `${d.name} (копия)` : d.name, expression: d.expression, output_type: d.output_type, is_active: d.is_active, isNew, version: isNew ? undefined : d.version,
  row_style: d.row_style, level: d.level, decimals: d.decimals, unit: d.unit, negative_style: d.negative_style, show_total: d.show_total, description: d.description, color: d.color,
  on_dashboard: d.on_dashboard, in_chart: d.in_chart, in_combo: d.in_combo, combo_line: d.combo_line, in_pie: d.in_pie, in_analytics: d.in_analytics, in_dynamics: d.in_dynamics, hidden: d.hidden, filters: (d.filters ?? []).map((f) => ({ ...f })),
});
const displayOf = (d: Draft): CalcDisplay => ({
  output_type: d.output_type, row_style: d.row_style, level: d.level, decimals: d.decimals, unit: d.unit?.trim() || null, negative_style: d.negative_style,
  show_total: d.show_total, description: d.description?.trim() || null, color: d.color, on_dashboard: d.on_dashboard, in_chart: d.in_chart, in_combo: d.in_combo, combo_line: d.combo_line, in_pie: d.in_pie, in_analytics: d.in_analytics, in_dynamics: d.in_dynamics, hidden: d.hidden,
});

interface HealthIssue { severity: "error" | "warn" | "info"; report: string | null; code: string; message: string }

/** Проверка целостности расчётов: ошибки формул, дубли, общие поля без формулы, структура отчётов. Свёрнута в тонкую строку, чтобы не закрывать вкладку. */
function Health() {
  const h = useAsync(() => api.get<{ ok: boolean; issues: HealthIssue[] }>("/admin/calculations/health"), []);
  if (!h.data) return null;
  if (!h.data.issues.length) return <Notice kind="ok">Проверка расчётов: замечаний нет</Notice>;
  const tone = { error: "error", warn: "warn", info: "info" } as const;
  return (
    <details className={`notice notice-slim ${h.data.ok ? "notice-info" : "notice-warn"}`} open={!h.data.ok}>
      <summary><b>Проверка расчётов: замечаний {h.data.issues.length}</b></summary>
      <ul className="data-issues">{h.data.issues.map((i) => <li key={`${i.report}:${i.code}:${i.message}`} data-sev={tone[i.severity]}>{i.report ? `${i.report === "ozon" ? "Ozon" : "Wildberries"}: ` : ""}{i.message}</li>)}</ul>
    </details>
  );
}

interface DriftField { id: number; endpoint: string; field: string; type: string | null; first_seen: string; last_seen: string; seen_count: number; acknowledged: boolean; used_in?: string[] }
interface Drift { new: DriftField[]; missing: DriftField[]; aliases: { id: number; marketplace: string; canonical: string; alias: string }[] }

/** Структура отчётов маркетплейсов: новые и пропавшие поля, псевдонимы для переименованных колонок. */
function SchemaDrift() {
  const d = useAsync(() => api.get<Drift>("/admin/schema-drift"), []);
  const [canonical, setCanonical] = useState("");
  const [alias, setAlias] = useState("");
  const [err, setErr] = useState<string | null>(null);
  if (!d.data) return null;
  const { new: fresh, missing, aliases } = d.data;
  const act = async (f: () => Promise<unknown>) => { setErr(null); try { await f(); d.reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось выполнить"); } };
  const open = missing.some((m) => m.used_in?.length);
  return (
    <details className="notice notice-slim notice-info" open={open}>
      <summary><b>Структура отчётов маркетплейсов</b> <span className="muted">новых полей: {fresh.filter((n) => !n.acknowledged).length} · пропавших: {missing.length} · псевдонимов: {aliases.length}</span></summary>
      <div className="notice-body">
        <p className="muted small">Маркетплейсы меняют колонки отчётов. Новые поля сразу доступны в формулах как поля данных. Если поле переименовано — задайте псевдоним, и нормализатор будет читать новое имя (данные пересчитаются при ближайшей загрузке).</p>
        {err && <Notice kind="error">{err}</Notice>}
        {fresh.length > 0 && <><b className="small">Новые поля</b><ul className="data-issues">{fresh.map((n) => <li key={n.id}>{n.field} <span className="muted">({n.endpoint}, с {formatDateTime(n.first_seen)})</span>{!n.acknowledged && <> <Button className="sm" onClick={() => act(() => api.post(`/admin/schema-drift/fields/${n.id}/ack`))}>Принято</Button></>}</li>)}</ul></>}
        {missing.length > 0 && <><b className="small">Пропали из свежих данных</b><ul className="data-issues">{missing.map((m) => <li key={m.id} data-sev={m.used_in?.length ? "error" : "info"}>{m.field} <span className="muted">({m.endpoint}, последний раз {formatDateTime(m.last_seen)})</span>{m.used_in?.length ? <> — используется в: {m.used_in.join(", ")}</> : null}</li>)}</ul></>}
        <b className="small">Псевдонимы (Wildberries)</b>
        <ul className="data-issues">{aliases.map((a) => <li key={a.id}>{a.canonical} ← {a.alias} <Button className="sm" onClick={() => act(() => api.del(`/admin/schema-drift/aliases/${a.id}`))}>Удалить</Button></li>)}</ul>
        <form className="form-two" aria-label="Новый псевдоним" onSubmit={(e) => { e.preventDefault(); void act(async () => { await api.post("/admin/schema-drift/aliases", { marketplace: "wildberries", canonical: canonical.trim(), alias: alias.trim() }); setCanonical(""); setAlias(""); }); }}>
          <label>Прежнее имя поля <input aria-label="Прежнее имя поля" value={canonical} onChange={(e) => setCanonical(e.target.value)} placeholder="vwNds" required /></label>
          <label>Новое имя у маркетплейса <input aria-label="Новое имя поля" value={alias} onChange={(e) => setAlias(e.target.value)} placeholder="ndsOnCommission" required /></label>
          <Button type="submit">Добавить псевдоним</Button>
        </form>
      </div>
    </details>
  );
}

export default function CalculationsTab() {
  const [report, setReport] = useState("wildberries");
  const base = `/admin/calculations/${report}`;
  const own = report !== "general";                                // у вкладки «Общие формулы» свой редактор
  const defs = useAsync(() => api.get<CalcDef[]>(`${base}/definitions`), [report], own);
  const fields = useAsync(() => api.get<CalcFieldInfo[]>(`${base}/fields`), [report], own);
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => { setDraft(null); setMsg(null); }, [report]);

  async function move(code: string, dir: -1 | 1) {
    const codes = (defs.data ?? []).map((d) => d.code);
    const i = codes.indexOf(code), j = i + dir;
    if (i < 0 || j < 0 || j >= codes.length) return;
    [codes[i], codes[j]] = [codes[j], codes[i]];
    try { await api.put(`${base}/order`, { codes }); defs.reload(); } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось изменить порядок" }); }
  }

  return (
    <>
      <Health />
      <SchemaDrift />
      <div className="mp-tabs" role="tablist" aria-label="Отчёт">
        {REPORTS.map((r) => <button key={r.id} role="tab" aria-selected={report === r.id} className={report === r.id ? "active" : ""} onClick={() => setReport(r.id)}>{r.color && <i className="sw" style={{ background: r.color }} />}{r.title}</button>)}
      </div>
      {report === "general" ? <GeneralTab onOpenReport={setReport} /> : <>
      <p className="muted small calc-intro">Все цифры в P&L и на дашборде считаются только по этим формулам — встроенных расчётов нет. Строки таблицы идут в том порядке, как в списке; параметры отображения
        (стиль, отступ, знаки, единицы) задаются в карточке поля. Загрузка данных от этих настроек не зависит.</p>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      <div className="calc-layout">
        <div className="calc-side">
        <Card title="Строки отчёта" actions={<Button variant="primary" onClick={() => { setMsg(null); setDraft({ ...blank }); }}>+ Новое поле</Button>}>
          {defs.loading && !defs.data && <Spinner />}
          {defs.error && <ErrorState message={defs.error} onRetry={defs.reload} />}
          {defs.data && defs.data.length === 0 && <EmptyState title="Строк пока нет" hint="Создайте заголовок раздела и первые показатели, например «Выручка»." />}
          <ul className="plain-list calc-list">
            {defs.data?.map((d, i) => (
              <li key={d.id} className={`${draft?.code === d.code && !draft.isNew ? "active" : ""} ${d.row_style === "header" ? "is-header" : ""}`} style={{ paddingLeft: d.level * 12 }}>
                <div className="calc-row-head">
                  <button className="link-btn" onClick={() => { setMsg(null); if (d.is_general) { setReport("general"); return; } setDraft(fromDef(d)); }}><b>{d.name}</b></button>
                  <span className="calc-move">
                    <button type="button" className="icon-btn" aria-label={`Выше: ${d.name}`} disabled={i === 0} onClick={() => move(d.code, -1)}>↑</button>
                    <button type="button" className="icon-btn" aria-label={`Ниже: ${d.name}`} disabled={i === defs.data!.length - 1} onClick={() => move(d.code, 1)}>↓</button>
                    <button type="button" className="icon-btn" aria-label={`Копировать: ${d.name}`} title="Копировать как новое поле" onClick={() => { setMsg(null); setDraft(fromDef(d, true)); }}>⧉</button>
                  </span>
                </div>
                <div className="calc-tags">
                  <span className="muted small">{d.row_style === "header" ? "заголовок раздела" : `{${d.code}}`} · v{d.version}</span>
                  {d.is_general && <Badge tone="accent">общее · вкладка «Общие формулы»</Badge>}{!d.is_active && <Badge>выключено</Badge>}{d.on_dashboard && <Badge tone="accent">виджет</Badge>}{d.in_chart && <Badge tone="neutral">по магазинам</Badge>}{d.in_combo && <Badge tone="neutral">сравнение</Badge>}{d.in_pie && <Badge tone="neutral">круговая</Badge>}{d.in_dynamics && <Badge tone="neutral">динамика</Badge>}{d.hidden && <Badge>служебное</Badge>}{(d.filters?.length ?? 0) > 0 && <Badge tone="warn">фильтры: {d.filters.length}</Badge>}
                </div>
                {d.expression && <div className="muted small calc-expr">{d.expression}</div>}
              </li>
            ))}
          </ul>
        </Card>
        <ReportFilters report={report} base={base} fields={fields.data ?? []} />
        </div>
        {draft && <Editor key={`${draft.code}|${draft.isNew}`} base={base} draft={draft} fields={fields.data ?? []} fieldsLoading={fields.loading}
          fieldsError={fields.error} defs={defs.data ?? []} orgs={orgs.data ?? []}
          onClose={() => setDraft(null)} onSaved={(t) => { setMsg({ kind: "ok", text: t }); setDraft(null); defs.reload(); }} />}
      </div>
      </>}
    </>
  );
}

/** Подсказка формулы от ИИ: только подставляет текст в редактор (ничего не сохраняет); проверка и публикация — как обычно. Скрыта, пока ИИ не включён. */
function AiFormula({ report, onFill }: { report: string; onFill: (r: { name: string; expression: string; output_type: CalcOutput }) => void }) {
  const st = useAsync(() => api.get<{ enabled: boolean; configured: boolean }>("/admin/ai/status"), []);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<{ explanation: string; valid: boolean; error: string | null } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (!st.data?.enabled || !st.data.configured) return null;
  async function go() {
    setBusy(true); setErr(null); setRes(null);
    try {
      const r = await api.post<{ name: string; expression: string; output_type: CalcOutput; explanation: string; valid: boolean; error: string | null }>("/admin/ai/formulas/suggest", { report, description: text });
      onFill({ name: r.name, expression: r.expression, output_type: r.output_type });
      setRes(r);
    } catch (e) { setErr(e instanceof ApiError ? e.message : "Не удалось получить ответ"); }
    setBusy(false);
  }
  return (
    <div className="ai-formula">
      <Field label="Опишите, что считать (ИИ предложит формулу)">
        <input value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} placeholder="Например: выручка по продажам без возвратов" aria-label="Описание формулы" />
      </Field>
      <Button type="button" className="sm" disabled={busy || text.trim().length < 5} onClick={go}>{busy ? "Думаю…" : "Подсказать формулу (ИИ)"}</Button>
      {err && <Notice kind="warn">{err}</Notice>}
      {res && <Notice kind={res.valid ? "info" : "warn"}>{res.valid ? "Формула подставлена в редактор — проверьте и сохраните как черновик. " : `ИИ не смог составить рабочую формулу (${res.error}); текст подставлен как заготовка. `}{res.explanation}</Notice>}
    </div>
  );
}

function Editor({ base, draft, fields, fieldsLoading, fieldsError, defs, orgs, onClose, onSaved }: {
  base: string; draft: Draft; fields: CalcFieldInfo[]; fieldsLoading: boolean; fieldsError: string | null; defs: CalcDef[]; orgs: Organization[];
  onClose: () => void; onSaved: (text: string) => void;
}) {
  const [d, setD] = useState<Draft>(draft);
  const set = (p: Partial<Draft>) => setD((x) => ({ ...x, ...p }));
  const [val, setVal] = useState<CalcValidation | null>(null);
  const [checking, setChecking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [org, setOrg] = useState("");
  const [impact, setImpact] = useState<{ changed: { code: string; name: string; edited: boolean; rows: Record<string, { old: string | null; new: string | null }> }[] } | null>(null);
  const [history, setHistory] = useState<CalcVersion[] | null>(null);
  const [note, setNote] = useState("");                                 // комментарий к версии (черновик и публикация)
  const [pending, setPending] = useState<{ payload: Record<string, unknown>; comment: string | null; updated_at: string } | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const today = isoDate(new Date());
  const header = d.row_style === "header";

  // проверка формулы на лету (с задержкой), чтобы ошибки были видны до сохранения
  useEffect(() => {
    if (header || !d.expression.trim()) { setVal(null); return; }
    setChecking(true);
    const t = setTimeout(async () => {
      try {
        setVal(await api.post<CalcValidation>(`${base}/validate`, {
          expression: d.expression, code: d.isNew ? undefined : d.code, output_type: d.output_type, filters: d.filters.filter((f) => f.field && f.value.trim()),
          org_id: org || undefined, date_from: org ? addDays(today, -29) : undefined, date_to: org ? today : undefined,
        }));
      } catch (x) { setVal({ ok: false, error: { message: x instanceof ApiError ? x.message : "Не удалось проверить", pos: null } }); }
      finally { setChecking(false); }
    }, 450);
    return () => clearTimeout(t);
  }, [d.expression, d.output_type, d.filters, org, base, header]); // eslint-disable-line react-hooks/exhaustive-deps

  function insert(text: string) {
    const el = area.current;
    const s = el?.selectionStart ?? d.expression.length, e = el?.selectionEnd ?? d.expression.length;
    set({ expression: d.expression.slice(0, s) + text + d.expression.slice(e) });
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(s + text.length, s + text.length); });
  }

  const shown = useMemo(() => fields.filter((f) => !q || f.key.toLowerCase().includes(q.toLowerCase()) || f.label.toLowerCase().includes(q.toLowerCase())), [fields, q]);
  const codeOk = /^[a-z][a-z0-9_]{0,63}$/.test(d.code);
  const canSave = !busy && codeOk && d.name.trim() !== "" && (header || (d.expression.trim() !== "" && (val?.ok === true || (!d.is_active && val === null))));
  const sample = formatCell("-1234.5", { ...displayOf(d), output_type: d.output_type });

  async function save() {
    setBusy(true); setErr(null);
    try {
      const disp = displayOf(d);
      const { output_type, ...display } = disp;
      const filters = header ? [] : d.filters.filter((f) => f.field && f.value.trim());
      if (d.isNew) await api.post(`${base}/definitions`, { code: d.code, name: d.name.trim(), expression: header ? "" : d.expression, output_type, is_active: d.is_active, ...display, filters });
      else await api.put(`${base}/definitions/${d.code}`, { name: d.name.trim(), expression: header ? "" : d.expression, output_type, is_active: d.is_active, display, filters, comment: note.trim() || undefined });
      onSaved(`Поле «${d.name.trim()}» сохранено`);
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось сохранить"); } finally { setBusy(false); }
  }
  useEffect(() => {
    setPending(null);
    if (d.isNew) return;
    api.get<typeof pending>(`${base}/definitions/${d.code}/draft`).then(setPending).catch(() => setPending(null));
  }, [base, d.code, d.isNew]);
  const body = () => {
    const { output_type, ...display } = displayOf(d);
    return { name: d.name.trim(), expression: header ? "" : d.expression, output_type, is_active: d.is_active, display, filters: header ? [] : d.filters.filter((f) => f.field && f.value.trim()), comment: note.trim() || undefined };
  };
  async function saveDraft() {
    setBusy(true); setErr(null);
    try { setPending(await api.put(`${base}/definitions/${d.code}/draft`, body())); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось сохранить черновик"); } finally { setBusy(false); }
  }
  async function publishDraft() {
    setBusy(true); setErr(null);
    try { await api.post(`${base}/definitions/${d.code}/draft/publish`, { comment: note.trim() || undefined }); onSaved(`Черновик «${d.name.trim()}» опубликован`); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось опубликовать"); } finally { setBusy(false); }
  }
  async function discardDraft() {
    try { await api.del(`${base}/definitions/${d.code}/draft`); setPending(null); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось отбросить"); }
  }
  function loadDraft() {
    if (!pending) return;
    const p = pending.payload as { name: string; expression: string; output_type: CalcOutput; is_active: boolean; display?: Partial<CalcDisplay>; filters?: CalcFilter[] };
    setD((x) => ({ ...x, name: p.name, expression: p.expression, output_type: p.output_type, is_active: p.is_active, ...(p.display ?? {}), filters: (p.filters ?? []).map((f) => ({ ...f })) }));
    setNote(pending.comment ?? "");
  }
  async function showImpact() {
    setErr(null);
    const to = new Date(), from = new Date(Date.now() - 90 * 86400_000), iso = (x: Date) => x.toISOString().slice(0, 10);
    try {
      const filters = d.filters.filter((f) => f.field && f.value.trim());
      setImpact(await api.post(`${base}/definitions/${d.code}/impact`, { org_id: org, date_from: iso(from), date_to: iso(to), granularity: "month", expression: d.expression, output_type: d.output_type, filters }));
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось рассчитать влияние"); }
  }
  async function remove() {
    if (!window.confirm(`Удалить «${d.name}»? История изменений сохранится.`)) return;
    setBusy(true); setErr(null);
    try { await api.del(`${base}/definitions/${d.code}`); onSaved(`Поле «${d.name}» удалено`); }
    catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось удалить"); } finally { setBusy(false); }
  }

  const errPos = val && !val.ok && val.error?.pos != null ? val.error.pos : null;
  return (
    <Card title={d.isNew ? "Новое поле" : `Поле «${draft.name}»`} className="calc-editor" actions={<Button variant="ghost" onClick={onClose}>Закрыть</Button>}>
      <div className="form-two">
        <Field label="Название"><input value={d.name} onChange={(e) => set({ name: e.target.value })} maxLength={200} placeholder="Выручка" /></Field>
        <Field label="Код">
          <input value={d.code} title="Латиница, цифры, _. Для ссылок из других формул: {код}" disabled={!d.isNew} onChange={(e) => set({ code: e.target.value })} maxLength={64} placeholder="revenue" aria-invalid={d.code !== "" && !codeOk} />
        </Field>
        <Field label="Вид строки"><select value={d.row_style} onChange={(e) => set({ row_style: e.target.value as RowStyle })}>{ROW_STYLES.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>
        {!header && <Field label="Тип значения"><select value={d.output_type} onChange={(e) => set({ output_type: e.target.value as CalcOutput })}>{OUTPUTS.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>}
      </div>

      {!header && <AiFormula report={base.split("/").pop()!} onFill={(r) => set({ expression: r.expression, output_type: r.output_type, name: d.name || r.name })} />}
      {!header && (
        <div className="calc-builder">
          <div>
            <Field label="Формула">
              <textarea ref={area} rows={5} value={d.expression} spellCheck={false} aria-label="Формула" aria-invalid={val?.ok === false}
                onChange={(e) => set({ expression: e.target.value })} placeholder='[retailPriceWithDisc] * [quantity]' />
            </Field>
            <div className="calc-ops" aria-label="Операции">
              {OPS.map((o) => <button key={o} type="button" className="chip" aria-label={`Вставить ${o}`} onClick={() => insert(OP_TEXT[o])}>{o}</button>)}
              {SNIPPETS.map((s) => <button key={s.label} type="button" className="chip" title={s.hint} onClick={() => insert(s.text)}>{s.label}</button>)}
              {defs.filter((x) => x.code !== d.code && x.is_active && x.row_style !== "header").length > 0 && (
                <select aria-label="Вставить расчётное поле" value="" onChange={(e) => { if (e.target.value) insert(`{${e.target.value}}`); }}>
                  <option value="">{"{ } расчётное поле…"}</option>
                  {defs.filter((x) => x.code !== d.code && x.is_active && x.row_style !== "header").map((x) => <option key={x.code} value={x.code}>{x.name} {`{${x.code}}`}</option>)}
                </select>
              )}
            </div>
            <div className="calc-status" role="status" aria-live="polite">
              {checking && <span className="muted small">Проверяем…</span>}
              {!checking && val?.ok && <Notice kind="ok">Формула корректна. {val.mode_hint}.{val.preview && (val.preview.error ? ` Предпросмотр: ${val.preview.error}` : ` Предпросмотр за 30 дней: ${formatCell(val.preview.value, displayOf(d)).text}`)}</Notice>}
              {!checking && val && !val.ok && <Notice kind="error">{val.error?.message}{errPos !== null && <> <span className="muted small">(символ {errPos + 1}: «{d.expression.slice(errPos, errPos + 12)}»)</span></>}</Notice>}
            </div>
            <Field label="Предпросмотр на данных организации" hint="Необязательно: покажет значение за последние 30 дней">
              <select value={org} onChange={(e) => setOrg(e.target.value)}><option value="">—</option>{orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
            </Field>
            <details className="calc-help"><summary>Как писать формулы</summary>
              <ul>
                <li><code>[поле]</code> — столбец данных; выбирайте поля справа. Десятичный разделитель — точка (<code>0.22</code>), аргументы функций разделяются запятой.</li>
                <li>Арифметика: <code>+ − * /</code> и скобки. Деление на ноль даёт «нет данных».</li>
                <li><b>Суммировать вручную не нужно.</b> Формула без функций суммирования считается построчно и суммируется: <code>[retailPriceWithDisc] * [quantity]</code>.</li>
                <li>Условная сумма: <code>SUMIFS([forPay], [docTypeName], "Продажа", [quantity], "&gt;0")</code>. Критерии: <code>"Продажа"</code>, <code>"&lt;&gt;Возврат"</code>, <code>"&gt;=10"</code>.</li>
                <li>Условие: <code>IF([forPay] &gt; 0, [forPay], 0)</code>; <code>SUM(IF(…))</code> — построчно, <code>IF(SUM([a]) &gt; 100, …)</code> — по итогам. Также ABS, ROUND, MIN, MAX, COUNT, COUNTIFS.</li>
                <li>Если есть SUMIFS/SUM/COUNT или <code>{"{код}"}</code>, голые столбцы заменяются суммами за период: <code>SUMIFS(…) - [deliveryService]</code>.</li>
                <li>Композиция: <code>{"{revenue}"} - {"{cost}"}</code> — ссылка на другое поле этого отчёта.</li>
              </ul>
            </details>
          </div>

          <aside className="calc-picker" aria-label="Поля отчёта">
            <Field label="Поля отчёта"><input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Поиск поля" aria-label="Поиск поля" /></Field>
            {fieldsLoading && <Spinner />}
            {fieldsError && <Notice kind="error">{fieldsError}</Notice>}
            <ul className="plain-list picker-list">
              {shown.map((f) => (
                <li key={f.key}>
                  <button type="button" className="picker-item" onClick={() => insert(`[${f.key}]`)} title={f.sample ? `Пример значения: ${f.sample}` : "В загруженных данных пока не встречалось"}>
                    <span className="picker-label">{f.label}</span>
                    <span className="muted small">{f.key !== f.label ? f.key : ""}</span>
                    <span className="picker-tags"><Badge tone={f.type === "number" ? "accent" : "neutral"}>{TYPE_TITLE[f.type]}</Badge>{!f.in_data && <Badge tone="warn" title="Поле известно из справочника, но в сохранённых данных ещё не найдено">нет в данных</Badge>}</span>
                  </button>
                </li>
              ))}
              {!fieldsLoading && shown.length === 0 && <li className="muted small">Ничего не найдено</li>}
            </ul>
          </aside>
        </div>
      )}

      {!header && <Filters base={base} fields={fields} filters={d.filters} onChange={(filters) => set({ filters })} />}

      <fieldset className="calc-display">
        <legend>Отображение</legend>
        <div className="form-grid cols calc-display-grid">
          <Field label="Отступ"><select value={d.level} onChange={(e) => set({ level: Number(e.target.value) })}>{[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n === 0 ? "Без отступа" : `Уровень ${n}`}</option>)}</select></Field>
          {!header && <>
            <Field label="Знаков после запятой"><select value={d.decimals ?? ""} onChange={(e) => set({ decimals: e.target.value === "" ? null : Number(e.target.value) })}><option value="">По типу</option>{[0, 1, 2, 3, 4].map((n) => <option key={n} value={n}>{n}</option>)}</select></Field>
            <Field label="Единица"><input value={d.unit ?? ""} maxLength={16} onChange={(e) => set({ unit: e.target.value })} placeholder="₽, шт., %" /></Field>
            <Field label="Отрицательные"><select value={d.negative_style} onChange={(e) => set({ negative_style: e.target.value as NegativeStyle })}>{NEG.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>
            <Field label="Цвет в диаграммах"><input type="color" value={d.color ?? "#4f7cff"} onChange={(e) => set({ color: e.target.value })} aria-label="Цвет в диаграммах" /></Field>
          </>}
        </div>
        <Field label="Подсказка при наведении"><input value={d.description ?? ""} maxLength={500} onChange={(e) => set({ description: e.target.value })} placeholder="Что означает показатель" /></Field>
        <div className="calc-checks">
          <label className="check"><input type="checkbox" checked={d.is_active} onChange={(e) => set({ is_active: e.target.checked })} /> Показывать в отчётах</label>
          {!header && <>
            <label className="check"><input type="checkbox" checked={d.show_total} onChange={(e) => set({ show_total: e.target.checked })} /> Колонка «Итого»</label>
            <label className="check"><input type="checkbox" checked={d.on_dashboard} onChange={(e) => set({ on_dashboard: e.target.checked })} /> Добавить значение в виджет</label>
            <label className="check"><input type="checkbox" checked={d.in_combo} onChange={(e) => set({ in_combo: e.target.checked })} /> Добавить в диаграмму сравнения</label>
            {d.in_combo && <label className="check"><input type="checkbox" checked={d.combo_line} onChange={(e) => set({ combo_line: e.target.checked })} /> Сравниваемый показатель — линией (иначе столбцами)</label>}
            <label className="check"><input type="checkbox" checked={d.in_pie} onChange={(e) => set({ in_pie: e.target.checked })} /> Добавить в круговую диаграмму</label>
            <label className="check"><input type="checkbox" checked={d.in_analytics} onChange={(e) => set({ in_analytics: e.target.checked })} /> Добавить в «Аналитику» (структура показателей)</label>
            <label className="check"><input type="checkbox" checked={d.hidden} onChange={(e) => set({ hidden: e.target.checked })} /> Служебное: не показывать в отчётах и диаграммах (только для расчётов)</label>
            <label className="check"><input type="checkbox" checked={d.in_dynamics} onChange={(e) => set({ in_dynamics: e.target.checked })} /> Добавить в диаграмму «Динамика»</label>
            <label className="check"><input type="checkbox" checked={d.in_chart} onChange={(e) => set({ in_chart: e.target.checked })} /> Добавить в диаграмму «по магазинам»</label>
          </>}
        </div>
        {!header && <p className="muted small">Диаграммы «по магазинам» и круговая строятся только по общим формулам (вкладка «Общие формулы»); остальные — и по формулам маркетплейса, если выбран он один.</p>}
        {!header && <p className="muted small calc-sample">Так будет выглядеть −1 234,5: <b className={sample.negative ? "neg" : ""}>{sample.text}</b></p>}
      </fieldset>

      {pending && <Notice kind="warn">Есть неопубликованный черновик от {formatDateTime(pending.updated_at)}{pending.comment ? `: ${pending.comment}` : ""}. Отчёты его пока не учитывают.{" "}
        <button type="button" className="link-btn" onClick={loadDraft}>Открыть в редакторе</button>{" "}
        <button type="button" className="link-btn" disabled={busy} onClick={publishDraft}>Опубликовать черновик</button>{" "}
        <button type="button" className="link-btn" onClick={discardDraft}>Отбросить</button></Notice>}
      {!d.isNew && !header && <Field label="Комментарий к версии"><input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder="Что и зачем меняете (необязательно)" /></Field>}
      {err && <Notice kind="error">{err}</Notice>}
      <div className="form-actions calc-actions">
        {!d.isNew && <Button variant="ghost" onClick={async () => { try { setHistory(await api.get<CalcVersion[]>(`${base}/definitions/${d.code}/versions`)); } catch (x) { setErr(x instanceof ApiError ? x.message : "Ошибка"); } }}>История изменений</Button>}
        {!d.isNew && <Button variant="danger" disabled={busy} onClick={remove}>Удалить</Button>}
        {!d.isNew && !header && <Button variant="ghost" disabled={!org || !d.expression.trim()} title={org ? undefined : "Выберите организацию в блоке предпросмотра"} onClick={showImpact}>Что изменится</Button>}
        {!d.isNew && !header && <Button disabled={!canSave} onClick={saveDraft} title="Не меняет отчёты, пока черновик не опубликован">Сохранить черновик</Button>}
        <Button variant="primary" disabled={!canSave} onClick={save}>{busy ? "Сохраняем…" : d.isNew ? "Сохранить" : "Опубликовать"}</Button>
      </div>
      {impact && (
        <Modal title="Что изменится в отчёте" onClose={() => setImpact(null)} wide>
          <p className="muted small">Организация выбрана в блоке предпросмотра, период — последние 90 дней по месяцам. Ничего не сохранено.</p>
          {impact.changed.length === 0 ? <Notice kind="ok">Значения за период не изменятся.</Notice> : (
            <div className="table-wrap"><table className="plain"><thead><tr><th>Показатель</th><th>Период</th><th className="num">Было</th><th className="num">Станет</th></tr></thead><tbody>
              {impact.changed.flatMap((c) => Object.entries(c.rows).map(([p, v]) => <tr key={c.code + p}><td>{c.name}{c.edited ? " (правка)" : ""}</td><td>{p === "total" ? "Итого" : p}</td><td className="num">{v.old ?? "—"}</td><td className="num">{v.new ?? "—"}</td></tr>))}
            </tbody></table></div>
          )}
        </Modal>
      )}
      {history && (
        <Modal title={`История: ${d.name}`} onClose={() => setHistory(null)} wide>
          <div className="table-wrap"><table className="plain"><thead><tr><th>Версия</th><th>Действие</th><th>Когда</th><th>Формула</th><th>Статус</th><th /></tr></thead><tbody>
            {history.map((h) => <tr key={h.version + h.action}><td>v{h.version}</td><td>{{ create: "создано", update: "изменено", delete: "удалено" }[h.action]}{h.comment && <div className="muted small">{h.comment}</div>}</td><td>{formatDateTime(h.changed_at)}</td><td className="small calc-expr">{h.expression}</td><td>{h.is_active ? "включено" : "выключено"}</td>
              <td>{h.action !== "delete" && <button type="button" className="link-btn" onClick={() => { setD((x) => ({ ...x, name: h.name, expression: h.expression, output_type: h.output_type, is_active: h.is_active, ...(h.display ?? {}), filters: (h.display?.filters ?? x.filters).map((f) => ({ ...f })) })); setHistory(null); setErr(null); }}>Вернуть в редактор</button>}</td></tr>)}
          </tbody></table></div>
        </Modal>
      )}
    </Card>
  );
}


/** Условия отбора строк данных для всей формулы (артикул, категория, бренд…): строки, не подходящие под них, в расчёт не попадают. */
function Filters({ base, fields, filters, onChange }: { base: string; fields: CalcFieldInfo[]; filters: CalcFilter[]; onChange: (f: CalcFilter[]) => void }) {
  const upd = (i: number, p: Partial<CalcFilter>) => onChange(filters.map((f, n) => (n === i ? { ...f, ...p } : f)));
  return (
    <fieldset className="calc-display calc-filters">
      <legend>Фильтры расчёта</legend>
      <p className="muted small">Расчёт учитывает только строки данных, подходящие под все условия. Например: артикул (SKU) или категория товара.</p>
      {filters.map((f, i) => (
        <div className="filter-row" key={i}>
          <select aria-label={`Поле фильтра ${i + 1}`} value={f.field} onChange={(e) => upd(i, { field: e.target.value, value: "" })}>
            <option value="">Поле…</option>
            {fields.map((x) => <option key={x.key} value={x.key}>{x.label}{x.label !== x.key ? ` (${x.key})` : ""}</option>)}
          </select>
          <select aria-label={`Условие фильтра ${i + 1}`} value={f.op} onChange={(e) => upd(i, { op: e.target.value as FilterOp })}>
            {FILTER_OPS.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}
          </select>
          <ValueInput base={base} index={i} filter={f} onChange={(value) => upd(i, { value })} />
          <button type="button" className="icon-btn" aria-label={`Убрать фильтр ${i + 1}`} onClick={() => onChange(filters.filter((_, n) => n !== i))}>×</button>
        </div>
      ))}
      <Button type="button" className="sm" disabled={filters.length >= 10} onClick={() => onChange([...filters, { field: "", op: "=", value: "" }])}>+ Добавить фильтр</Button>
    </fieldset>
  );
}

function ValueInput({ base, index, filter, onChange }: { base: string; index: number; filter: CalcFilter; onChange: (v: string) => void }) {
  const [options, setOptions] = useState<string[]>([]);
  const last = filter.op === "in" ? filter.value.split(";").pop()!.trim() : filter.value;
  useEffect(() => {
    if (!filter.field) { setOptions([]); return; }
    const t = setTimeout(() => { api.get<string[]>(`${base}/values`, { field: filter.field, q: filter.op === "in" || filter.op === "=" || filter.op === "<>" ? last : "" }).then(setOptions, () => setOptions([])); }, 250);
    return () => clearTimeout(t);
  }, [base, filter.field, filter.op, last]);
  const list = `fv-${index}`;
  return (
    <>
      <input aria-label={`Значение фильтра ${index + 1}`} list={list} value={filter.value} disabled={!filter.field} maxLength={500}
        placeholder={filter.op === "in" ? "значение; значение; …" : "значение"} onChange={(e) => onChange(e.target.value)} />
      <datalist id={list}>{options.map((o) => <option key={o} value={filter.op === "in" ? [...filter.value.split(";").slice(0, -1).map((x) => x.trim()), o].join("; ") : o} />)}</datalist>
    </>
  );
}


/** Фильтры отчёта: создаются здесь, а показываются в панели фильтров над дашбордом и P&L (Wildberries — фиолетовые, Ozon — синие).
 *  Выбранное значение ограничивает строки данных во всех расчётных значениях этого маркетплейса. */
function ReportFilters({ report, base, fields }: { report: string; base: string; fields: CalcFieldInfo[] }) {
  const list = useAsync(() => api.get<ReportFilterAdmin[]>(`${base}/filters`), [base]);
  const [form, setForm] = useState<{ id?: string; name: string; field: string; kind: ReportFilterKind; is_active: boolean } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setForm(null); setErr(null); }, [report]);

  async function save() {
    if (!form) return;
    setBusy(true); setErr(null);
    try {
      const body = { name: form.name.trim(), field: form.field, kind: form.kind, is_active: form.is_active };
      if (form.id) await api.put(`${base}/filters/${form.id}`, body); else await api.post(`${base}/filters`, body);
      setForm(null); list.reload();
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось сохранить"); } finally { setBusy(false); }
  }
  async function remove(f: ReportFilterAdmin) {
    if (!window.confirm(`Удалить фильтр «${f.name}»?`)) return;
    try { await api.del(`${base}/filters/${f.id}`); list.reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось удалить"); }
  }
  const label = (key: string) => { const f = fields.find((x) => x.key === key); return f && f.label !== f.key ? `${f.label} (${key})` : key; };

  return (
    <Card title="Фильтры отчёта" className="calc-filters-card" actions={<Button className="sm" onClick={() => { setErr(null); setForm({ name: "", field: "", kind: "select", is_active: true }); }}>+ Фильтр в панель</Button>}>
      <p className="muted small">Появляются в панели фильтров над линией и действуют на все значения дашборда и P&L этого маркетплейса.</p>
      {list.loading && !list.data && <Spinner />}
      {list.error && <ErrorState message={list.error} onRetry={list.reload} />}
      {list.data && list.data.length === 0 && !form && <p className="muted small">Фильтров пока нет.</p>}
      <ul className="plain-list">
        {list.data?.map((f) => (
          <li key={f.id} className="rf-row">
            <span className={`rf-chip rf-${f.report}`}>{f.name}</span>
            <span className="muted small rf-field">{label(f.field)} · {f.kind === "text" ? "поле ввода" : "список"}</span>
            {!f.is_active && <Badge>выключен</Badge>}
            <span className="calc-move">
              <button type="button" className="icon-btn" aria-label={`Изменить фильтр ${f.name}`} title="Изменить" onClick={() => { setErr(null); setForm({ id: f.id, name: f.name, field: f.field, kind: f.kind ?? "select", is_active: f.is_active }); }}>✎</button>
              <button type="button" className="icon-btn" aria-label={`Удалить фильтр ${f.name}`} title="Удалить" onClick={() => remove(f)}>×</button>
            </span>
          </li>
        ))}
      </ul>
      {form && (
        <form className="rf-form" onSubmit={(e) => { e.preventDefault(); save(); }} aria-label="Фильтр отчёта">
          <Field label="Название в панели"><input value={form.name} maxLength={80} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Категория" required /></Field>
          <Field label="Поле данных">
            <select value={form.field} onChange={(e) => setForm({ ...form, field: e.target.value })} required>
              <option value="">Выберите поле…</option>
              {fields.map((x) => <option key={x.key} value={x.key}>{x.label}{x.label !== x.key ? ` (${x.key})` : ""}</option>)}
            </select>
          </Field>
          <Field label="Тип фильтра" hint={form.kind === "text" ? "Пользователь вводит текст — отбираются строки, где значение поля содержит его (без учёта регистра)" : "Пользователь выбирает одно значение из списка"}>
            <select aria-label="Тип фильтра" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as ReportFilterKind })}>
              <option value="select">Список значений</option><option value="text">Поле ввода (поиск)</option>
            </select>
          </Field>
          <label className="check"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /> Показывать в панели фильтров</label>
          {err && <Notice kind="error">{err}</Notice>}
          <div className="form-actions"><Button type="button" onClick={() => setForm(null)}>Отмена</Button><Button type="submit" variant="primary" disabled={busy || !form.name.trim() || !form.field}>Сохранить</Button></div>
        </form>
      )}
      {!form && err && <Notice kind="error">{err}</Notice>}
    </Card>
  );
}
