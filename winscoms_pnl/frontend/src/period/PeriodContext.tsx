import { createContext, ReactNode, useCallback, useContext, useMemo, useState } from "react";
import type { Marketplace } from "../api/types";
import { addDays, daysBetween, isoDate } from "../utils/format";

export type Gran = "total" | "day" | "week" | "month" | "quarter";
export const GRANS: { id: Gran; title: string }[] = [
  { id: "day", title: "По дням" }, { id: "week", title: "По неделям" }, { id: "month", title: "По месяцам" }, { id: "quarter", title: "По кварталам" }, { id: "total", title: "Итого" },
];
export interface Period { from: string; to: string; gran: Gran; preset: string }
export const MAX_DAY_RANGE = 62;

export function presets(today = new Date()) {
  const y = today.getFullYear(), m = today.getMonth();
  const first = (yy: number, mm: number) => isoDate(new Date(yy, mm, 1));
  const t = isoDate(today);
  return [{ id: "3m", label: "Последние 3 месяца", from: first(y, m - 2), to: t }];
}

const KEY = "winscoms.period";
const DATE = /^\d{4}-\d{2}-\d{2}$/;

function load(): Period {
  try {
    const p = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (p && DATE.test(p.from) && DATE.test(p.to) && GRANS.some((g) => g.id === p.gran)) {
      const dflt = p.preset === "3m" ? presets()[0] : null;                 // период по умолчанию «скользящий»: пересчитываем от сегодняшней даты; выбранный в календаре — как есть
      return dflt ? { from: dflt.from, to: dflt.to, gran: p.gran, preset: dflt.id } : { from: p.from, to: p.to, gran: p.gran, preset: "custom" };
    }
  } catch { /* хранилище недоступно или повреждено — берём значения по умолчанию */ }
  const d = presets()[0];
  return { from: d.from, to: d.to, gran: "month", preset: d.id };
}

interface Ctx {
  period: Period;
  valid: boolean;
  problem: string | null;
  setRange: (from: string, to: string) => void;
  setGran: (g: Gran) => void;
  stores: string[];                   // выбранные магазины (пусто — все) — общие для дашборда и P&L
  setStores: (ids: string[]) => void;
  dashMp: "" | Marketplace;           // фильтр «Маркетплейс» дашборда ("" — все маркетплейсы)
  setDashMp: (m: "" | Marketplace) => void;
  marketplace: "" | Marketplace;      // вкладка P&L ("" — все маркетплейсы: сводка общих полей); фильтры показываются только у своего маркетплейса
  setMarketplace: (m: "" | Marketplace) => void;
  filterValues: Record<string, string>;   // значения фильтров, созданных администратором (id → значение)
  setFilterValue: (id: string, value: string) => void;
  filtersJson: string | undefined;    // то, что уходит на сервер в параметре filters
}
const PeriodCtx = createContext<Ctx | null>(null);

/** Один период и детализация на все отчёты (дашборд, P&L): меняется в одном месте и запоминается в браузере. */
export function PeriodProvider({ children }: { children: ReactNode }) {
  const [period, setPeriod] = useState<Period>(load);
  const [stores, setStores] = useState<string[]>([]);
  const [dashMp, setDashMp] = useState<"" | Marketplace>("");
  const [marketplace, setMarketplace] = useState<"" | Marketplace>("");
  const [filterValues, setFilterValues] = useState<Record<string, string>>({});
  const save = useCallback((p: Period) => {
    setPeriod(p);
    try { localStorage.setItem(KEY, JSON.stringify(p)); } catch { /* только на время сессии */ }
  }, []);
  const value = useMemo<Ctx>(() => {
    const ok = DATE.test(period.from) && DATE.test(period.to);
    const problem = !ok ? "Укажите даты периода"
      : period.to < period.from ? "Дата «По» раньше даты «С»"
      : period.gran === "day" && daysBetween(period.from, period.to) + 1 > MAX_DAY_RANGE ? `Детализация по дням — не более ${MAX_DAY_RANGE} дней`
      : null;
    return {
      period, valid: problem === null, problem,
      setRange: (from, to) => save({ ...period, from, to, preset: "custom" }),
      setGran: (gran) => save({ ...period, gran }),
      stores, setStores, dashMp, setDashMp, marketplace, setMarketplace, filterValues,
      setFilterValue: (id, v) => setFilterValues((m) => ({ ...m, [id]: v })),
      filtersJson: (() => { const l = Object.entries(filterValues).filter(([, v]) => v !== "").map(([id, value]) => ({ id, value })); return l.length ? JSON.stringify(l) : undefined; })(),
    };
  }, [period, save, stores, dashMp, marketplace, filterValues]);
  return <PeriodCtx.Provider value={value}>{children}</PeriodCtx.Provider>;
}

export function usePeriod(): Ctx {
  const c = useContext(PeriodCtx);
  if (!c) throw new Error("usePeriod вне PeriodProvider");
  return c;
}
