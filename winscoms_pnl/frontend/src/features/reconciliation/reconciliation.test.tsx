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
  it("показывает расхождения WB, id отчёта целиком и разбивку Ozon", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    await screen.findByRole("option", { name: /WB · WB-1/ });
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Отчёт" }), "all");
    expect(await screen.findByRole("button", { name: /WB · WB-1 · отчёт 25000000000000123/ })).toBeInTheDocument();
    expect(screen.getByText(/⚠/)).toBeInTheDocument();                       // логистика 50 против 30
    expect(screen.getByRole("button", { name: /Ozon · OZ-1/ })).toBeInTheDocument();
    expect(screen.getByText(/разных основаниях/)).toBeInTheDocument();
    expect(screen.getByText(/часть строк не загружена/)).toBeInTheDocument();           // подсказка у строки с расхождением
    expect(screen.getByText("К выплате на банк")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Строки, для которых нет сводки WB" })).toBeInTheDocument();
  });

  it("отчёт выбирается из списка: по умолчанию показан самый свежий, остальные не загромождают страницу", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    await screen.findByRole("option", { name: /WB · WB-1/ });
    const sel = screen.getByRole("combobox", { name: "Отчёт" });
    expect(await screen.findByRole("button", { name: /Ozon · OZ-1/ })).toBeInTheDocument();         // самый свежий по концу периода
    expect(screen.queryByRole("button", { name: /WB · WB-1/ })).toBeNull();
    await userEvent.selectOptions(sel, within(sel).getByRole("option", { name: /WB · WB-1/ }));
    expect(await screen.findByRole("button", { name: /WB · WB-1/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Ozon · OZ-1/ })).toBeNull();
  });

  it("итоги сверки, сворачивание совпавших периодов и фильтр «только с расхождениями»", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    expect(await screen.findByLabelText("Итоги сверки")).toHaveTextContent("расхождений 1");
    expect(screen.queryByText("Услуги доставки")).toBeNull();                             // Ozon совпал — свёрнут
    await userEvent.click(screen.getByRole("button", { name: /Ozon · OZ-1/ }));
    expect(screen.getByText("Услуги доставки")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: /Только с расхождениями/ }));
    expect(screen.queryByRole("button", { name: /Ozon · OZ-1/ })).toBeNull();
    expect(screen.getByRole("button", { name: /WB · WB-1/ })).toBeInTheDocument();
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
    await screen.findByText(/отчёт 25000000000000123/);
    expect(screen.queryByRole("button", { name: "Получить сводки" })).toBeNull();
  });
});
