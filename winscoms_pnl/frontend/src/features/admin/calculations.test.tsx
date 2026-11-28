import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { CalcDef, CalcFieldInfo } from "../../api/types";
import { me, mockFetch, ORG, report } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const A = "/api/v1/admin/calculations";
const def = (over: Partial<CalcDef> = {}): CalcDef => ({ id: "d1", report: "wildberries", code: "sales", name: "Продажи", expression: "[quantity]", output_type: "number", position: 10, is_active: true, version: 1, updated_at: "2026-07-01T00:00:00Z", ...over });
const FIELDS: CalcFieldInfo[] = [
  { key: "retailPriceWithDisc", label: "retailPriceWithDisc", type: "number", in_data: true, sample: "100" },
  { key: "quantity", label: "quantity", type: "number", in_data: true, sample: "2" },
  { key: "docTypeName", label: "docTypeName", type: "string", in_data: true, sample: "Продажа" },
  { key: "acquiringFee", label: "acquiringFee", type: "number", in_data: false, sample: null },
];
const routes = (defs: CalcDef[] = []) => ({
  "GET /api/v1/auth/me": me("admin", true),
  [`GET ${A}/wildberries/definitions`]: defs, [`GET ${A}/ozon/definitions`]: [],
  [`GET ${A}/wildberries/fields`]: FIELDS, [`GET ${A}/ozon/fields`]: [{ key: "delivery_commission.amount", label: "Доставка: Сумма", type: "number", in_data: false, sample: null }],
  "GET /api/v1/admin/organizations": [{ id: ORG, name: "ООО", is_active: true }],
});
async function openTab() {
  renderApp("/admin");
  await userEvent.click(await screen.findByRole("tab", { name: "Расчёты" }));
}

