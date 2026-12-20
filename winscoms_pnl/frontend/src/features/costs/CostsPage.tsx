import { useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { Marketplace } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import CostImport from "../../components/CostImport";
import { PageHeader } from "../../components/PageHeader";
import { Button, Card, EmptyState, ErrorState, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import { formatDate } from "../../utils/format";

interface Item { marketplace: Marketplace; vendor_code: string; nm_id: number | null; name: string | null; sold_qty: number | string; cost_id: number | null; cost_per_unit: string | null; valid_from: string | null; covered: boolean }
const MP: Record<string, string> = { wildberries: "Wildberries", ozon: "Ozon" };
const START = "2000-01-01";

/** Строка артикула: цена вводится прямо в таблице; сохраняется по Enter или при уходе из поля. */
function Row({ org, it, canWrite, onSaved }: { org: string; it: Item; canWrite: boolean; onSaved: () => void }) {
  const [cost, setCost] = useState(it.cost_per_unit === null ? "" : String(Number(it.cost_per_unit)));
  const [from, setFrom] = useState(it.valid_from && it.valid_from !== START ? it.valid_from : "");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setCost(it.cost_per_unit === null ? "" : String(Number(it.cost_per_unit))); setFrom(it.valid_from && it.valid_from !== START ? it.valid_from : ""); }, [it.cost_per_unit, it.valid_from]);
  const dirty = cost !== (it.cost_per_unit === null ? "" : String(Number(it.cost_per_unit))) || from !== (it.valid_from && it.valid_from !== START ? it.valid_from : "");
  async function save() {
    const v = cost.trim().replace(",", ".");
    if (!dirty || v === "") return;
    if (!/^\d+(\.\d{1,6})?$/.test(v)) { setErr("Неотрицательное число"); return; }
    setBusy(true); setErr("");
    try {
      await api.put(`/orgs/${org}/costs/items`, { marketplace: it.marketplace, vendor_code: it.vendor_code, cost_per_unit: v, valid_from: from || null });
      onSaved();
    } catch (e) { setErr(e instanceof ApiError ? e.message : "Не удалось сохранить"); } finally { setBusy(false); }
  }
  const remove = async () => { if (it.cost_id === null) return; setBusy(true); try { await api.del(`/orgs/${org}/costs/${it.cost_id}`); onSaved(); } catch { setErr("Не удалось удалить"); } finally { setBusy(false); } };
  return (
    <tr data-sku={it.vendor_code}>
      <td>{MP[it.marketplace]}</td>
      <td><b>{it.vendor_code}</b></td>
      <td className="cost-name" title={it.name ?? undefined}>{it.name ?? "—"}</td>
      <td className="num">{Number(it.sold_qty) || "—"}</td>
      <td>
        {canWrite
          ? <input inputMode="decimal" className="cost-input" aria-label={`Себестоимость ${it.vendor_code}`} placeholder="0,00" value={cost} disabled={busy}
              onChange={(e) => setCost(e.target.value)} onBlur={save} onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
          : (it.cost_per_unit === null ? "—" : Number(it.cost_per_unit).toLocaleString("ru-RU"))}
        {err && <div className="field-error" role="alert">{err}</div>}
      </td>
      <td>
        {canWrite
          ? <input type="date" aria-label={`Действует с ${it.vendor_code}`} value={from} disabled={busy} onChange={(e) => setFrom(e.target.value)} onBlur={save} />
          : (it.valid_from ? (it.valid_from === START ? "с начала" : formatDate(it.valid_from)) : "—")}
      </td>
      <td>{it.covered ? <span className="badge badge-ok">задана</span> : <span className="badge badge-warn">нет цены</span>}</td>
      <td>{canWrite && it.cost_id !== null && <Button variant="ghost" onClick={remove} disabled={busy} aria-label={`Удалить себестоимость ${it.vendor_code}`}>Удалить</Button>}</td>
    </tr>
  );
}

