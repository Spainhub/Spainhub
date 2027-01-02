import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const B = `/api/v1/orgs/${ORG}`;
const item = (code: string, title: string, mp: number, ours: number) => ({ code, title, marketplace: mp, ours, diff: ours - mp, status: Math.abs(ours - mp) <= 1 ? "ok" : "diff" });
const data = {
  summary: { wb_reports: 1, wb_ok: 0, wb_diff: 1, wb_missing: 0, wb_unmatched: 1, ozon_windows: 1, ozon_ok: 1, ozon_diff: 0, wb_diff_total: 20 },
  unmatched: [{ account: "WB-1", report_id: "777", rows: 12, date_from: "2026-07-20", date_to: "2026-07-26" }],
  wildberries: [{ account_id: "a1", account: "WB-1", report_id: "25000000000000123", date_from: "2026-07-01", date_to: "2026-07-07", rows_loaded: 2, payout: 199.5, status: "diff", diff_total: 20, info: [{ code: "bankPaymentSum", title: "К выплате на банк", value: "199.50", text: false }], lists: [],
    items: [item("retailAmountSum", "Розничные продажи", 300, 300), { ...item("deliveryServiceSum", "Логистика", 50, 30), pct: -40, hint: "Логистика: у нас меньше — часть строк не загружена" }] }],
  ozon: [{ account: "OZ-1", date_from: "2026-07-01", date_to: "2026-07-31", accrued: 690, info: [{ code: "accrued", title: "Начислено", value: 690, text: false }], lists: [{ code: "services", title: "Услуги", rows: [{ name: "Услуги доставки", value: -70 }] }], status: "ok", computed_accrued: 690, self_check_diff: 0, items: [item("sales", "Продажи", 1000, 1000)] }],
  fetched_at: "2026-12-11T10:00:00Z", note: "Ozon: баланс и реализация на разных основаниях.",
};
const base = (role: "admin" | "viewer", extra = {}) => ({ "GET /api/v1/auth/me": me(role), [`GET ${B}/reconciliation`]: data, ...extra });

describe("сверка с маркетплейсами", () => {
  const more = (re: RegExp) => screen.findByRole("button", { name: re });

  it("список отчётов: расхождение WB, id отчёта целиком, разбивка Ozon раскрывается по кнопке", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    const tbl = await screen.findByRole("table", { name: "Загруженные отчёты" });
    expect(within(tbl).getAllByRole("row")).toHaveLength(3);                                // шапка + WB + Ozon
    expect(within(tbl).getByText("25000000000000123")).toBeInTheDocument();
    await userEvent.click(await more(/Подробнее: WB · WB-1/));
    expect(screen.getByText(/⚠/)).toBeInTheDocument();                                       // логистика 50 против 30
    expect(screen.getByText(/часть строк не загружена/)).toBeInTheDocument();
    expect(screen.getByText("К выплате на банк")).toBeInTheDocument();
    await userEvent.click(await more(/Подробнее: Ozon · OZ-1/));
    expect(screen.getByText("Услуги доставки")).toBeInTheDocument();
    expect(screen.queryByText(/нет сводки WB/)).toBeNull();                                 // «строки без сводки» пользователю не показываем
  });

  it("маркетплейс и магазин сужают список", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    await screen.findByRole("table", { name: "Загруженные отчёты" });
    await userEvent.click(screen.getByRole("tab", { name: "Ozon" }));
    expect(screen.queryByText("25000000000000123")).toBeNull();
    expect(screen.getAllByText("OZ-1").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("tab", { name: "Wildberries" }));
    expect(screen.getByText("25000000000000123")).toBeInTheDocument();
  });

  it("итоги остаются, фильтр «только с расхождениями» убирает совпавшие", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    expect(await screen.findByLabelText("Итоги сверки")).toHaveTextContent("с расхождением 1");
    await userEvent.click(screen.getByRole("checkbox", { name: /Только с расхождениями/ }));
    expect(screen.queryByRole("button", { name: /Подробнее: Ozon/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Подробнее: WB/ })).toBeInTheDocument();
  });

  it("окно просмотра — 10 строк, остальные на следующей странице", async () => {
    const wb = Array.from({ length: 12 }, (_, i) => ({ ...data.wildberries[0], report_id: String(100 + i), date_to: `2026-06-${String(10 + i).padStart(2, "0")}`, status: "ok", diff_total: 0 }));
    mockFetch(base("admin", { [`GET ${B}/reconciliation`]: { ...data, wildberries: wb, ozon: [] } }));
    renderApp("/reconciliation");
    const tbl = await screen.findByRole("table", { name: "Загруженные отчёты" });
    expect(within(tbl).getAllByRole("row")).toHaveLength(11);
    await userEvent.click(screen.getByRole("button", { name: /Вперёд/ }));
    expect(within(screen.getByRole("table", { name: "Загруженные отчёты" })).getAllByRole("row")).toHaveLength(3);
  });

  it("администратор получает сводки; ошибка магазина видна", async () => {
    const { calls } = mockFetch(base("admin", { [`POST ${B}/reconciliation/refresh`]: { results: [{ account: "WB-1", ok: false, message: "Лимит WB: повторите через 60 с" }] } }));
    renderApp("/reconciliation");
    await userEvent.click(await screen.findByRole("button", { name: "Получить сводки" }));
    expect(await screen.findByText(/Лимит WB/)).toBeInTheDocument();
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
  });

  it("читатель не видит кнопку загрузки", async () => {
    mockFetch(base("viewer"));
    renderApp("/reconciliation");
    expect(await screen.findByText("25000000000000123")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Получить сводки" })).toBeNull();
  });
});
