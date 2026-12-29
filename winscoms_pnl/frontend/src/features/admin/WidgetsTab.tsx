import { FormEvent, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { WidgetKind } from "../../api/types";
import { Badge, Button, Card, EmptyState, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import type { GeneralField } from "./GeneralTab";

interface Widget { id: string; title: string; kind: WidgetKind; fields: string[]; wide: boolean; position: number; is_active: boolean }
export const KINDS: { id: WidgetKind; label: string; hint: string }[] = [
  { id: "combo", label: "Столбцы и линия по периодам", hint: "Каждый показатель — столбцы по периодам; процентные — линия. Видны итог, разбивка по маркетплейсам и магазинам." },
  { id: "pie", label: "Доли показателей", hint: "Кольцевая диаграмма: сектор — итог показателя за период (только положительные суммы, без процентов)." },
  { id: "stores", label: "Столбцы по магазинам", hint: "Для каждого магазина — выбранные показатели рядом (процентные не показываются)." },
];
const EMPTY = { id: "", title: "", kind: "combo" as WidgetKind, fields: [] as string[], wide: true, position: 0, is_active: true };

/** Блоки раздела «Аналитика»: вид диаграммы, поля, ширина, порядок. Значения считаются теми же формулами, что и дашборд. */
export default function WidgetsTab() {
  const list = useAsync(() => api.get<Widget[]>("/admin/analytics-widgets"), []);
  const fields = useAsync(() => api.get<GeneralField[]>("/admin/calculations/general"), []);
  const [f, setF] = useState(EMPTY);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const names = new Map((fields.data ?? []).map((x) => [x.code, x.name]));
  const run = async (fn: () => Promise<unknown>, ok: string) => { setMsg(null); try { await fn(); setMsg({ kind: "ok", text: ok }); list.reload(); return true; } catch (e) { setMsg({ kind: "error", text: e instanceof ApiError ? e.message : "Не удалось сохранить" }); return false; } };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    const body = { title: f.title, kind: f.kind, fields: f.fields, wide: f.wide, position: f.position, is_active: f.is_active };
    if (await run(() => (f.id ? api.put(`/admin/analytics-widgets/${f.id}`, body) : api.post("/admin/analytics-widgets", body)), f.id ? "Блок сохранён" : "Блок добавлен")) setF(EMPTY);
  };
  const toggle = (code: string) => setF({ ...f, fields: f.fields.includes(code) ? f.fields.filter((c) => c !== code) : [...f.fields, code] });
  const move = (w: Widget, d: number) => run(() => api.put(`/admin/analytics-widgets/${w.id}`, { ...w, position: w.position + d }), "Порядок изменён");

  return (
    <Card title="Блоки раздела «Аналитика»">
      <Notice kind="info">Добавляйте диаграммы по любым общим показателям. Порядок задаёт число «Порядок» (меньше — выше), ширина — на всю строку или в половину. Блок без данных за период не показывается.</Notice>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      {list.loading && !list.data && <Spinner />}
      {list.data && list.data.length === 0 && <EmptyState title="Своих блоков пока нет" hint="Создайте первый ниже: он появится в «Аналитике» у всех клиентов." />}
      {list.data && list.data.length > 0 && (
        <div className="table-wrap"><table className="plain" aria-label="Блоки аналитики">
          <thead><tr><th>Блок</th><th>Вид</th><th>Показатели</th><th className="num">Порядок</th><th /></tr></thead>
          <tbody>{list.data.map((w) => (
            <tr key={w.id}>
              <td>{w.title} {!w.is_active && <Badge tone="warn">скрыт</Badge>}{!w.wide && <span className="muted small"> · половина ширины</span>}</td>
              <td>{KINDS.find((k) => k.id === w.kind)?.label}</td>
              <td>{w.fields.map((c) => names.get(c) ?? c).join(", ")}</td>
              <td className="num">{w.position}</td>
              <td className="nowrap">
                <Button className="sm" aria-label={`Выше ${w.title}`} onClick={() => move(w, -1)}>↑</Button> <Button className="sm" aria-label={`Ниже ${w.title}`} onClick={() => move(w, 1)}>↓</Button>{" "}
                <Button className="sm" onClick={() => setF({ ...w })}>Изменить</Button>{" "}
                <Button variant="ghost" className="sm danger-text" onClick={() => { if (window.confirm(`Удалить блок «${w.title}»?`)) run(() => api.del(`/admin/analytics-widgets/${w.id}`), "Блок удалён"); }}>Удалить</Button></td>
            </tr>))}</tbody>
        </table></div>
      )}
      <form onSubmit={save} className="widget-form" aria-label="Блок аналитики">
        <h3>{f.id ? "Изменить блок" : "Новый блок"}</h3>
        <div className="form-grid cols">
          <Field label="Название"><input value={f.title} maxLength={120} required onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          <Field label="Вид диаграммы"><select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as WidgetKind })}>{KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}</select></Field>
          <Field label="Порядок"><input type="number" value={f.position} onChange={(e) => setF({ ...f, position: Number(e.target.value) || 0 })} /></Field>
        </div>
        <p className="muted small">{KINDS.find((k) => k.id === f.kind)?.hint}</p>
        <fieldset className="access-sections" aria-label="Показатели блока">
          {(fields.data ?? []).filter((x) => x.is_active).map((x) => <label key={x.code} className="check"><input type="checkbox" checked={f.fields.includes(x.code)} onChange={() => toggle(x.code)} /> {x.name}</label>)}
        </fieldset>
        <div className="check-row">
          <label className="check"><input type="checkbox" checked={f.wide} onChange={(e) => setF({ ...f, wide: e.target.checked })} /> На всю ширину</label>
          <label className="check"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Показывать клиентам</label>
        </div>
        <div className="form-actions">{f.id && <Button type="button" onClick={() => setF(EMPTY)}>Отмена</Button>}<Button type="submit" variant="primary" disabled={!f.title.trim() || f.fields.length === 0}>{f.id ? "Сохранить блок" : "Добавить блок"}</Button></div>
      </form>
    </Card>
  );
}
