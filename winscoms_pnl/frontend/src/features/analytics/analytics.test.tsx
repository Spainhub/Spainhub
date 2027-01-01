import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const base = (extra: Record<string, unknown> = {}) => ({ "GET /api/v1/auth/me": me(), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [], ...extra });

beforeEach(() => localStorage.clear());

describe("аналитика", () => {
  it("показывает только опубликованные отчёты конструктора, без собственных блоков", async () => {
    const def = { id: "r1", title: "Продажи по магазинам", kind: "table", position: 1, wide: false, config: { rows: "store", columns: "measures", measures: ["rev"] } };
    mockFetch(base({ [`GET /api/v1/orgs/${ORG}/bi/reports`]: [def], [`GET /api/v1/orgs/${ORG}/bi/reports/r1/data`]: { kind: "table", title: "Продажи по магазинам", config: def.config, rows: "store", columns: [{ key: "total", label: "Итого" }], measures: [{ code: "rev", name: "Выручка", color: null, unit: null, output_type: "currency", decimals: null }], table: [{ key: "a", label: "WB основной", cells: { total: { rev: "100.00" } } }], totals: { rev: "100.00" }, hidden_rows: 0, marketplaces: ["wildberries"], date_from: "2026-06-01", date_to: "2026-06-30" } }));
    renderApp("/analytics");
    expect(await screen.findByRole("heading", { name: "Продажи по магазинам" })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Что изменилось к прошлому периоду" })).toBeNull();
    expect(screen.queryByRole("table", { name: "Рейтинг магазинов" })).toBeNull();
  });

  it("нет опубликованных отчётов — понятная подсказка", async () => {
    mockFetch(base({ [`GET /api/v1/orgs/${ORG}/bi/reports`]: [] }));
    renderApp("/analytics");
    expect(await screen.findByText("Отчёты ещё не опубликованы")).toBeInTheDocument();
  });
});
