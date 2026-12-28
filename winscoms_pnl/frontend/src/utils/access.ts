import type { Position, Section } from "../api/types";

/** Разделы, к которым владелец выдаёт доступ (порядок — как в меню) и путь страницы. */
export const SECTIONS: { id: Section; label: string; path: string }[] = [
  { id: "dashboard", label: "Дашборд", path: "/" },
  { id: "analytics", label: "Аналитика", path: "/analytics" },
  { id: "pnl", label: "P&L отчёт", path: "/pnl" },
  { id: "reconciliation", label: "Сверка", path: "/reconciliation" },
  { id: "costs", label: "Себестоимость", path: "/costs" },
  { id: "expenses", label: "Расходы и корректировки", path: "/expenses" },
];
export const SECTION_BY_PATH: Record<string, Section> = Object.fromEntries(SECTIONS.map((s) => [s.path, s.id]));

/** Должности — подсказка при добавлении: какие разделы обычно нужны. Владелец может изменить набор. */
export const POSITIONS: { id: Position; label: string; sections: Section[] }[] = [
  { id: "director", label: "Директор", sections: ["dashboard", "analytics", "pnl"] },
  { id: "financier", label: "Финансист", sections: ["dashboard", "analytics", "pnl", "reconciliation", "expenses"] },
  { id: "accountant", label: "Бухгалтер", sections: ["pnl", "reconciliation", "costs", "expenses"] },
  { id: "manager", label: "Менеджер", sections: ["dashboard", "analytics", "costs"] },
];
export const POSITION_LABEL: Record<string, string> = Object.fromEntries(POSITIONS.map((p) => [p.id, p.label]));
