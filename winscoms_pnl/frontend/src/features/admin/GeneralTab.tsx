import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { CalcDef, CalcFieldInfo, CalcDisplay, CalcOutput, CalcValidation, NegativeStyle } from "../../api/types";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatCell } from "../../utils/calcFormat";

export interface GeneralField { code: string; name: string; output_type: CalcOutput; is_active: boolean; position: number; display: Omit<CalcDisplay, "output_type">; expressions: Record<string, string>; versions: Record<string, number> }
export const MPS = [{ id: "wildberries", title: "Wildberries", color: "#a23ee6" }, { id: "ozon", title: "Ozon", color: "#1d6bff" }] as const;
const NEG: { id: NegativeStyle; title: string }[] = [{ id: "red", title: "Красным: −1 234" }, { id: "parens", title: "В скобках: (1 234)" }, { id: "plain", title: "Обычным: -1 234" }];
const OUTPUTS: { id: CalcOutput; title: string }[] = [{ id: "currency", title: "Деньги, ₽" }, { id: "number", title: "Число" }, { id: "integer", title: "Целое число" }, { id: "percent", title: "Процент" }];

interface Draft { isNew: boolean; code: string; name: string; output_type: CalcOutput; is_active: boolean; display: GeneralField["display"]; expressions: Record<string, string>; same: boolean }
const blank = (): Draft => ({
  isNew: true, code: "", name: "", output_type: "currency", is_active: true, expressions: { wildberries: "", ozon: "" }, same: false,
  display: { row_style: "normal", level: 0, decimals: null, unit: "₽", negative_style: "red", show_total: true, description: null, color: null, on_dashboard: false, in_chart: false, in_combo: false, combo_line: false, in_pie: false, in_analytics: false, in_dynamics: false, hidden: false },
});
const fromField = (f: GeneralField): Draft => ({ isNew: false, code: f.code, name: f.name, output_type: f.output_type, is_active: f.is_active, display: { ...f.display }, expressions: { wildberries: "", ozon: "", ...f.expressions },
  same: !!f.expressions.wildberries && f.expressions.wildberries === f.expressions.ozon });

/** «Общие формулы»: показатели, которые считаются по всем маркетплейсам и суммируются в итоги по магазинам (дашборд, P&L «Все»).
 *  Название и отображение общие; формула — у каждого маркетплейса своя, потому что поля данных разные. В формуле можно ссылаться на столбцы данных
 *  и на расчётные поля этого маркетплейса {код} — так общий показатель связывается с расчётами конкретного маркетплейса. */
