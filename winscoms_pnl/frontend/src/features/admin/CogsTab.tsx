import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import type { CalcDisplay, NegativeStyle } from "../../api/types";
import { Button, Card, ErrorState, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatCell } from "../../utils/calcFormat";

interface Cogs { name: string; output_type: CalcDisplay["output_type"]; is_active: boolean; display: Omit<CalcDisplay, "output_type">; expressions: Record<string, string>; versions: Record<string, number | null> }
const MPS = [{ id: "wildberries", title: "Wildberries", hint: "Продажи — строки с docTypeName = «Продажа»; цена единицы — поле [_cost] из раздела «Себестоимость»." }, { id: "ozon", title: "Ozon", hint: "Количество проданных — [delivery_commission.quantity]; цена единицы — поле [_cost]." }];
const NEG: { id: NegativeStyle; title: string }[] = [{ id: "red", title: "Красным: −1 234" }, { id: "parens", title: "В скобках: (1 234)" }, { id: "plain", title: "Обычным: -1 234" }];

/** Единая метрика COGS: источник цен один на все магазины, поэтому название, отображение и участие в диаграммах задаются один раз.
 *  Различается только формула количества проданных единиц — у каждого маркетплейса свои поля данных. Поле {cogs} доступно в формулах обоих отчётов. */
