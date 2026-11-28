import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { CalcDef, CalcFieldInfo, CalcOutput, CalcValidation, CalcVersion, Organization } from "../../api/types";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Modal, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { addDays, formatDateTime, isoDate } from "../../utils/format";
import { formatCalc } from "../../components/CalcValues";

const REPORTS = [{ id: "wildberries", title: "Wildberries" }, { id: "ozon", title: "Ozon" }];
const OUTPUTS: { id: CalcOutput; title: string }[] = [
  { id: "number", title: "Число" }, { id: "integer", title: "Целое число" }, { id: "currency", title: "Деньги, ₽" }, { id: "percent", title: "Процент" },
];
const TYPE_TITLE = { number: "число", string: "текст", date: "дата" } as const;
const OPS = ["+", "−", "×", "÷", "(", ")"];
const OP_TEXT: Record<string, string> = { "+": " + ", "−": " - ", "×": " * ", "÷": " / ", "(": "(", ")": ")" };
const SNIPPETS = [
  { label: "SUMIF", text: 'SUMIF([сумма], [поле_критерия], "критерий")' },
  { label: "SUMIFS", text: 'SUMIFS([сумма], [поле1], "критерий1", [поле2], "критерий2")' },
  { label: "SUM", text: "SUM([поле1] * [поле2])" },
];

interface Draft { code: string; name: string; expression: string; output_type: CalcOutput; is_active: boolean; isNew: boolean; version?: number }
const empty: Draft = { code: "", name: "", expression: "", output_type: "number", is_active: true, isNew: true };

export default function CalculationsTab() {
  const [report, setReport] = useState("wildberries");
  const base = `/admin/calculations/${report}`;
  const defs = useAsync(() => api.get<CalcDef[]>(`${base}/definitions`), [report]);
  const fields = useAsync(() => api.get<CalcFieldInfo[]>(`${base}/fields`), [report]);
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => { setDraft(null); setMsg(null); }, [report]);

  return (
    <>
      <div className="mp-tabs" role="tablist" aria-label="Отчёт">
        {REPORTS.map((r) => <button key={r.id} role="tab" aria-selected={report === r.id} className={report === r.id ? "active" : ""} onClick={() => setReport(r.id)}>{r.title}</button>)}
      </div>
      <p className="muted small">Здесь задаётся, как считаются показатели отчёта и дашборда из сохранённых данных маркетплейса. Загрузка данных от этих настроек не зависит.
        Поля с кодами <code>revenue</code>, <code>logistics</code>, <code>profit</code> заменяют встроенные показатели «Выручка», «Логистика», «Прибыль» на дашборде; остальные показываются в блоке «Расчётные показатели».</p>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      <div className="calc-layout">
        <Card title="Расчётные поля" actions={<Button variant="primary" onClick={() => { setMsg(null); setDraft({ ...empty }); }}>+ Новое поле</Button>}>
          {defs.loading && !defs.data && <Spinner />}
          {defs.error && <ErrorState message={defs.error} onRetry={defs.reload} />}
          {defs.data && defs.data.length === 0 && <EmptyState title="Расчётов пока нет" hint="Создайте первое поле, например «Выручка»." />}
          <ul className="plain-list calc-list">
            {defs.data?.map((d) => (
              <li key={d.id} className={draft?.code === d.code ? "active" : ""}>
                <button className="link-btn" onClick={() => { setMsg(null); setDraft({ code: d.code, name: d.name, expression: d.expression, output_type: d.output_type, is_active: d.is_active, isNew: false, version: d.version }); }}>
                  <b>{d.name}</b>
                </button>{" "}
                <span className="muted small">{`{${d.code}}`} · v{d.version}</span> {!d.is_active && <Badge>выключено</Badge>}
                <div className="muted small calc-expr">{d.expression}</div>
              </li>
            ))}
          </ul>
        </Card>
        {draft && <Editor key={draft.code || "new"} report={report} base={base} draft={draft} fields={fields.data ?? []} fieldsLoading={fields.loading}
          fieldsError={fields.error} defs={defs.data ?? []} orgs={orgs.data ?? []}
          onClose={() => setDraft(null)} onSaved={(t) => { setMsg({ kind: "ok", text: t }); setDraft(null); defs.reload(); }} />}
      </div>
    </>
  );
}

