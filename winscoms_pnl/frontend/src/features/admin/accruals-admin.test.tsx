import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { me, mockFetch } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const A = "/api/v1/admin/accruals";
const line = (code: string, over = {}) => ({ line_code: code, type_id: 33, name: "Комиссия за продажу", description: "d", scopes: ["item"], sources: ["by_day", "posting"], count: 4, amount: "-120.50", currency: "RUB", class_code: null, ...over });
const base = (extra = {}) => ({
  "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [{ id: "o1", name: "ООО Ромашка", is_active: true }], "GET /api/v1/admin/users": [],
  [`GET ${A}/classes`]: [{ code: "commission", title: "Комиссия", note: null, position: 10 }],
  [`GET ${A}/catalog`]: { lines: [line("type:33"), line("total", { type_id: null, name: null, scopes: ["total"], sources: ["by_day"] })], unclassified: 2, types_without_lines: [{ type_id: 99, name: "Редкий" }] },
  [`GET ${A}/dimensions`]: { dimensions: [], periods: [], filters: [], product_columns: ["FBO Ozon SKU ID", "Категория"] },
  ...extra,
});
async function open(sub = "") {
  renderApp("/admin");
  await userEvent.click(await screen.findByRole("tab", { name: "Начисления Ozon" }));
  if (sub) await userEvent.click(await screen.findByRole("tab", { name: sub }));
}

describe("админ: начисления Ozon", () => {
  it("показывает строки без статьи и сохраняет привязку к статье", async () => {
    const { calls } = mockFetch(base({ [`PUT ${A}/mapping`]: { updated: 1 } }));
    await open();
    expect(await screen.findByText("Без статьи: 2. Они попадают в «Не классифицировано».")).toBeInTheDocument();
    expect(screen.getByText("Комиссия за продажу")).toBeInTheDocument();
    expect(screen.getByText(/Типы из справочника Ozon без строк \(1\)/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Статья для type:33"), "commission");
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/mapping"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith("/mapping"))!.init?.body))).toEqual([{ line_code: "type:33", class_code: "commission" }]);
  });

  it("создаёт статью", async () => {
    const { calls } = mockFetch(base({ [`PUT ${A}/classes`]: [] }));
    await open();
    await userEvent.type(await screen.findByLabelText("Код статьи"), "ads");
    await userEvent.type(screen.getByLabelText("Название статьи"), "Реклама");
    await userEvent.click(screen.getByRole("button", { name: "Добавить статью" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/classes"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body))).toEqual([{ code: "ads", title: "Реклама", position: 20 }]);
  });

  it("конструктор отчёта отправляет выбранные разрезы и фильтры и показывает итоги", async () => {
    const { calls } = mockFetch(base({ [`POST ${A}/report`]: {
      rows: [{ amount: "-120.50", lines: 4, currency: "RUB", period: "2026-11-01", dims: { class: "Комиссия" } }], truncated: false, totals: [{ currency: "RUB", amount: "-120.50", lines: 4 }] } }));
    await open("Конструктор отчёта");
    await screen.findByRole("option", { name: "ООО Ромашка" });
    await userEvent.selectOptions(screen.getByLabelText("Кабинет отчёта"), "o1");
    await userEvent.click(screen.getByRole("checkbox", { name: /Начисления по отправлениям/ }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Не классифицировано" }));
    await userEvent.click(screen.getByRole("button", { name: "Построить" }));
    expect(await screen.findByLabelText("Результат отчёта")).toHaveTextContent("Итого");
    const body = JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/report"))!.init?.body));
    expect(body).toMatchObject({ org_id: "o1", period: "month", dimensions: ["class"], filters: { source: ["posting"], class_code: ["_none"] } });
  });

  it("разрез по свойству товара из отчёта «Товары» отправляет колонки SKU", async () => {
    const { calls } = mockFetch(base({ [`POST ${A}/report`]: { rows: [], truncated: false, totals: [] } }));
    await open("Конструктор отчёта");
    await userEvent.click(await screen.findByRole("checkbox", { name: "Свойство: Категория" }));
    await userEvent.click(await screen.findByRole("checkbox", { name: "SKU в колонке: FBO Ozon SKU ID" }));
    await userEvent.click(screen.getByRole("button", { name: "Построить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/report"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith("/report"))!.init?.body))).toMatchObject({ dimensions: ["class", "attr:Категория"], product_keys: ["FBO Ozon SKU ID"] });
  });
});
