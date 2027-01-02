import type { RefObject } from "react";

/** Подсказка графика целиком внутри окна графика: по ширине и высоте; не помещается справа от курсора — показываем слева. */
export function tipRef(box: RefObject<HTMLElement | null>, tip: { x: number; y: number }) {
  return (el: HTMLDivElement | null) => {
    const b = box.current;
    if (!el || !b) return;
    const W = b.clientWidth, H = b.clientHeight, w = el.offsetWidth, h = el.offsetHeight;
    let left = tip.x + 14;
    if (left + w > W) left = tip.x - 14 - w;
    el.style.left = `${Math.max(0, Math.min(left, W - w))}px`;
    el.style.top = `${Math.max(0, Math.min(tip.y - 12, H - h))}px`;
  };
}
