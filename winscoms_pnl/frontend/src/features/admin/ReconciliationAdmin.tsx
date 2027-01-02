import { Fragment, useState } from "react";
import { api, ApiError } from "../../api/client";
import { Button, Card, ErrorState, Modal, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatDateTime } from "../../utils/format";

type Source = "wb_report" | "ozon_balance";
interface Rule { id: number; source: Source; code: string; title: string; kind: "compare" | "info" | "list"; theirs_path: string; agg: "number" | "sum" | "text"; ours_kind: "none" | "raw_sum" | "entry_sum" | "accrual_sum"; ours_ref: string | null; theirs_abs: boolean; ours_abs: boolean; tolerance: string | number; hint: string | null; enabled: boolean; position: number }
interface Catalog { paths: { path: string; type: string; sample: string | null; count: number }[]; raw_fields: string[]; line_types: string[]; accrual_classes?: string[] }
interface Summary { id: number; org: string; account: string; account_id: string; external_id: string; period_from: string; period_to: string; fetched_at: string; excluded: boolean; payload: unknown }
interface Rec { id: number; source_id: number; payload: Record<string, unknown>; entry_date: string | null; category: string | null; status: string | null }

const SRC: Record<Source, string> = { wb_report: "Wildberries — отчёты", ozon_balance: "Ozon — баланс" };
const KIND = { compare: "Сравнение", info: "Показать", list: "Список" } as const;
const OURS = { none: "—", raw_sum: "Сумма поля строк отчёта", accrual_sum: "Начисления Ozon по статьям", entry_sum: "Сумма по типам нормализации" } as const;
const blank = (source: Source): Omit<Rule, "id" | "position"> => ({ source, code: "", title: "", kind: "compare", theirs_path: "", agg: "number", ours_kind: "raw_sum", ours_ref: "", theirs_abs: false, ours_abs: false, tolerance: "1.00", hint: "", enabled: true });