function Editor({ report, base, draft, fields, fieldsLoading, fieldsError, defs, orgs, onClose, onSaved }: {
  report: string; base: string; draft: Draft; fields: CalcFieldInfo[]; fieldsLoading: boolean; fieldsError: string | null; defs: CalcDef[]; orgs: Organization[];
  onClose: () => void; onSaved: (text: string) => void;
}) {
  const [d, setD] = useState<Draft>(draft);
  const [val, setVal] = useState<CalcValidation | null>(null);
  const [checking, setChecking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [org, setOrg] = useState("");
  const [history, setHistory] = useState<CalcVersion[] | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const today = isoDate(new Date());

  // проверка формулы на лету (с задержкой), чтобы ошибки были видны до сохранения
  useEffect(() => {
    if (!d.expression.trim()) { setVal(null); return; }
    setChecking(true);
    const t = setTimeout(async () => {
      try {
        setVal(await api.post<CalcValidation>(`${base}/validate`, {
          expression: d.expression, code: d.isNew ? undefined : d.code, output_type: d.output_type,
          org_id: org || undefined, date_from: org ? addDays(today, -29) : undefined, date_to: org ? today : undefined,
        }));
      } catch (x) { setVal({ ok: false, error: { message: x instanceof ApiError ? x.message : "Не удалось проверить", pos: null } }); }
      finally { setChecking(false); }
    }, 450);
    return () => clearTimeout(t);
  }, [d.expression, d.output_type, org, base]); // eslint-disable-line react-hooks/exhaustive-deps

  function insert(text: string) {
    const el = area.current;
    const s = el?.selectionStart ?? d.expression.length, e = el?.selectionEnd ?? d.expression.length;
    const next = d.expression.slice(0, s) + text + d.expression.slice(e);
    setD({ ...d, expression: next });
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(s + text.length, s + text.length); });
  }

  const shown = useMemo(() => fields.filter((f) => !q || f.key.toLowerCase().includes(q.toLowerCase()) || f.label.toLowerCase().includes(q.toLowerCase())), [fields, q]);
  const codeOk = /^[a-z][a-z0-9_]{0,63}$/.test(d.code);
  const canSave = !busy && codeOk && d.name.trim() !== "" && d.expression.trim() !== "" && (val?.ok === true || (!d.is_active && val === null));

  async function save() {
    setBusy(true); setErr(null);
    try {
      if (d.isNew) await api.post(`${base}/definitions`, { code: d.code, name: d.name.trim(), expression: d.expression, output_type: d.output_type, is_active: d.is_active });
      else await api.put(`${base}/definitions/${d.code}`, { name: d.name.trim(), expression: d.expression, output_type: d.output_type, is_active: d.is_active });
      onSaved(`Поле «${d.name.trim()}» сохранено`);
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось сохранить"); } finally { setBusy(false); }
  }
  async function remove() {
    if (!window.confirm(`Удалить расчётное поле «${d.name}»? История изменений сохранится.`)) return;
    setBusy(true); setErr(null);
    try { await api.del(`${base}/definitions/${d.code}`); onSaved(`Поле «${d.name}» удалено`); }
    catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось удалить"); } finally { setBusy(false); }
  }

  const errPos = val && !val.ok && val.error?.pos != null ? val.error.pos : null;
  return (
    <Card title={d.isNew ? "Новое поле" : `Поле «${draft.name}»`} className="calc-editor" actions={<Button variant="ghost" onClick={onClose}>Закрыть</Button>}>
      <div className="form-two">
        <Field label="Название"><input value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} maxLength={200} placeholder="Выручка" /></Field>
        <Field label="Код" hint="Латиница, цифры, _. Для ссылок из других формул: {код}">
          <input value={d.code} disabled={!d.isNew} onChange={(e) => setD({ ...d, code: e.target.value })} maxLength={64} placeholder="revenue" aria-invalid={d.code !== "" && !codeOk} />
        </Field>
        <Field label="Тип значения"><select value={d.output_type} onChange={(e) => setD({ ...d, output_type: e.target.value as CalcOutput })}>{OUTPUTS.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>
        <label className="check"><input type="checkbox" checked={d.is_active} onChange={(e) => setD({ ...d, is_active: e.target.checked })} /> Использовать в отчётах и на дашборде</label>
      </div>

      <div className="calc-builder">
        <div>
          <Field label="Формула">
            <textarea ref={area} rows={5} value={d.expression} spellCheck={false} aria-label="Формула" aria-invalid={val?.ok === false}
              onChange={(e) => setD({ ...d, expression: e.target.value })} placeholder='[retailPriceWithDisc] * [quantity]' />
          </Field>
          <div className="calc-ops" aria-label="Операции">
            {OPS.map((o) => <button key={o} type="button" className="chip" aria-label={`Вставить ${o}`} onClick={() => insert(OP_TEXT[o])}>{o}</button>)}
            {SNIPPETS.map((s) => <button key={s.label} type="button" className="chip" onClick={() => insert(s.text)}>{s.label}</button>)}
            {defs.filter((x) => x.code !== d.code && x.is_active).length > 0 && (
              <select aria-label="Вставить расчётное поле" value="" onChange={(e) => { if (e.target.value) insert(`{${e.target.value}}`); }}>
                <option value="">{"{ } расчётное поле…"}</option>
                {defs.filter((x) => x.code !== d.code && x.is_active).map((x) => <option key={x.code} value={x.code}>{x.name} {`{${x.code}}`}</option>)}
              </select>
            )}
          </div>
          <div className="calc-status" role="status" aria-live="polite">
            {checking && <span className="muted small">Проверяем…</span>}
            {!checking && val?.ok && <Notice kind="ok">Формула корректна. {val.mode_hint}.{val.preview && (val.preview.error ? ` Предпросмотр: ${val.preview.error}` : ` Предпросмотр за 30 дней: ${formatCalc(val.preview.value, d.output_type)}`)}</Notice>}
            {!checking && val && !val.ok && <Notice kind="error">{val.error?.message}{errPos !== null && <> <span className="muted small">(символ {errPos + 1}: «{d.expression.slice(errPos, errPos + 12)}»)</span></>}</Notice>}
          </div>
          <Field label="Предпросмотр на данных организации" hint="Необязательно: покажет значение за последние 30 дней">
            <select value={org} onChange={(e) => setOrg(e.target.value)}><option value="">—</option>{orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
          </Field>
          <details className="calc-help"><summary>Как писать формулы</summary>
            <ul>
              <li><code>[поле]</code> — столбец данных. Выбирайте поля справа — вручную набирать ключи не нужно.</li>
              <li>Арифметика: <code>+ − * /</code> и скобки. Деление на ноль даёт «нет данных».</li>
              <li><b>Суммировать вручную не нужно.</b> Формула без функций считается построчно и суммируется: <code>[retailPriceWithDisc] * [quantity]</code>.</li>
              <li>Условная сумма: <code>SUMIFS([forPay], [docTypeName], "Продажа", [quantity], "&gt;0")</code>. Критерии: <code>"Продажа"</code>, <code>"&lt;&gt;Возврат"</code>, <code>"&gt;=10"</code>.</li>
              <li>Если в формуле есть функции или <code>{"{код}"}</code>, голые столбцы заменяются суммами за период: <code>SUMIFS(…) - [deliveryService]</code>.</li>
              <li>Композиция: <code>{"{revenue}"} - {"{cost}"}</code> — ссылка на другое расчётное поле отчёта.</li>
            </ul>
          </details>
        </div>

        <aside className="calc-picker" aria-label="Поля отчёта">
          <Field label="Поля отчёта"><input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Поиск по названию или ключу" aria-label="Поиск поля" /></Field>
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

      {err && <Notice kind="error">{err}</Notice>}
      <div className="form-actions calc-actions">
        {!d.isNew && <Button variant="ghost" onClick={async () => { try { setHistory(await api.get<CalcVersion[]>(`${base}/definitions/${d.code}/versions`)); } catch (x) { setErr(x instanceof ApiError ? x.message : "Ошибка"); } }}>История изменений</Button>}
        {!d.isNew && <Button variant="danger" disabled={busy} onClick={remove}>Удалить</Button>}
        <Button variant="primary" disabled={!canSave} onClick={save}>{busy ? "Сохраняем…" : "Сохранить"}</Button>
      </div>
      {history && (
        <Modal title={`История: ${d.name}`} onClose={() => setHistory(null)} wide>
          <div className="table-wrap"><table className="plain"><thead><tr><th>Версия</th><th>Действие</th><th>Когда</th><th>Формула</th><th>Статус</th></tr></thead><tbody>
            {history.map((h) => <tr key={h.version + h.action}><td>v{h.version}</td><td>{{ create: "создано", update: "изменено", delete: "удалено" }[h.action]}</td><td>{formatDateTime(h.changed_at)}</td><td className="small calc-expr">{h.expression}</td><td>{h.is_active ? "включено" : "выключено"}</td></tr>)}
          </tbody></table></div>
        </Modal>
      )}
    </Card>
  );
}
