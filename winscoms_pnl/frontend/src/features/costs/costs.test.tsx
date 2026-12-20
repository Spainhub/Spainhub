import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const B = `/api/v1/orgs/${ORG}`;
const ITEMS = [
  { marketplace: "wildberries", vendor_code: "ART-1", nm_id: 10, name: "Футболка", sold_qty: 5, cost_id: null, cost_per_unit: null, valid_from: null, covered: false },
  { marketplace: "ozon", vendor_code: "OZ-7", nm_id: 77, name: "Кружка", sold_qty: 3, cost_id: 9, cost_per_unit: "120.500000", valid_from: "2000-01-01", covered: true },
];
const base = (role: "admin" | "viewer" = "admin", extra = {}) => ({ "GET /api/v1/auth/me": me(role), [`GET ${B}/costs/items`]: ITEMS, ...extra });

describe("себестоимость по артикулу", () => {
  it("список артикулов с признаком «нет цены»; ввод цены в строке сохраняется (запятая → точка)", async () => {
    const { calls } = mockFetch(base("admin", { [`PUT ${B}/costs/items`]: { id: 1 } }));
    renderApp("/costs");
    const table = await screen.findByRole("table", { name: "Себестоимость по артикулам" });
    expect(within(table).getByText("нет цены")).toBeInTheDocument();
    expect(within(table).getByText("✓ задана")).toBeInTheDocument();
    expect((screen.getByLabelText("Себестоимость OZ-7") as HTMLInputElement).value).toBe("120.5");
    await userEvent.type(screen.getByLabelText("Себестоимость ART-1"), "42,5{Enter}");
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body))).toEqual({ marketplace: "wildberries", vendor_code: "ART-1", cost_per_unit: "42.5", valid_from: null });
  });

  it("неверная цена не отправляется; фильтр «Только без цены» уходит на сервер", async () => {
    const { calls } = mockFetch(base("admin", { [`PUT ${B}/costs/items`]: { id: 1 } }));
    renderApp("/costs");
    await screen.findByRole("table", { name: "Себестоимость по артикулам" });
    await userEvent.type(screen.getByLabelText("Себестоимость ART-1"), "abc{Enter}");
    expect(await screen.findByText("Неотрицательное число")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await userEvent.click(screen.getByLabelText("Только без цены"));
    await waitFor(() => expect(calls.filter((c) => c.url.pathname.endsWith("/costs/items")).at(-1)!.url.searchParams.get("only_missing")).toBe("true"));
  });

  it("наблюдатель видит цены, но не редактирует", async () => {
    mockFetch(base("viewer"));
    renderApp("/costs");
    const table = await screen.findByRole("table", { name: "Себестоимость по артикулам" });
    expect(within(table).queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("group", { name: "Добавить артикул" })).toBeNull();
  });
});
