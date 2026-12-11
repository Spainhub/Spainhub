import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Marketplace, ReportFilterDef, SellerAccount } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import DateRangePicker from "../components/DateRangePicker";
import MultiSelect from "../components/MultiSelect";
import { useAsync } from "../hooks";
import { GRANS, usePeriod, type Gran } from "./PeriodContext";

/** Фильтр, созданный администратором в настройках расчётов: список значений поля данных. Цвет показывает маркетплейс:
 *  Wildberries — фиолетовый, Ozon — синий. Выбранное значение действует на все значения отчёта этого маркетплейса. */
function TextFilter({ f }: { f: ReportFilterDef }) {
  const { filterValues, setFilterValue } = usePeriod();
  const [text, setText] = useState(filterValues[f.id] ?? "");
  useEffect(() => {                                              // запрос уходит после паузы в наборе, а не на каждую букву
    if (text === (filterValues[f.id] ?? "")) return;
    const t = setTimeout(() => setFilterValue(f.id, text.trim()), 400);
    return () => clearTimeout(t);
  }, [text]); // eslint-disable-line react-hooks/exhaustive-deps
  return <input type="search" className={`flt flt-${f.report} flt-text`} aria-label={`${f.name} (${f.report_title})`} title={`${f.name} · ${f.report_title}`}
    placeholder={`${f.name}: поиск`} maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />;
}

function AdminFilter({ org, f }: { org: string; f: ReportFilterDef }) {
  if (f.kind === "text") return <TextFilter f={f} />;
  return <SelectFilter org={org} f={f} />;
}

function SelectFilter({ org, f }: { org: string; f: ReportFilterDef }) {
  const { filterValues, setFilterValue } = usePeriod();
  const values = useAsync(() => api.get<string[]>(`/orgs/${org}/report-filters/${f.id}/values`), [org, f.id]);
  const cur = filterValues[f.id] ?? "";
  const opts = values.data ?? [];
  return (
    <select className={`flt flt-${f.report}`} aria-label={`${f.name} (${f.report_title})`} title={`${f.name} · ${f.report_title}`} value={cur} onChange={(e) => setFilterValue(f.id, e.target.value)}>
      <option value="">{f.name}: все</option>
      {cur && !opts.includes(cur) && <option value={cur}>{f.name}: {cur}</option>}
      {opts.map((v) => <option key={v} value={v}>{f.name}: {v}</option>)}
    </select>
  );
}

/** Единая панель фильтров над линией. Порядок: календарь, детализация, магазин, затем фильтры администратора.
 *  Не помещаются в одну строку — переносятся на следующую. Подписей над полями нет, назначение задано в aria-label. */
export default function PeriodBar({ mode = "dashboard" }: { mode?: "dashboard" | "pnl" }) {
  const { period, problem, setRange, setGran, stores, setStores, dashMp, setDashMp, marketplace, setMarketplace } = usePeriod();
  const { orgId } = useAuth();
  const accounts = useAsync(() => api.get<SellerAccount[]>(`/orgs/${orgId}/seller-accounts`), [orgId], !!orgId);
  const filters = useAsync(() => api.get<ReportFilterDef[]>(`/orgs/${orgId}/report-filters`), [orgId], !!orgId);
  const scopeMp = mode === "dashboard" ? dashMp : marketplace;
  const grans = useAsync(() => api.get<{ granularities: Gran[]; default: Gran }>(`/orgs/${orgId}/reports/granularities`, { account_ids: stores.length ? stores.join(",") : undefined, marketplace: scopeMp || undefined }),
    [orgId, scopeMp, stores], !!orgId);
  const allowed = grans.data?.granularities;                                                   // разбивки по реально загруженным данным (Ozon только с месячными отчётами — месяцы и итог)
  useEffect(() => {
    if (allowed && allowed.length && !allowed.includes(period.gran)) setGran(grans.data!.default);
  }, [allowed, period.gran]); // eslint-disable-line react-hooks/exhaustive-deps
  const scoped = (accounts.data ?? []).filter((a) => a.status !== "disconnected" && (!scopeMp || a.marketplace === scopeMp));
  const entities = Array.from(new Set(scoped.map((a) => a.legal_entity).filter((x): x is string => !!x))).sort();            // юрлица подключённых магазинов
  const entityValue = entities.find((n) => { const ids = scoped.filter((a) => a.legal_entity === n).map((a) => a.id); return ids.length === stores.length && ids.every((i) => stores.includes(i)); }) ?? "";
  const shown = (filters.data ?? []).filter((f) => mode === "dashboard" || f.report === marketplace);       // на P&L — фильтры выбранного маркетплейса
  return (
    <div className="period-bar" role="group" aria-label="Фильтры отчётов">
      <DateRangePicker from={period.from} to={period.to} onChange={setRange} />
      <select aria-label="Детализация" value={period.gran} onChange={(e) => setGran(e.target.value as Gran)}>
        {GRANS.filter((g) => !allowed || allowed.includes(g.id) || g.id === period.gran).map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}
      </select>
      {mode === "dashboard" ? (
        <select aria-label="Маркетплейс" value={dashMp} onChange={(e) => { setDashMp(e.target.value as "" | Marketplace); setStores([]); }}>
          <option value="">Все маркетплейсы</option><option value="wildberries">Wildberries</option><option value="ozon">Ozon</option>
        </select>
      ) : (
        <select aria-label="Маркетплейс" value={marketplace} onChange={(e) => { setMarketplace(e.target.value as "" | Marketplace); setStores([]); }}>
          <option value="">Все маркетплейсы</option><option value="wildberries">Wildberries</option><option value="ozon">Ozon</option>
        </select>
      )}
      {entities.length > 0 && (
        <select aria-label="Юрлицо" value={entityValue} onChange={(e) => setStores(e.target.value ? scoped.filter((a) => (a.legal_entity ?? "") === e.target.value).map((a) => a.id) : [])}>
          <option value="">Все юрлица</option>{entities.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      )}
      <MultiSelect label="Магазин" allLabel="Все магазины" value={stores} onChange={setStores}
        options={(accounts.data ?? []).filter((a) => (!(mode === "dashboard" ? dashMp : marketplace) || a.marketplace === (mode === "dashboard" ? dashMp : marketplace))).map((a) => ({ id: a.id, label: a.name }))} />
      {orgId && shown.map((f) => <AdminFilter key={f.id} org={orgId} f={f} />)}
      {problem && <span className="period-problem" role="alert">{problem}</span>}
    </div>
  );
}