function RuleForm({ initial, id, onClose, onSaved }: { initial: Omit<Rule, "id" | "position">; id: number | null; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState(initial);
  const [err, setErr] = useState<string | null>(null);
  const cat = useAsync(() => api.get<Catalog>("/admin/reconciliation/catalog", { source: f.source }), [f.source]);
  const set = (p: Partial<typeof f>) => setF((v) => ({ ...v, ...p }));
  async function save(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    const body = { ...f, ours_ref: f.ours_kind === "none" ? null : f.ours_ref, hint: f.hint || null, tolerance: String(f.tolerance).replace(",", ".") };
    try { if (id) await api.put(`/admin/reconciliation/rules/${id}`, body); else await api.post("/admin/reconciliation/rules", body); onSaved(); onClose(); }
    catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось сохранить"); }
  }
  const oursList = f.ours_kind === "raw_sum" ? cat.data?.raw_fields : f.ours_kind === "accrual_sum" ? cat.data?.accrual_classes : cat.data?.line_types;
  return (
    <Modal title={id ? "Правило сверки" : "Новое правило сверки"} onClose={onClose}>
      <form className="form-grid" onSubmit={save} aria-label="Правило сверки">
        {err && <Notice kind="error">{err}</Notice>}
        <fieldset className="form-section"><legend>Правило</legend>
        <div className="form-two">
        <label>Источник <select aria-label="Источник" value={f.source} disabled={!!id} onChange={(e) => set({ source: e.target.value as Source, ours_kind: e.target.value === "ozon_balance" && f.ours_kind === "raw_sum" ? "entry_sum" : f.ours_kind })}>{(Object.keys(SRC) as Source[]).map((s) => <option key={s} value={s}>{SRC[s]}</option>)}</select></label>
        <label>Что делать <select aria-label="Тип правила" value={f.kind} onChange={(e) => set({ kind: e.target.value as Rule["kind"], ours_kind: e.target.value === "compare" && f.ours_kind === "none" ? "raw_sum" : f.ours_kind })}>{(Object.keys(KIND) as (keyof typeof KIND)[]).map((k) => <option key={k} value={k}>{KIND[k]}</option>)}</select></label>
        </div>
        <div className="form-two">
          <label>Код <input aria-label="Код" value={f.code} disabled={!!id} onChange={(e) => set({ code: e.target.value })} required pattern="[A-Za-z0-9_]+" /></label>
          <label>Название в отчёте <input aria-label="Название" value={f.title} onChange={(e) => set({ title: e.target.value })} required /></label>
        </div>
        </fieldset>
        <fieldset className="form-section"><legend>Данные маркетплейса</legend>
        <label>Путь в сводке маркетплейса
          <input aria-label="Путь в сводке" list="recon-paths" value={f.theirs_path} onChange={(e) => set({ theirs_path: e.target.value })} required placeholder="cashflows.sales.amount" />
          <datalist id="recon-paths">{cat.data?.paths.map((p) => <option key={p.path} value={p.path}>{p.sample ? `${p.type}: ${p.sample}` : p.type}</option>)}</datalist>
        </label>
        <div className="form-two">
          <label>Значение <select aria-label="Значение" value={f.agg} onChange={(e) => set({ agg: e.target.value as Rule["agg"] })}><option value="number">Число</option><option value="sum">Сумма списка</option><option value="text">Текст как есть</option></select></label>
          <label className="check"><input type="checkbox" checked={f.theirs_abs} onChange={(e) => set({ theirs_abs: e.target.checked })} /> Брать модуль (сторона маркетплейса)</label>
        </div>
        </fieldset>
        {f.kind === "compare" && <>
        <fieldset className="form-section"><legend>Наши данные</legend>
          <label>С чем сравнить у нас <select aria-label="Наша сторона" value={f.ours_kind} onChange={(e) => set({ ours_kind: e.target.value as Rule["ours_kind"] })}>
            {f.source === "wb_report" && <option value="raw_sum">{OURS.raw_sum}</option>}<option value="entry_sum">{OURS.entry_sum}</option>{f.source === "ozon_balance" && <option value="accrual_sum">{OURS.accrual_sum}</option>}</select></label>
          <label>{f.ours_kind === "raw_sum" ? "Поле строк отчёта" : f.ours_kind === "accrual_sum" ? "Статьи начислений (через запятую, * — все)" : "Типы сумм (через запятую)"}
            <input aria-label="Наша ссылка" list="recon-ours" value={f.ours_ref ?? ""} onChange={(e) => set({ ours_ref: e.target.value })} required />
            <datalist id="recon-ours">{oursList?.map((x) => <option key={x} value={x} />)}</datalist></label>
          <div className="form-two">
            <label>Допуск, ₽ <input aria-label="Допуск" value={String(f.tolerance)} onChange={(e) => set({ tolerance: e.target.value })} inputMode="decimal" /></label>
            <label className="check"><input type="checkbox" checked={f.ours_abs} onChange={(e) => set({ ours_abs: e.target.checked })} /> Брать модуль (наша сторона)</label>
          </div>
        </fieldset>
        </>}
        <fieldset className="form-section"><legend>Показ пользователям</legend>
        <label>Подсказка при расхождении <textarea aria-label="Подсказка" value={f.hint ?? ""} onChange={(e) => set({ hint: e.target.value })} rows={2} /></label>
        <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Показывать пользователям</label>
        </fieldset>
        <div className="form-actions"><Button type="button" onClick={onClose}>Отмена</Button><Button type="submit">Сохранить</Button></div>
      </form>
    </Modal>
  );
}

function Rules() {
  const rules = useAsync(() => api.get<Rule[]>("/admin/reconciliation/rules"), []);
  const [edit, setEdit] = useState<{ id: number | null; init: Omit<Rule, "id" | "position"> } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const act = async (f: () => Promise<unknown>) => { setErr(null); try { await f(); rules.reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось выполнить"); } };
  if (rules.loading && !rules.data) return <Spinner />;
  if (rules.error) return <ErrorState message="Не удалось загрузить правила" onRetry={rules.reload} />;
  const all = rules.data ?? [];
  async function move(src: Source, id: number, dir: -1 | 1) {
    const ids = all.filter((r) => r.source === src).map((r) => r.id);
    const i = ids.indexOf(id), j = i + dir;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await act(() => api.put("/admin/reconciliation/rules-order", { ids }));
  }
  return (
    <>
      <p className="muted small">Правила определяют, какие строки видят пользователи на странице «Сверка»: что показать из сводки маркетплейса и с какими нашими данными сравнить. Изменения действуют сразу.</p>
      {err && <Notice kind="error">{err}</Notice>}
      {(Object.keys(SRC) as Source[]).map((src) => (
        <Card key={src} title={SRC[src]} actions={<Button className="sm" onClick={() => setEdit({ id: null, init: blank(src) })}>+ Правило</Button>}>
          <div className="table-wrap"><table className="plain recon-rules">
            <thead><tr><th>Показ</th><th>Название</th><th>Тип</th><th>Сводка маркетплейса</th><th>Наша сторона</th><th className="num">Допуск</th><th /></tr></thead>
            <tbody>{all.filter((r) => r.source === src).map((r) => (
              <tr key={r.id} className={r.enabled ? undefined : "muted"}>
                <td><input type="checkbox" aria-label={`Показывать: ${r.title}`} checked={r.enabled} onChange={(e) => act(() => api.put(`/admin/reconciliation/rules/${r.id}`, { ...r, tolerance: String(r.tolerance), enabled: e.target.checked }))} /></td>
                <td>{r.title}<div className="muted small">{r.code}</div></td><td>{KIND[r.kind]}</td><td><code>{r.theirs_path}</code></td>
                <td>{r.ours_kind === "none" ? "—" : <><code>{r.ours_ref}</code> <span className="muted small">({r.ours_kind === "raw_sum" ? "поле строк" : "типы сумм"})</span></>}</td>
                <td className="num">{r.kind === "compare" ? Number(r.tolerance).toFixed(2) : ""}</td>
                <td className="row-actions">
                  <Button className="sm" aria-label={`Выше: ${r.title}`} onClick={() => move(src, r.id, -1)}>↑</Button>
                  <Button className="sm" aria-label={`Ниже: ${r.title}`} onClick={() => move(src, r.id, 1)}>↓</Button>
                  <Button className="sm" onClick={() => setEdit({ id: r.id, init: { ...r } })}>Изменить</Button>
                  <Button className="sm" onClick={() => { if (window.confirm(`Удалить правило «${r.title}»?`)) void act(() => api.del(`/admin/reconciliation/rules/${r.id}`)); }}>Удалить</Button>
                </td>
              </tr>))}</tbody>
          </table></div>
        </Card>
      ))}
      {edit && <RuleForm initial={edit.init} id={edit.id} onClose={() => setEdit(null)} onSaved={rules.reload} />}
    </>
  );
}

function Records({ s }: { s: Summary }) {
  const r = useAsync(() => api.get<{ total: number; items: Rec[] }>("/admin/reconciliation/records", { account_id: s.account_id, report_id: s.external_id, limit: 50 }), [s.id]);
  if (r.loading) return <Spinner />;
  if (!r.data) return null;
  return (
    <div className="table-wrap"><table className="plain small">
      <caption>Строки отчёта у нас: {r.data.total} (показаны первые 50)</caption>
      <thead><tr><th>rrdId</th><th>Операция</th><th>Дата учёта</th><th>Категория</th><th>Статус</th><th className="num">retailAmount</th><th className="num">forPay</th></tr></thead>
      <tbody>{r.data.items.map((x) => <tr key={x.id}><td>{x.source_id}</td><td>{String(x.payload.sellerOperName ?? "")}</td><td>{x.entry_date}</td><td>{x.category}</td><td>{x.status}</td><td className="num">{String(x.payload.retailAmount ?? "")}</td><td className="num">{String(x.payload.forPay ?? "")}</td></tr>)}</tbody>
    </table></div>
  );
}

function Raw() {
  const [src, setSrc] = useState<Source>("wb_report");
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const [rows, setRows] = useState<number | null>(null);
  const PAGE = 20;
  const list = useAsync(() => api.get<{ total: number; items: Summary[] }>("/admin/reconciliation/raw", { source: src, limit: PAGE, offset: page * PAGE }), [src, page]);
  const [err, setErr] = useState<string | null>(null);
  async function toggle(s: Summary, excluded: boolean) {
    setErr(null);
    try { await api.put(`/admin/reconciliation/raw/${s.id}`, { excluded }); list.reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось изменить"); }
  }
  const total = list.data?.total ?? 0;
  return (
    <>
      <p className="muted small">Все сводки, полученные у маркетплейсов (по всем организациям). Снимите галочку «В сверке», чтобы сводка не попадала на страницу «Сверка» пользователей; она остаётся в списке.</p>
      <div className="segmented" role="radiogroup" aria-label="Источник сводок">
        {(Object.keys(SRC) as Source[]).map((s) => <button key={s} type="button" role="radio" aria-checked={src === s} className={src === s ? "active" : ""} onClick={() => { setSrc(s); setPage(0); setOpen(null); }}>{SRC[s]}</button>)}
      </div>
      {err && <Notice kind="error">{err}</Notice>}
      {list.loading && <Spinner />}
      {list.data && <div className="table-wrap"><table className="plain">
        <thead><tr><th>В сверке</th><th>Организация / магазин</th><th>Отчёт / окно</th><th>Период</th><th>Получено</th><th /></tr></thead>
        <tbody>{list.data.items.map((s) => (
          <Fragment key={s.id}>
            <tr className={s.excluded ? "muted" : undefined}>
              <td><input type="checkbox" aria-label={`В сверке: ${s.external_id}`} checked={!s.excluded} onChange={(e) => toggle(s, !e.target.checked)} /></td>
              <td>{s.org}<div className="muted small">{s.account}</div></td><td>{s.external_id}</td><td>{s.period_from} — {s.period_to}</td><td>{formatDateTime(s.fetched_at)}</td>
              <td className="row-actions">
                <Button className="sm" aria-expanded={open === s.id} onClick={() => setOpen(open === s.id ? null : s.id)}>Данные</Button>
                {src === "wb_report" && <Button className="sm" onClick={() => setRows(rows === s.id ? null : s.id)}>Строки отчёта</Button>}
              </td>
            </tr>
            {open === s.id && <tr><td colSpan={6}><pre className="raw-json" aria-label="Содержимое сводки">{JSON.stringify(s.payload, null, 2)}</pre></td></tr>}
            {rows === s.id && <tr><td colSpan={6}><Records s={s} /></td></tr>}
          </Fragment>))}</tbody>
      </table></div>}
      {list.data && !list.data.items.length && <p className="muted">Сводок нет: пользователь должен нажать «Получить сводки» на странице «Сверка».</p>}
      {total > PAGE && <div className="pager"><Button className="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>← Назад</Button> <span className="muted small">{page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} из {total}</span> <Button className="sm" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>Вперёд →</Button></div>}
    </>
  );
}

export default function ReconciliationAdmin() {
  const [sec, setSec] = useState<"rules" | "raw">("rules");
  return (
    <>
      <details className="recon-howto">
        <summary>Как работает сверка (инструкция для суперадмина)</summary>
        <ol>
          <li><b>Откуда данные.</b> Кнопка «Получить сводки» у клиента забирает у маркетплейса итоговые сводки: у Wildberries — еженедельные отчёты о реализации (с выплатой на банк), у Ozon — баланс за период (начислено, кассовый метод). Сводка хранится целиком и видна на вкладке «Сырые данные».</li>
          <li><b>Правила.</b> Каждое правило — одна строка на странице «Сверка». <i>Сравнение</i>: берём число из сводки маркетплейса (путь в JSON, например <code>total.accrued</code>), считаем «нашу» сторону по загруженным строкам и показываем разницу. <i>Показать</i> — просто значение из сводки. <i>Список</i> — перечень статей из сводки.</li>
          <li><b>Наша сторона.</b> «Сумма поля строк отчёта» — суммируем поле исходных строк WB этого отчёта; «Начисления Ozon по статьям» — суммируем начисления нужного класса; «Сумма по типам нормализованных строк» — суммируем наши транзакции выбранных типов за период отчёта. Флаг «по модулю» сравнивает абсолютные значения, когда знак у маркетплейса другой.</li>
          <li><b>Допуск и статус.</b> Если |разница| не больше допуска (по умолчанию 1 ₽) — «Совпало», иначе «Расхождение». Отчёт WB, строк которого у нас нет, получает «Не загружен»: нужно обновить магазин в «Подключениях». Карточки вверху страницы суммируют модули расхождений по всем отчётам и отдельно для WB и Ozon.</li>
          <li><b>Подсказка.</b> Текст в поле «Подсказка» клиент видит под строкой с расхождением — опишите там вероятную причину. Кнопка «Объяснить расхождения (ИИ)» только предлагает версии; выводы проверяет человек.</li>
          <li><b>Как проверить новое правило.</b> Откройте «Сырые данные», найдите сводку, убедитесь, что путь существует, затем откройте страницу «Сверка» клиента в режиме просмотра. Сводку можно исключить из сверки, не удаляя (флаг «В сверке»).</li>
          <li><b>Ограничения.</b> Ozon: баланс и отчёт реализации построены на разных основаниях, небольшое расхождение не всегда ошибка. Правила действуют на всех клиентов сразу.</li>
        </ol>
      </details>
      <div className="mp-tabs" role="tablist" aria-label="Сверка">
        <button role="tab" aria-selected={sec === "rules"} className={sec === "rules" ? "active" : ""} onClick={() => setSec("rules")}>Правила сверки</button>
        <button role="tab" aria-selected={sec === "raw"} className={sec === "raw" ? "active" : ""} onClick={() => setSec("raw")}>Сырые данные</button>
      </div>
      {sec === "rules" ? <Rules /> : <Raw />}
    </>
  );
}