export default function CogsTab() {
  const q = useAsync(() => api.get<Cogs>("/admin/calculations/cogs"), []);
  const [d, setD] = useState<Cogs | null>(null);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (q.data) setD(q.data); }, [q.data]);
  if (q.loading && !d) return <Spinner />;
  if (q.error) return <ErrorState message={q.error} onRetry={q.reload} />;
  if (!d) return null;
  const set = (p: Partial<Cogs["display"]>) => setD({ ...d, display: { ...d.display, ...p } });
  const sample = formatCell("-1234.5", { ...d.display, output_type: d.output_type });

  async function save() {
    setBusy(true); setMsg(null);
    try {
      const { unit, ...rest } = d!.display;
      const next = await api.put<Cogs>("/admin/calculations/cogs", { ...rest, unit: unit?.trim() || null, name: d!.name.trim(), output_type: d!.output_type, is_active: d!.is_active, expressions: d!.expressions });
      setD(next); setMsg({ kind: "ok", text: "COGS сохранён для всех маркетплейсов" });
    } catch (x) {
      const det = x instanceof ApiError ? (x.detail as { message?: string } | undefined) : undefined;
      setMsg({ kind: "error", text: det?.message ?? (x instanceof ApiError ? x.message : "Не удалось сохранить") });
    } finally { setBusy(false); }
  }

  return (
    <>
      <p className="muted small calc-intro">Себестоимость берётся из одного источника — раздела <Link to="/costs">«Себестоимость»</Link> — и одинакова по смыслу для всех магазинов и маркетплейсов,
        поэтому COGS — единая метрика: название, отображение и участие в виджетах и диаграммах задаются здесь один раз. Поле <code>{"{cogs}"}</code> можно использовать в формулах Wildberries и Ozon.
        В обычных вкладках оно только отображается. Считается по проданным единицам и только для артикулов, по которым были продажи.</p>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      <Card title="Единая метрика COGS" className="calc-editor cogs-card">
        <div className="form-two">
          <Field label="Название"><input value={d.name} maxLength={200} onChange={(e) => setD({ ...d, name: e.target.value })} /></Field>
          <Field label="Код"><input value="cogs" disabled /></Field>
          <Field label="Вид строки"><select value={d.display.row_style} onChange={(e) => set({ row_style: e.target.value as CalcDisplay["row_style"] })}><option value="normal">Обычная строка</option><option value="subtotal">Итоговая (жирная)</option><option value="memo">Справочная (серая, курсив)</option></select></Field>
          <Field label="Тип значения"><select value={d.output_type} onChange={(e) => setD({ ...d, output_type: e.target.value as Cogs["output_type"] })}><option value="currency">Деньги, ₽</option><option value="number">Число</option></select></Field>
        </div>
        <div className="cogs-formulas">
          {MPS.map((m) => (
            <Field key={m.id} label={`Формула · ${m.title}${d.versions[m.id] ? ` · v${d.versions[m.id]}` : ""}`}>
              <textarea rows={3} spellCheck={false} aria-label={`Формула COGS ${m.title}`} value={d.expressions[m.id] ?? ""} onChange={(e) => setD({ ...d, expressions: { ...d.expressions, [m.id]: e.target.value } })} />
              <span className="muted small">{m.hint}</span>
            </Field>
          ))}
        </div>
        <fieldset className="calc-display">
          <legend>Отображение</legend>
          <div className="form-grid cols calc-display-grid">
            <Field label="Отступ"><select value={d.display.level} onChange={(e) => set({ level: Number(e.target.value) })}>{[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n === 0 ? "Без отступа" : `Уровень ${n}`}</option>)}</select></Field>
            <Field label="Знаков после запятой"><select value={d.display.decimals ?? ""} onChange={(e) => set({ decimals: e.target.value === "" ? null : Number(e.target.value) })}><option value="">По типу</option>{[0, 1, 2, 3, 4].map((n) => <option key={n} value={n}>{n}</option>)}</select></Field>
            <Field label="Единица"><input value={d.display.unit ?? ""} maxLength={16} placeholder="₽, шт., %" onChange={(e) => set({ unit: e.target.value })} /></Field>
            <Field label="Отрицательные"><select value={d.display.negative_style} onChange={(e) => set({ negative_style: e.target.value as NegativeStyle })}>{NEG.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}</select></Field>
            <Field label="Цвет в диаграммах"><input type="color" aria-label="Цвет в диаграммах" value={d.display.color ?? "#e03131"} onChange={(e) => set({ color: e.target.value })} /></Field>
          </div>
          <Field label="Подсказка при наведении"><input value={d.display.description ?? ""} maxLength={500} onChange={(e) => set({ description: e.target.value })} /></Field>
          <div className="calc-checks">
            <label className="check"><input type="checkbox" checked={d.is_active} onChange={(e) => setD({ ...d, is_active: e.target.checked })} /> Показывать в отчётах</label>
            <label className="check"><input type="checkbox" checked={d.display.show_total} onChange={(e) => set({ show_total: e.target.checked })} /> Колонка «Итого»</label>
            <label className="check"><input type="checkbox" checked={d.display.on_dashboard} onChange={(e) => set({ on_dashboard: e.target.checked })} /> Добавить значение в виджет</label>
            <label className="check"><input type="checkbox" checked={d.display.in_combo} onChange={(e) => set({ in_combo: e.target.checked })} /> Добавить в диаграмму сравнения</label>
            {d.display.in_combo && <label className="check"><input type="checkbox" checked={d.display.combo_line} onChange={(e) => set({ combo_line: e.target.checked })} /> Сравниваемый показатель — линией</label>}
            <label className="check"><input type="checkbox" checked={d.display.in_pie} onChange={(e) => set({ in_pie: e.target.checked })} /> Добавить в круговую диаграмму</label>
            <label className="check"><input type="checkbox" checked={d.display.in_chart} onChange={(e) => set({ in_chart: e.target.checked })} /> Добавить в диаграмму «по магазинам»</label>
          </div>
          <p className="muted small calc-sample">Так будет выглядеть −1 234,5: <b className={sample.negative ? "neg" : ""}>{sample.text}</b></p>
        </fieldset>
        <div className="form-actions calc-actions"><Button variant="primary" disabled={busy || !d.name.trim()} onClick={save}>{busy ? "Сохраняем…" : "Сохранить для всех маркетплейсов"}</Button></div>
      </Card>
    </>
  );
}
