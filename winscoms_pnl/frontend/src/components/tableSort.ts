/** Сортировка таблиц по клику на заголовок: числа — от большего к меньшему (повторный клик — наоборот), текст — по алфавиту.
 *  Работает на готовой таблице: строки «Итого» остаются внизу, раскрытые детали строки идут за своей строкой, P&L (table.rep) не трогаем. */
const NUM = /^[+\-−–]?\s*\d[\d\s\u00a0.,]*(?:\s*(?:₽|%|шт\.?|дн\.?|тыс\.?|млн))?$/;

export function cellValue(text: string): number | string {
  const t = text.trim();
  if (NUM.test(t)) {
    const n = Number(t.replace(/[−–]/g, "-").replace(/[^\d.,-]/g, "").replace(",", "."));
    if (!Number.isNaN(n)) return n;
  }
  return t.toLowerCase();
}

type Group = { main: HTMLTableRowElement; rest: HTMLTableRowElement[] };

function groups(body: HTMLTableSectionElement): { rows: Group[]; pinned: HTMLTableRowElement[] } {
  const rows: Group[] = [], pinned: HTMLTableRowElement[] = [];
  for (const tr of Array.from(body.rows)) {
    if (tr.classList.contains("bi-total")) pinned.push(tr);
    else if ((tr.classList.contains("recon-detail") || (tr.cells.length === 1 && tr.cells[0].colSpan > 1)) && rows.length) rows[rows.length - 1].rest.push(tr);
    else rows.push({ main: tr, rest: [] });
  }
  return { rows, pinned };
}

export function sortTable(table: HTMLTableElement, col: number, dir: "asc" | "desc") {
  const body = table.tBodies[0];
  if (!body) return;
  const { rows, pinned } = groups(body);
  const key = (g: Group) => cellValue(g.main.cells[col]?.textContent ?? "");
  const sign = dir === "asc" ? 1 : -1;
  rows.sort((a, b) => {
    const x = key(a), y = key(b);
    if (typeof x === "number" && typeof y === "number") return (x - y) * sign;
    if (typeof x === "number") return -1;                                  // числа раньше текста и пустых
    if (typeof y === "number") return 1;
    return x.localeCompare(y, "ru") * sign;
  });
  for (const g of rows) { body.appendChild(g.main); g.rest.forEach((r) => body.appendChild(r)); }
  pinned.forEach((r) => body.appendChild(r));
}

function mark(table: HTMLTableElement, col: number, dir: string) {
  table.querySelectorAll("thead th").forEach((h) => h.removeAttribute("data-sort"));
  (table.tHead?.rows[0]?.cells[col])?.setAttribute("data-sort", dir);
}

/** Подключает сортировку ко всем таблицам внутри корня (делегирование кликов) и восстанавливает порядок после перерисовки React. */
export function attachTableSort(root: HTMLElement): () => void {
  const eligible = (t: HTMLTableElement | null) => !!t && !t.classList.contains("rep") && !t.closest("[data-nosort]") && !!t.tHead && t.tHead.rows.length === 1;
  const onClick = (e: MouseEvent) => {
    const th = (e.target as HTMLElement).closest("th");
    const table = th?.closest("table") as HTMLTableElement | null;
    if (!th || !table || !root.contains(table) || !eligible(table) || !(th.textContent ?? "").trim() || th.closest("thead") !== table.tHead) return;
    const col = th.cellIndex, first = table.tBodies[0]?.rows[0];
    const numeric = typeof cellValue(first?.cells[col]?.textContent ?? "") === "number";
    const cur = table.dataset.sortCol === String(col) ? table.dataset.sortDir : null;
    const dir = cur ? (cur === "desc" ? "asc" : "desc") : numeric ? "desc" : "asc";
    table.dataset.sortCol = String(col); table.dataset.sortDir = dir;
    obs.disconnect(); sortTable(table, col, dir as "asc" | "desc"); mark(table, col, dir); watch();
  };
  const resort = () => {
    obs.disconnect();
    root.querySelectorAll<HTMLTableElement>("table[data-sort-col]").forEach((t) => {
      if (!document.contains(t)) return;
      sortTable(t, Number(t.dataset.sortCol), t.dataset.sortDir as "asc" | "desc"); mark(t, Number(t.dataset.sortCol), t.dataset.sortDir!);
    });
    watch();
  };
  const obs = new MutationObserver(() => resort());
  const watch = () => obs.observe(root, { childList: true, subtree: true, characterData: true });
  root.addEventListener("click", onClick);
  watch();
  return () => { root.removeEventListener("click", onClick); obs.disconnect(); };
}
