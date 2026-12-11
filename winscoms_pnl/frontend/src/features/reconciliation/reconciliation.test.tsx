import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const B = `/api/v1/orgs/${ORG}`;
const item = (code: string, title: string, mp: number, ours: number) => ({ code, title, marketplace: mp, ours, diff: ours - mp, status: Math.abs(ours - mp) <= 1 ? "ok" : "diff" });
const data = {
  wildberries: [{ account: "WB-1", report_id: "25000000000000123", date_from: "2026-07-01", date_to: "2026-07-07", rows_loaded: 2, payout: 199.5, status: "diff",
    items: [item("retailAmountSum", "Розничные продажи", 300, 300), item("deliveryServiceSum", "Логистика", 50, 30)] }],
  ozon: [{ account: "OZ-1", date_from: "2026-07-01", date_to: "2026-07-31", sales: { amount: 1000, fee: -150 }, returns: { amount: -100, fee: 10 },
    services: [{ name: "Услуги доставки", amount: -70 }], accrued: 690, opening_balance: 0, closing_balance: 690, payments: 500, status: "ok", items: [item("sales", "Продажи", 1000, 1000)] }],
  fetched_at: "2026-12-11T10:00:00Z", note: "Ozon: баланс и реализация на разных основаниях.",
};
const base = (role: "admin" | "viewer", extra = {}) => ({ "GET /api/v1/auth/me": me(role), [`GET ${B}/reconciliation`]: data, ...extra });

describe("сверка с маркетплейсами", () => {
  it("показывает расхождения WB, id отчёта целиком и разбивку Ozon", async () => {
    mockFetch(base("admin"));
    renderApp("/reconciliation");
    expect(await screen.findByText(/отчёт 25000000000000123/)).toBeInTheDocument();
    expect(screen.getByText(/⚠/)).toBeInTheDocument();                       // логистика 50 против 30
    expect(screen.getByText("Услуги доставки")).toBeInTheDocument();
    expect(screen.getByText(/разных основаниях/)).toBeInTheDocument();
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
