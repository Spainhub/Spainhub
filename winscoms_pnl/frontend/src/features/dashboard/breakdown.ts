import type { DashSeries, DashSeriesField, DashStore } from "../../api/types";
import { PALETTE } from "../../components/StackedBars";

export type Split = "total" | "marketplace" | "store";
export const SPLITS: { value: Split; label: string }[] = [{ value: "total", label: "Итого по выборке" }, { value: "marketplace", label: "По маркетплейсам" }, { value: "store", label: "По магазинам" }];
export const MP_COLORS: Record<string, string> = { wildberries: "#a23ee6", ozon: "#1d6bff" };

export interface Part { key: string; label: string; color: string | null; series: DashSeries }

/** Ряды поля для выбранной разбивки: итог по выборке, по маркетплейсам (сумма их магазинов) или по каждому магазину. Те же значения, что в отчётах. */
export function parts(f: DashSeriesField, split: Split, stores: DashStore[]): Part[] {
  if (split === "marketplace") {
    return Object.entries(f.by_marketplace ?? {}).map(([mp, series]) => ({ key: mp, label: stores.find((s) => s.marketplace === mp)?.title ?? mp, color: MP_COLORS[mp] ?? null, series }));
  }
  if (split === "store") {
    return Object.entries(f.by_store ?? {}).map(([id, series], i) => ({ key: id, label: stores.find((s) => s.id === id)?.name ?? id, color: PALETTE[i % PALETTE.length], series }));
  }
  return [{ key: f.code, label: f.name, color: f.color, series: f.series }];
}

/** Ряды для диаграммы сравнения: каждое поле раскладывается на ряды по выбранной разбивке. */
export function splitFields(fields: DashSeriesField[], split: Split, stores: DashStore[]): DashSeriesField[] {
  if (split === "total") return fields;
  return fields.flatMap((f) => parts(f, split, stores).map((p) => ({ ...f, code: `${f.code}:${p.key}`, name: `${f.name} · ${p.label}`, color: fields.length === 1 ? p.color : null, series: p.series })));
}