function NewItem({ org, onSaved }: { org: string; onSaved: () => void }) {
  const [mp, setMp] = useState<Marketplace>("wildberries");
  const [code, setCode] = useState("");
  const [cost, setCost] = useState("");
  const [err, setErr] = useState("");
  async function add() {
    const v = cost.trim().replace(",", ".");
    if (!code.trim() || !/^\d+(\.\d{1,6})?$/.test(v)) { setErr("Укажите артикул и цену (неотрицательное число)"); return; }
    try { await api.put(`/orgs/${org}/costs/items`, { marketplace: mp, vendor_code: code.trim(), cost_per_unit: v, valid_from: null }); setCode(""); setCost(""); setErr(""); onSaved(); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "Не удалось сохранить"); }
  }
  return (
    <div className="cost-new" role="group" aria-label="Добавить артикул">
      <select aria-label="Маркетплейс артикула" value={mp} onChange={(e) => setMp(e.target.value as Marketplace)}><option value="wildberries">Wildberries</option><option value="ozon">Ozon</option></select>
      <input aria-label="Артикул продавца" placeholder="Артикул продавца" maxLength={200} value={code} onChange={(e) => setCode(e.target.value)} />
      <input aria-label="Себестоимость единицы" inputMode="decimal" placeholder="Себестоимость, ₽" value={cost} onChange={(e) => setCost(e.target.value)} />
      <Button variant="primary" onClick={add}>Добавить</Button>
      {err && <span className="field-error" role="alert">{err}</span>}
    </div>
  );
}

export default function CostsPage() {
  const { orgId, canWrite } = useAuth();
  const org = orgId!;
  const [mp, setMp] = useState("");
  const [q, setQ] = useState("");
  const [qs, setQs] = useState("");
  const [missing, setMissing] = useState(false);
  useEffect(() => { const t = setTimeout(() => setQs(q.trim()), 300); return () => clearTimeout(t); }, [q]);
  const list = useAsync(() => api.get<Item[]>(`/orgs/${org}/costs/items`, { marketplace: mp || undefined, q: qs || undefined, only_missing: missing ? "true" : undefined, limit: 1000 }), [org, mp, qs, missing]);
  const items = list.data ?? [];
  const noPrice = items.filter((i) => !i.covered).length;
  return (
    <>
      <PageHeader title="Себестоимость" subtitle="Себестоимость единицы товара по артикулу продавца (WB — артикул продавца, Ozon — offer_id)" />
      <Notice kind="info">
        Цена действует с указанной даты (пусто — с начала) до следующей записи по тому же артикулу. В расчётах она доступна как поле <b>[_cost]</b>: например, себестоимость продаж — формула <code>SUM([_cost] * [quantity])</code> (добавляет администратор в «Расчётах»). Массовое обновление — Excel-шаблоном в блоке ниже.
      </Notice>
      <div className="period-bar" role="group" aria-label="Фильтры себестоимости">
        <select aria-label="Маркетплейс" value={mp} onChange={(e) => setMp(e.target.value)}><option value="">Все маркетплейсы</option><option value="wildberries">Wildberries</option><option value="ozon">Ozon</option></select>
        <input type="search" aria-label="Поиск по артикулу или названию" placeholder="Поиск по артикулу или названию" value={q} onChange={(e) => setQ(e.target.value)} />
        <label className="check"><input type="checkbox" checked={missing} onChange={(e) => setMissing(e.target.checked)} /> Только без цены</label>
        {list.data && <span className="muted">Артикулов: {items.length}{noPrice > 0 && !missing ? ` · без цены: ${noPrice}` : ""}</span>}
      </div>
      {canWrite && <Card title="Добавить артикул"><NewItem org={org} onSaved={list.reload} /></Card>}
      <Card title="Обновить себестоимость через Excel-шаблон"><CostImport org={org} canWrite={canWrite} onDone={list.reload} /></Card>
      {list.loading && !list.data && <Spinner />}
      {list.error && <ErrorState message={list.error} onRetry={list.reload} />}
      {list.data && items.length === 0 && <EmptyState title={missing ? "У всех артикулов есть цена" : "Артикулов пока нет"} hint="Артикулы появляются из загруженных продаж; можно также добавить артикул вручную." />}
      {items.length > 0 && (
        <div className="table-wrap"><table className="plain costs" aria-label="Себестоимость по артикулам">
          <thead><tr><th>Маркетплейс</th><th>Артикул</th><th>Название</th><th className="num">Продано, шт.</th><th>Себестоимость ед., ₽</th><th>Действует с</th><th>Статус</th><th /></tr></thead>
          <tbody>{items.map((it) => <Row key={`${it.marketplace}:${it.vendor_code}`} org={org} it={it} canWrite={canWrite} onSaved={list.reload} />)}</tbody>
        </table></div>
      )}
    </>
  );
}
