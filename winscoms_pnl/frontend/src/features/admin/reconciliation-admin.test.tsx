import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { me, mockFetch } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const R = "/api/v1/admin/reconciliation";
const rule = (id: number, over = {}) => ({ id, source: "wb_report", code: `c${id}`, title: `Правило ${id}`, kind: "compare", theirs_path: "deliveryServiceSum", agg: "number", ours_kind: "raw_sum", ours_ref: "deliveryService", theirs_abs: false, ours_abs: false, tolerance: "1.00", hint: null, enabled: true, position: id * 10, ...over });
const summary = { id: 7, org: "ООО Ромашка", account: "WB-1", account_id: "acc-1", external_id: "25000000000000123", period_from: "2026-07-01", period_to: "2026-07-07", fetched_at: "2026-12-10T10:00:00Z", excluded: false, payload: { forPaySum: "200.00", reportId: 25000000000000123 } };
const base = (extra = {}) => ({
  "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/users": [],
  [`GET ${R}/rules`]: [rule(1), rule(2, { enabled: false })], [`GET ${R}/catalog`]: { paths: [{ path: "deliveryServiceSum", type: "str", sample: "50.00", count: 3 }], raw_fields: ["deliveryService"], line_types: [] },
  [`GET ${R}/raw`]: { total: 1, items: [summary] }, ...extra,
});
async function open(tab: string) {
  renderApp("/admin");
  await userEvent.click(await screen.findByRole("tab", { name: "Сверка" }));
  if (tab) await userEvent.click(await screen.findByRole("tab", { name: tab }));
}

describe("админ: настройка сверки", () => {
  it("правила: включение/выключение отправляется на сервер, порядок и создание", async () => {
    const { calls } = mockFetch(base({ [`PUT ${R}/rules/2`]: rule(2), [`PUT ${R}/rules-order`]: null, [`POST ${R}/rules`]: rule(3) }));
    await open("");
    await screen.findByText("Правило 1");
    await userEvent.click(screen.getByRole("checkbox", { name: "Показывать: Правило 2" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/rules/2"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body))).toMatchObject({ enabled: true, code: "c2" });
    await userEvent.click(screen.getByRole("button", { name: "Ниже: Правило 1" }));
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith("/rules-order"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith("/rules-order"))!.init?.body))).toEqual({ ids: [2, 1] });

    await userEvent.click(screen.getAllByRole("button", { name: "+ Правило" })[0]);
    await userEvent.type(screen.getByLabelText("Код"), "mine");
    await userEvent.type(screen.getByLabelText("Название"), "Моё");
    await userEvent.type(screen.getByLabelText("Путь в сводке"), "deliveryServiceSum");
    await userEvent.type(screen.getByLabelText("Наша ссылка"), "deliveryService");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toMatchObject({ source: "wb_report", code: "mine", kind: "compare", ours_kind: "raw_sum", ours_ref: "deliveryService", theirs_path: "deliveryServiceSum" });
  });

  it("сырые данные: список сводок, содержимое целиком и исключение из сверки", async () => {
    const { calls } = mockFetch(base({ [`PUT ${R}/raw/7`]: null }));
    await open("Сырые данные");
    expect(await screen.findByText("25000000000000123")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Данные" }));
    expect(screen.getByLabelText("Содержимое сводки")).toHaveTextContent('"forPaySum": "200.00"');
    await userEvent.click(screen.getByRole("checkbox", { name: /В сверке: 25000000000000123/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/raw/7"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body))).toEqual({ excluded: true });
  });
});
