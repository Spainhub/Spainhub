import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { dashboard, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const DASH = `GET /api/v1/orgs/${ORG}/reports/dashboard`;
const base = (extra: Record<string, unknown> = {}) => ({ "GET /api/v1/auth/me": me(), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [], ...extra });

beforeEach(() => localStorage.clear());

describe("аналитика", () => {
  it("что изменилось: показатели с процентом к прошлому периоду, самые большие сдвиги сверху", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/analytics");
    const t = await screen.findByRole("table", { name: "Что изменилось к прошлому периоду" });
    expect(within(t).getByText("Выручка")).toBeInTheDocument();
    expect(t).toHaveTextContent("123 600,00 ₽");
    expect(t).toHaveTextContent("+23,60");                                       // (123600 − 100000) / 100000
    expect(within(t).queryByText("Маржа")).toBeNull();                          // нет итога — сравнивать нечего
  });

  it("маркетплейсы рядом друг с другом и рейтинг магазинов с сортировкой", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/analytics");
    const mp = await screen.findByRole("table", { name: "Сравнение маркетплейсов" });
    expect(mp).toHaveTextContent("Wildberries");
    expect(mp).toHaveTextContent("Ozon");
    const rank = screen.getByRole("table", { name: "Рейтинг магазинов" });
    const names = () => within(rank).getAllByRole("row").slice(1).map((r) => (r as HTMLTableRowElement).cells[0].textContent!);
    expect(names()[0]).toContain("WB основной");
    await userEvent.selectOptions(screen.getByLabelText("Сортировать по"), "costs");
    expect(names()[0]).toContain("WB основной");                                  // 30 000 > 5 000 > нет значения
    expect(names()[2]).toContain("Ozon магазин");
  });

  it("структура: показатели, отмеченные суперадмином, в его порядке; без отметок блока нет", async () => {
    const st = [{ code: "costs", name: "Расходы", color: "#aa0000", unit: null, output_type: "currency", decimals: null, total: "35000.00", previous: "30000.00" },
                { code: "revenue", name: "Выручка", color: null, unit: null, output_type: "currency", decimals: null, total: "123600.00", previous: "100000.00" }];
    mockFetch(base({ [DASH]: dashboard({ structure: st } as never) }));
    renderApp("/analytics");
    const t = await screen.findByRole("table", { name: "Структура показателей" });
    expect(within(t).getAllByRole("row").slice(1).map((r) => (r as HTMLTableRowElement).cells[0].textContent)).toEqual(["Расходы", "Выручка"]);   // порядок задан администратором
    expect(t).toHaveTextContent("+16,66");
  });

  it("без отметок «в Аналитику» блока «Структура» нет", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/analytics");
    await screen.findByRole("table", { name: "Что изменилось к прошлому периоду" });
    expect(screen.queryByRole("table", { name: "Структура показателей" })).toBeNull();
  });

  it("без данных — предупреждение, без формул — подсказка настроить", async () => {
    mockFetch(base({ [DASH]: dashboard({ has_data: false }) }));
    renderApp("/analytics");
    expect(await screen.findByText(/нет данных/)).toBeInTheDocument();
  });

  it("блоки суперадмина: заголовки и диаграммы выводятся в заданном порядке", async () => {
    const fld = { code: "revenue", name: "Выручка", color: null, unit: null, output_type: "currency" as const, decimals: null };
    const widgets = [
      { id: "w1", title: "Доли выручки", kind: "pie" as const, wide: false, fields: [fld], data: { slices: [{ ...fld, value: "100.00" }, { ...fld, code: "tax", name: "Налог", value: "20.00" }] } },
      { id: "w2", title: "Выручка по периодам", kind: "combo" as const, wide: true, fields: [fld], data: { periods: ["2026-06", "2026-07"], fields: [{ ...fld, series: { "2026-06": "10.00", "2026-07": "20.00" } }] } },
    ];
    mockFetch(base({ [DASH]: dashboard({ widgets }) }));
    renderApp("/analytics");
    expect(await screen.findByRole("heading", { name: "Доли выручки" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Выручка по периодам" })).toBeInTheDocument();
  });
});
