const NBSP = " ";
export interface Delta { text: string; dir: "up" | "down" }

/** Изменение к предыдущему периоду: для денег и чисел — процент (+7 %), для процентных показателей — разница в п.п. Нет базы или изменения нет — null. */
export function delta(cur: number | null | undefined, prev: number | null | undefined, percentType = false): Delta | null {
  if (cur === null || cur === undefined || prev === null || prev === undefined || !Number.isFinite(cur) || !Number.isFinite(prev)) return null;
  const n = (x: number, d: number) => Math.abs(x).toLocaleString("ru-RU", { minimumFractionDigits: d, maximumFractionDigits: d });
  if (percentType) {
    const d = cur - prev;
    if (Math.abs(d) < 0.05) return null;
    return { text: `${d > 0 ? "+" : "−"}${n(d, 1)}${NBSP}п.п.`, dir: d > 0 ? "up" : "down" };
  }
  if (prev === 0) return null;
  const p = ((cur - prev) / Math.abs(prev)) * 100;
  if (Math.abs(p) < 0.05) return null;
  return { text: `${p > 0 ? "+" : "−"}${n(p, Math.abs(p) >= 100 ? 0 : 1)}${NBSP}%`, dir: p > 0 ? "up" : "down" };
}
