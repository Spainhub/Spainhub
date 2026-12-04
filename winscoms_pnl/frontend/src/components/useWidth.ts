import { useEffect, useState, type RefObject } from "react";

/** Ширина элемента в пикселях (подстраивается под размер окна и блока); fallback — до первого измерения и там, где нет ResizeObserver. */
export function useWidth(ref: RefObject<HTMLElement | null>, dep: unknown, fallback = 560): number {
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const apply = () => { const w = Math.floor(el.clientWidth); if (w > 0) setWidth(w); };
    apply();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref, dep]);
  return width;
}
