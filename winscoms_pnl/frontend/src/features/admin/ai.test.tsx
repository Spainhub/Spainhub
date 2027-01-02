import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

beforeEach(() => localStorage.clear());
const on = { enabled: true, configured: true, model: "deepseek-chat", calls_24h: 2, last_call: null, last_error: null };
const base = (extra = {}) => ({ "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/users": [], ...extra });

async function openTab() {
  renderApp("/admin");
  await userEvent.click(await screen.findByRole("tab", { name: "ИИ-помощник" }));
}

describe("ИИ-помощник в администрировании", () => {
  it("выключен: объясняет, как включить, кнопок нет", async () => {
    mockFetch(base({ "GET /api/v1/admin/ai/status": { ...on, enabled: false, configured: false } }));
    await openTab();
    expect((await screen.findAllByText(/AI_ENABLED=true/)).length).toBeGreaterThan(1);                    // статус и инструкция
    expect(screen.queryByRole("button", { name: "Предложить статьи" })).toBeNull();
  });

  it("предложения → «Что изменится» → применяется только выбранное", async () => {
    const { calls } = mockFetch(base({
      "GET /api/v1/admin/ai/status": on,
      "POST /api/v1/admin/ai/accruals/suggest-mapping": { unmapped: 2, suggestions: [
        { line_code: "type:50", class_code: "ads", reason: "реклама", name: "Реклама", amount: "-100.00", lines: 3 },
        { line_code: "type:51", class_code: "comm", reason: "комиссия", name: "Комиссия", amount: "-20.00", lines: 1 }] },
      "POST /api/v1/admin/accruals/mapping/preview": { classes: [{ class_code: "ads", title: "Реклама", currency: "RUB", before: { amount: "0" }, after: { amount: "-100.00" }, delta: "-100.00", changed: true }], moved_total: 1, totals_equal: true },
      "PUT /api/v1/admin/accruals/mapping": { updated: 1 },
    }));
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Предложить статьи" }));
    const t = await screen.findByRole("table", { name: "Предложения ИИ" });
    expect(screen.getByRole("button", { name: "Применить выбранное" })).toBeDisabled();            // сначала посмотреть последствия
    await userEvent.click(within(t).getByLabelText("Принять type:51"));                              // снимаем вторую
    await userEvent.click(screen.getByRole("button", { name: "Что изменится" }));
    expect(await screen.findByRole("table", { name: "Что изменится от привязки" })).toHaveTextContent("-100.00");
    await userEvent.click(screen.getByRole("button", { name: "Применить выбранное" }));
    expect(await screen.findByText("Привязано строк: 1")).toBeInTheDocument();
    const put = calls.find((c) => c.method === "PUT")!;
    expect(JSON.parse(String(put.init?.body))).toEqual([{ line_code: "type:50", class_code: "ads" }]);
  });
});

describe("подсказка формулы от ИИ в редакторе", () => {
  const A = "/api/v1/admin/calculations";
  const calcRoutes = (status: object) => base({
    [`GET ${A}/wildberries/definitions`]: [], [`GET ${A}/wildberries/filters`]: [], [`GET ${A}/wildberries/fields`]: [{ key: "quantity", label: "quantity", type: "number", in_data: true, sample: "2" }],
    "GET /api/v1/admin/organizations": [{ id: ORG, name: "ООО", is_active: true }], "GET /api/v1/admin/ai/status": status,
    "POST /api/v1/admin/ai/formulas/suggest": { name: "Штуки", expression: "SUM([quantity])", output_type: "integer", explanation: "Сумма количества.", valid: true, error: null, mode_hint: "По итогам" },
  });
  async function openEditor() {
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("tab", { name: "Расчёты" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
  }

  it("ИИ включён: описание → формула подставлена в редактор, ничего не сохранено", async () => {
    const { calls } = mockFetch(calcRoutes(on));
    await openEditor();
    await userEvent.type(await screen.findByLabelText("Описание формулы"), "сколько штук продано");
    await userEvent.click(screen.getByRole("button", { name: "Подсказать формулу (ИИ)" }));
    expect(await screen.findByText(/Формула подставлена в редактор/)).toBeInTheDocument();
    expect(screen.getByLabelText("Формула")).toHaveValue("SUM([quantity])");
    expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions"))).toBe(false);
  });

  it("ИИ выключен: поля подсказки нет", async () => {
    mockFetch(calcRoutes({ ...on, enabled: false, configured: false }));
    await openEditor();
    await screen.findByLabelText("Формула");
    expect(screen.queryByLabelText("Описание формулы")).toBeNull();
  });
});
