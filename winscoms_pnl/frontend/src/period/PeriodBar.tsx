import { api } from "../api/client";
import type { SellerAccount } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import DateRangePicker from "../components/DateRangePicker";
import { useAsync } from "../hooks";
import { GRANS, presets, usePeriod, type Gran } from "./PeriodContext";

/** Общий фильтр отчётов: быстрый период (список), календарь диапазона, детализация; на дашборде — ещё и магазин.
 *  Подписей над полями нет — назначение видно по содержимому, для скринридеров заданы aria-label. */
export default function PeriodBar({ stores = false }: { stores?: boolean }) {
  const { period, problem, setPreset, setRange, setGran, store, setStore } = usePeriod();
  const { orgId } = useAuth();
  const accounts = useAsync(() => api.get<SellerAccount[]>(`/orgs/${orgId}/seller-accounts`), [orgId], stores && !!orgId);
  return (
    <div className="period-bar" role="group" aria-label="Фильтры отчётов">
      <select aria-label="Период" value={period.preset} onChange={(e) => setPreset(e.target.value)}>
        {presets().map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        {period.preset === "custom" && <option value="custom" disabled>Свой период</option>}
      </select>
      <DateRangePicker from={period.from} to={period.to} onChange={setRange} />
      <select aria-label="Детализация" value={period.gran} onChange={(e) => setGran(e.target.value as Gran)}>
        {GRANS.map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}
      </select>
      {stores && (
        <select aria-label="Магазин" value={store} onChange={(e) => setStore(e.target.value)}>
          <option value="">Все магазины</option>
          {(accounts.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
      )}
      {problem && <span className="period-problem" role="alert">{problem}</span>}
    </div>
  );
}