export default function GeneralTab({ onOpenReport }: { onOpenReport?: (report: string) => void }) {
  const list = useAsync(() => api.get<GeneralField[]>("/admin/calculations/general"), []);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const fail = (x: unknown, fallback: string) => setMsg({ kind: "error", text: x instanceof ApiError ? x.message : fallback });

  async function move(code: string, dir: -1 | 1) {
    const codes = (list.data ?? []).map((f) => f.code);
    const i = codes.indexOf(code), j = i + dir;
    if (i < 0 || j < 0 || j >= codes.length) return;
    [codes[i], codes[j]] = [codes[j], codes[i]];
    try { await api.put("/admin/calculations/general-order", { codes }); list.reload(); } catch (x) { fail(x, "Не удалось изменить порядок"); }
  }

  return (
    <>
      <p className="muted small calc-intro">Общие формулы задают показатели, которые считаются по <b>всем</b> магазинам: «Выручка», «Прибыль», «Логистика». Дашборд и P&L «Все маркетплейсы» показывают сумму по маркетплейсам,
        а фильтры по магазину и маркетплейсу выбирают, чьи данные в неё входят. Формула у каждого маркетплейса своя — в ней можно использовать столбцы данных или расчёты этого маркетплейса
        (<code>{"{код}"}</code>) из его вкладки. Вкладки <span className="mp-dot wb" />Wildberries и <span className="mp-dot oz" />Ozon остаются для показателей и фильтров, нужных только одному маркетплейсу.</p>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      <div className="calc-layout">
        <div className="calc-side">
          <Card title="Общие строки" actions={<Button variant="primary" onClick={() => { setMsg(null); setDraft(blank()); }}>+ Новое поле</Button>}>
            {list.loading && !list.data && <Spinner />}
            {list.error && <ErrorState message={list.error} onRetry={list.reload} />}
            {list.data && list.data.length === 0 && <EmptyState title="Общих формул пока нет" hint="Создайте, например, «Выручка» и задайте формулу для каждого маркетплейса." />}
            <ul className="plain-list calc-list">
              {list.data?.map((f, i) => (
                <li key={f.code} className={`${draft?.code === f.code && !draft.isNew ? "active" : ""} ${f.display.row_style === "header" ? "is-header" : ""}`} style={{ paddingLeft: f.display.level * 12 }}>
                  <div className="calc-row-head">
                    <button className="link-btn" onClick={() => { setMsg(null); setDraft(fromField(f)); }}><b>{f.name}</b></button>
                    <span className="calc-move">
                      <button type="button" className="icon-btn" aria-label={`Выше: ${f.name}`} disabled={i === 0} onClick={() => move(f.code, -1)}>↑</button>
                      <button type="button" className="icon-btn" aria-label={`Ниже: ${f.name}`} disabled={i === list.data!.length - 1} onClick={() => move(f.code, 1)}>↓</button>
                    </span>
                  </div>
                  <div className="calc-tags">
                    <span className="muted small">{f.display.row_style === "header" ? "заголовок раздела" : `{${f.code}}`}</span>
                    {MPS.filter((m) => f.expressions[m.id]).map((m) => <span key={m.id} className={`mp-chip ${m.id === "ozon" ? "oz" : "wb"}`}>{m.title}</span>)}
                    {!f.is_active && <Badge>выключено</Badge>}{f.display.on_dashboard && <Badge tone="accent">виджет</Badge>}{f.display.in_chart && <Badge tone="neutral">по магазинам</Badge>}{f.display.in_combo && <Badge tone="neutral">сравнение</Badge>}{f.display.in_pie && <Badge tone="neutral">круговая</Badge>}{f.display.in_dynamics && <Badge tone="neutral">динамика</Badge>}{f.display.hidden && <Badge>служебное</Badge>}
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        </div>
        {draft && <GeneralEditor key={`${draft.code}|${draft.isNew}`} draft={draft} onOpenReport={onOpenReport} onClose={() => setDraft(null)}
          onSaved={(t) => { setMsg({ kind: "ok", text: t }); setDraft(null); list.reload(); }} />}
      </div>
    </>
  );
}

function GeneralEditor({ draft, onClose, onSaved, onOpenReport }: { draft: Draft; onClose: () => void; onSaved: (text: string) => void; onOpenReport?: (report: string) => void }) {
  const [d, setD] = useState<Draft>(draft);
  const [err, setErr] = useState<string | null>(null);
  const errRef = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const [checks, setChecks] = useState<Record<string, CalcValidation | "busy">>({});
  const set = (p: Partial<Draft["display"]>) => setD((x) => ({ ...x, display: { ...x.display, ...p } }));
  const header = d.display.row_style === "header";
  const sample = formatCell("-1234.5", { ...d.display, output_type: d.output_type });
  const defs = useAsync(() => Promise.all(MPS.map((m) => api.get<CalcDef[]>(`/admin/calculations/${m.id}/definitions`))), []);
  const own = useMemo(() => {
    const per = Object.fromEntries(MPS.map((m, i) => [m.id, (defs.data?.[i] ?? []).filter((x) => x.row_style !== "header" && x.code !== d.code)]));
    return d.same ? { ...per, wildberries: [...per.wildberries, ...(per.ozon ?? []).filter((x) => !per.wildberries.some((y) => y.code === x.code))] } : per;     // одна формула для всех: коды обоих маркетплейсов
  }, [defs.data, d.code, d.same]);
  const cat = useAsync(() => Promise.all(MPS.map((m) => api.get<CalcFieldInfo[]>(`/admin/calculations/${m.id}/fields`))), []);      // поля исходных данных каждого маркетплейса
  const [q, setQ] = useState("");
  const raw = (mp: string) => (d.same ? MPS.flatMap((m, i) => (cat.data?.[i] ?? []).map((f) => ({ ...f, from: m.title }))) : (cat.data?.[MPS.findIndex((m) => m.id === mp)] ?? [])).filter((f) => !q || f.key.toLowerCase().includes(q.toLowerCase()) || f.label.toLowerCase().includes(q.toLowerCase())).filter((f, i, a) => a.findIndex((x) => x.key === f.key) === i).slice(0, 12);
  const expr = (mp: string) => (d.same ? d.expressions.wildberries : d.expressions[mp]) ?? "";
  useEffect(() => { setChecks({}); }, [d.expressions, d.same]);
  useEffect(() => { if (err) errRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" }); }, [err]);       // ошибка у кнопки «Сохранить» всегда в поле зрения

  const setExpr = (mp: string, v: string) => setD((x) => ({ ...x, expressions: { ...x.expressions, [mp]: v } }));
  const append = (mp: string, text: string) => setExpr(mp, `${d.expressions[mp] ?? ""}${d.expressions[mp] && !/[\s(+\-*/]$/.test(d.expressions[mp]) ? " " : ""}${text}`);
  const insert = (mp: string, code: string) => append(mp, `{${code}}`);
  const same = (mp: string) => (own[mp] ?? []).filter((x) => x.expression.trim() && x.expression.trim() === expr(mp).trim());        // та же формула уже есть в расчётах маркетплейса — риск дубля в отчёте

  async function check(mp: string) {
    setChecks((c) => ({ ...c, [mp]: "busy" }));
    try { const v = await api.post<CalcValidation>(`/admin/calculations/${mp}/validate`, { expression: expr(mp), code: d.isNew ? undefined : d.code, output_type: d.output_type }); setChecks((c) => ({ ...c, [mp]: v })); }
    catch (x) { setChecks((c) => ({ ...c, [mp]: { ok: false, error: { message: x instanceof ApiError ? x.message : "Не удалось проверить", pos: null } } })); }
  }

  async function save() {
    setBusy(true); setErr(null);
    try {
      const { unit, ...rest } = d.display;
      const expressions = header ? {} : Object.fromEntries(MPS.map((m) => [m.id, expr(m.id).trim()]).filter(([, v]) => v));
      const body = { ...rest, unit: unit?.trim() || null, name: d.name.trim(), output_type: d.output_type, is_active: d.is_active, expressions, ...(d.isNew ? { code: d.code.trim() } : {}) };
      if (d.isNew) await api.post("/admin/calculations/general", body); else await api.put(`/admin/calculations/general/${d.code}`, body);
      onSaved(`Общее поле «${d.name.trim()}» сохранено для: ${header ? "всех маркетплейсов" : MPS.filter((m) => expr(m.id).trim()).map((m) => m.title).join(", ")}`);
    } catch (x) {
      const det = x instanceof ApiError ? (x.detail as { message?: string } | undefined) : undefined;
      setErr(det?.message ?? (x instanceof ApiError ? x.message : "Не удалось сохранить"));
    } finally { setBusy(false); }
  }
  async function remove() {
    if (!window.confirm(`Удалить общее поле «${d.name}» из всех маркетплейсов? История изменений сохранится.`)) return;
    setBusy(true); setErr(null);
    try { await api.del(`/admin/calculations/general/${d.code}`); onSaved(`Общее поле «${d.name}» удалено`); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось удалить"); setBusy(false); }
  }

  const valid = d.name.trim() && (!d.isNew || d.code.trim()) && (header || MPS.some((m) => expr(m.id).trim()));
  return (
    <Card title={d.isNew ? "Новое общее поле" : `Общее поле: ${d.name}`} className="calc-editor general-editor" actions={<Button onClick={onClose}>Закрыть</Button>}>
      <div className="form-two">
        <Field label="Название"><input value={d.name} maxLength={200} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
        <Field label="Код (для ссылок {код})"><input value={d.code} disabled={!d.isNew} maxLength={64} placeholder="revenue" onChange={(e) => setD({ ...d, code: e.target.value.toLowerCase() })} /></Field>
        <Field label="Вид строки"><select value={d.display.row_style} onChange={(e) => set({ row_style: e.target.value as CalcDisplay["row_style"] })}>
          <option value="normal">Обычная строка</option><option value="subtotal">Итоговая (жирная)</option><option value="memo">Справочная (серая, курсив)</option><option value="header">Заголовок раздела (без формулы)</option></select></Field>
        <Field label="Тип значения"><select value={d.output_type} onChange={(e) => setD({ ...d, output_type: e.target.value as CalcOutput })}>{OUTPUTS.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>
      </div>
      {!header && (
        <div className="general-formulas">
          <label className="check"><input type="checkbox" checked={d.same} onChange={(e) => setD({ ...d, same: e.target.checked })} /> Одна формула для всех маркетплейсов <span className="muted small">(ссылки <code>{"{код}"}</code> должны быть у обоих; если у маркетплейсов разные расходы — снимите галочку)</span></label>
          <input type="search" className="raw-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Поиск по полям данных (выручка, комиссия, количество…)" aria-label="Поиск поля данных" />
          {MPS.filter((m) => !d.same || m.id === "wildberries").map((m) => {
            const chk = checks[m.id];
            return (
              <div key={m.id} className={`formula-block ${m.id === "ozon" ? "oz" : "wb"}`}>
                <div className="formula-head"><span className="formula-title"><i className="sw" style={{ background: m.color }} />{d.same ? "Все маркетплейсы" : m.title}</span>
                  <span className="muted small">{!d.same && !expr(m.id).trim() ? "без формулы — маркетплейс в итог не входит" : ""}</span>
                  <button type="button" className="link-btn" disabled={!expr(m.id).trim() || chk === "busy"} onClick={() => check(m.id)}>Проверить</button></div>
                <textarea rows={3} spellCheck={false} aria-label={`Формула ${m.title}`} value={expr(m.id)} onChange={(e) => setExpr(d.same ? "wildberries" : m.id, e.target.value)} />
                {chk && chk !== "busy" && (chk.ok ? <span className="ok-text small">✓ Формула верна{chk.mode_hint ? ` · ${chk.mode_hint}` : ""}</span> : <span className="field-error">{chk.error?.message}</span>)}
                <div className="formula-links">
                  <span className="muted small">Расчёты {d.same ? "Wildberries и Ozon" : m.title}:</span>
                  {(own[m.id] ?? []).slice(0, 14).map((x) => <button key={x.code} type="button" className="chip" title={x.name} onClick={() => insert(d.same ? "wildberries" : m.id, x.code)}>{`{${x.code}}`}</button>)}
                  {onOpenReport && <button type="button" className="link-btn small" onClick={() => onOpenReport(m.id)}>открыть вкладку</button>}
                </div>
                <div className="formula-links" aria-label={`Поля данных ${m.title}`}>
                  <span className="muted small">Поля данных {d.same ? "Wildberries и Ozon" : m.title}:</span>
                  {raw(d.same ? "wildberries" : m.id).map((f) => <button key={f.key} type="button" className="chip" title={f.label} onClick={() => append(d.same ? "wildberries" : m.id, `[${f.key}]`)}>{`[${f.key}]`}</button>)}
                </div>
                {same(d.same ? "wildberries" : m.id).length > 0 && <p className="warn-text small">Такая же формула уже есть в расчётах {d.same ? "Wildberries" : m.title}: «{same(d.same ? "wildberries" : m.id)[0].name}». Чтобы значение не дублировалось в отчёте, удалите то поле или сошлитесь на него: <code>{`{${same(d.same ? "wildberries" : m.id)[0].code}}`}</code>.</p>}
              </div>
            );
          })}
        </div>
      )}
      <fieldset className="calc-display">
        <legend>Отображение</legend>
        <div className="form-grid cols calc-display-grid">
          <Field label="Отступ"><select value={d.display.level} onChange={(e) => set({ level: Number(e.target.value) })}>{[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n === 0 ? "Без отступа" : `Уровень ${n}`}</option>)}</select></Field>
          <Field label="Знаков после запятой"><select value={d.display.decimals ?? ""} onChange={(e) => set({ decimals: e.target.value === "" ? null : Number(e.target.value) })}><option value="">По типу</option>{[0, 1, 2, 3, 4].map((n) => <option key={n} value={n}>{n}</option>)}</select></Field>
          <Field label="Единица"><input value={d.display.unit ?? ""} maxLength={16} placeholder="₽, шт., %" onChange={(e) => set({ unit: e.target.value })} /></Field>
          <Field label="Отрицательные"><select value={d.display.negative_style} onChange={(e) => set({ negative_style: e.target.value as NegativeStyle })}>{NEG.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>
          <Field label="Цвет в диаграммах"><input type="color" aria-label="Цвет в диаграммах" value={d.display.color ?? "#4f7cff"} onChange={(e) => set({ color: e.target.value })} /></Field>
        </div>
        <Field label="Подсказка при наведении"><input value={d.display.description ?? ""} maxLength={500} onChange={(e) => set({ description: e.target.value })} /></Field>
        {!header && (
          <div className="calc-checks">
            <label className="check"><input type="checkbox" checked={d.is_active} onChange={(e) => setD({ ...d, is_active: e.target.checked })} /> Показывать в отчётах</label>
            <label className="check"><input type="checkbox" checked={d.display.show_total} onChange={(e) => set({ show_total: e.target.checked })} /> Колонка «Итого»</label>
            <label className="check"><input type="checkbox" checked={d.display.on_dashboard} onChange={(e) => set({ on_dashboard: e.target.checked })} /> Добавить значение в виджет</label>
            <label className="check"><input type="checkbox" checked={d.display.in_combo} onChange={(e) => set({ in_combo: e.target.checked })} /> Добавить в диаграмму сравнения</label>
            {d.display.in_combo && <label className="check"><input type="checkbox" checked={d.display.combo_line} onChange={(e) => set({ combo_line: e.target.checked })} /> Сравниваемый показатель — линией</label>}
            <label className="check"><input type="checkbox" checked={d.display.in_pie} onChange={(e) => set({ in_pie: e.target.checked })} /> Добавить в круговую диаграмму</label>
            <label className="check"><input type="checkbox" checked={d.display.in_analytics} onChange={(e) => set({ in_analytics: e.target.checked })} /> Добавить в «Аналитику» (структура показателей)</label>
            <label className="check"><input type="checkbox" checked={d.display.hidden} onChange={(e) => set({ hidden: e.target.checked })} /> Служебное: не показывать в отчётах и диаграммах (только для расчётов)</label>
            <label className="check"><input type="checkbox" checked={d.display.in_dynamics} onChange={(e) => set({ in_dynamics: e.target.checked })} /> Добавить в диаграмму «Динамика»</label>
            <label className="check"><input type="checkbox" checked={d.display.in_chart} onChange={(e) => set({ in_chart: e.target.checked })} /> Добавить в диаграмму «по магазинам»</label>
          </div>
        )}
        {!header && <p className="muted small calc-sample">Так будет выглядеть −1 234,5: <b className={sample.negative ? "neg" : ""}>{sample.text}</b></p>}
      </fieldset>
      <div ref={errRef} className="save-error">{err && <Notice kind="error">{err}</Notice>}</div>
      <div className="form-actions calc-actions">
        <Button variant="primary" disabled={busy || !valid} onClick={save}>{busy ? "Сохраняем…" : "Сохранить для всех маркетплейсов"}</Button>
        {!d.isNew && <Button variant="danger" disabled={busy} onClick={remove}>Удалить</Button>}
      </div>
    </Card>
  );
}