describe("вкладка «Расчёты»", () => {
  it("показывает поля выбранного отчёта; переключение отчёта подгружает его поля", async () => {
    mockFetch(routes());
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    const picker = await screen.findByRole("complementary", { name: "Поля отчёта" });
    expect(within(picker).getByText("retailPriceWithDisc")).toBeInTheDocument();
    expect(within(picker).getByText("нет в данных")).toBeInTheDocument();            // поле из справочника без данных помечено
    await userEvent.type(screen.getByLabelText("Поиск поля"), "doc");
    expect(within(picker).queryByText("quantity")).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Ozon" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    expect(await screen.findByText("Доставка: Сумма")).toBeInTheDocument();
    expect(screen.queryByText("retailPriceWithDisc")).toBeNull();
  });

  it("поля и операции вставляются в формулу из выбора; формула проверяется и сохраняется", async () => {
    const { calls } = mockFetch({
      ...routes(),
      [`POST ${A}/wildberries/validate`]: (_u: URL, init?: RequestInit) => (JSON.parse(String(init?.body)).expression.includes("[quantity]")
        ? { ok: true, mode: "row", mode_hint: "Построчно: выражение считается для каждой строки и суммируется", fields: ["quantity"], calcs: [] }
        : { ok: false, error: { message: "Поля «x» нет в данных этого отчёта.", pos: 0 } }),
      [`POST ${A}/wildberries/definitions`]: def({ code: "revenue", name: "Выручка", expression: "[retailPriceWithDisc] * [quantity]" }),
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Выручка");
    await userEvent.type(screen.getByLabelText(/^Код/), "revenue");
    expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();             // пока нет формулы
    await userEvent.click(await screen.findByText("retailPriceWithDisc", { selector: ".picker-label" }));
    await userEvent.click(screen.getByRole("button", { name: "Вставить ×" }));
    await userEvent.click(screen.getByText("quantity", { selector: ".picker-label" }));
    expect(screen.getByLabelText("Формула")).toHaveValue("[retailPriceWithDisc] * [quantity]");
    expect(await screen.findByText(/Формула корректна/)).toBeInTheDocument();
    expect(screen.getByText(/Построчно/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Поле «Выручка» сохранено")).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions"))!;
    expect(JSON.parse(String(post.init?.body))).toEqual({ code: "revenue", name: "Выручка", expression: "[retailPriceWithDisc] * [quantity]", output_type: "number", is_active: true });
  });

  it("ошибка формулы показывается с понятным текстом и блокирует сохранение", async () => {
    mockFetch({ ...routes(), [`POST ${A}/wildberries/validate`]: { ok: false, error: { message: "Поля «zzz» нет в данных этого отчёта.", pos: 4 } } });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "X");
    await userEvent.type(screen.getByLabelText(/^Код/), "x");
    await userEvent.type(screen.getByLabelText("Формула"), "[zzz] * 2");
    expect(await screen.findByText(/нет в данных этого отчёта/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
  });

  it("существующее поле: код не меняется, есть удаление и история версий; ошибка сервера при сохранении видна", async () => {
    mockFetch({
      ...routes([def()]),
      [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: ["quantity"], calcs: [] },
      [`PUT ${A}/wildberries/definitions/sales`]: () => new Response(JSON.stringify({ detail: { message: "Циклическая ссылка: {a} → {b} → {a}", pos: null } }), { status: 422, headers: { "content-type": "application/json" } }),
      [`GET ${A}/wildberries/definitions/sales/versions`]: [{ version: 1, action: "create", name: "Продажи", expression: "[quantity]", output_type: "number", is_active: true, changed_by: "u1", changed_at: "2026-07-01T10:00:00Z" }],
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Продажи" }));
    expect(screen.getByLabelText(/^Код/)).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Формула"), " + 1");
    await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText(/Циклическая ссылка/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "История изменений" }));
    expect(await screen.findByText("создано")).toBeInTheDocument();
  });

  it("вкладка доступна только в администрировании платформы", async () => {
    mockFetch({ ...routes(), "GET /api/v1/auth/me": me("admin", false) });
    renderApp("/admin");
    expect(screen.queryByRole("tab", { name: "Расчёты" })).toBeNull();
  });
});

describe("значения расчётов в отчётах", () => {
  const CALC = { periods: ["2026-07"], fields: [
    { code: "revenue", name: "Выручка (формула)", output_type: "currency", error: null, values: { "2026-07": "1234.50", total: "1234.50" } },
    { code: "ratio", name: "Доля возвратов", output_type: "percent", error: null, values: { "2026-07": null, total: null } },
    { code: "broken", name: "Сломано", output_type: "number", error: "Поля «ghost» нет в данных этого отчёта.", values: {} },
  ] };

  it("P&L показывает расчётные показатели выбранного маркетплейса; нет данных и ошибки видны явно", async () => {
    const { calls } = mockFetch({
      "GET /api/v1/auth/me": me(),
      [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [{ id: "a1", marketplace: "wildberries", name: "М", token_hint: "abcd", status: "active", last_validated_at: null, last_sync_at: null, created_at: "2026-07-01T00:00:00Z" }],
      [`GET /api/v1/orgs/${ORG}/reports/pnl`]: report(),
      [`GET /api/v1/orgs/${ORG}/reports/calculations`]: CALC,
    });
    renderApp("/pnl");
    const t = await screen.findByRole("table", { name: "Расчётные показатели" });
    expect(within(t).getByText("Выручка (формула)")).toBeInTheDocument();
    expect(within(t).getAllByText(/1 234,50/).length).toBeGreaterThan(0);
    expect(within(t).getAllByText("нет данных").length).toBeGreaterThan(0);
    expect(within(t).getByText(/Формула не вычислена/)).toBeInTheDocument();
    expect(calls.find((c) => c.url.pathname.endsWith("/reports/calculations"))!.url.searchParams.get("marketplace")).toBe("wildberries");
  });

  it("если расчётов нет — блок не показывается", async () => {
    mockFetch({
      "GET /api/v1/auth/me": me(),
      [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [{ id: "a1", marketplace: "wildberries", name: "М", token_hint: "abcd", status: "active", last_validated_at: null, last_sync_at: null, created_at: "2026-07-01T00:00:00Z" }],
      [`GET /api/v1/orgs/${ORG}/reports/pnl`]: report(),
      [`GET /api/v1/orgs/${ORG}/reports/calculations`]: { periods: [], fields: [] },
    });
    renderApp("/pnl");
    await screen.findByRole("region", { name: "Таблица P&L" });
    expect(screen.queryByRole("table", { name: "Расчётные показатели" })).toBeNull();
  });
});
