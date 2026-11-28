import type { CalcDisplay } from "../api/types";
import { formatMoney } from "./format";

const NBSP = "\u00a0";
export type CellFormat = Pick<CalcDisplay, "output_type" | "decimals" | "unit" | "negative_style">;

/** Единицы по умолчанию для типа значения; своя подпись из настроек поля главнее. */
export function unitOf(f: Pick<CellFormat, "output_type" | "unit">): string {
  return f.unit ?? (f.output_type === "currency" ? "₽" : f.output_type === "percent" ? "%" : "");
}

/** Значение так, как его настроил администратор: знаков после запятой, единица, стиль отрицательных. «Нет данных» — тире. */
export function formatCell(v: string | null | undefined, f: CellFormat): { text: string; negative: boolean } {
  if (v === null || v === undefined || v === "") return { text: "—", negative: false };
  const n = f.decimals ?? (f.output_type === "integer" ? 0 : 2);
  let s = formatMoney(v, { decimals: n });
  if (s === "—") return { text: s, negative: false };
  const negative = s.startsWith("−");
  if (negative && f.negative_style === "plain") s = `-${s.slice(1)}`;
  const u = unitOf(f);
  let text = u ? `${s}${NBSP}${u}` : s;
  if (negative && f.negative_style === "parens") text = `(${text.slice(1)})`;      // скобки охватывают и единицу: (300,00 ₽)
  return { text, negative: negative && f.negative_style === "red" };
}
