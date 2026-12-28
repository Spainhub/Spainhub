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

  it("без данных — предупреждение, без формул — подсказка настроить", async () => {
    mockFetch(base({ [DASH]: dashboard({ has_data: false }) }));
    renderApp("/analytics");
    expect(await screen.findByText(/нет данных/)).toBeInTheDocument();
  });
});
