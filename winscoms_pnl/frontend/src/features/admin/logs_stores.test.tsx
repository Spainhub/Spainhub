import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

beforeEach(() => localStorage.clear());
const item = (over = {}) => ({ organization_id: ORG, organization_name: "ООО Ромашка", account_id: "a1", account_name: "WB основной", marketplace: "wildberries", status: "active", last_success_at: "2026-07-10T10:00:00Z",
  last_job: { status: "succeeded", error_code: null, error_message: "", at: "2026-07-10T10:00:00Z" }, jobs_ok_7d: 7, jobs_failed_7d: 0, records_7d: 500, last_data_date: "2026-07-10", lag_days: 0, days_with_data_30d: 28, problem: false, reasons: [], ...over });

describe("логи: диагностика магазинов", () => {
  it("проблемные магазины сверху с причинами; фильтр «только с проблемами»", async () => {
    mockFetch({ "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/logs/uploads": { total: 0, summary: {}, items: [] },
      "GET /api/v1/admin/logs/stores": { total: 2, problems: 1, items: [
        item({ account_id: "a2", account_name: "Ozon сбой", marketplace: "ozon", problem: true, reasons: ["ключ недействителен", "данные отстают на 5 дн."], last_success_at: null, last_job: { status: "failed", error_code: "auth_error", error_message: "Ключ отклонён", at: null }, jobs_failed_7d: 3, last_data_date: "2026-07-05", lag_days: 5 }),
        item()] } });
    renderApp("/logs");
    await userEvent.click(await screen.findByRole("tab", { name: "Магазины" }));
    const t = await screen.findByRole("table", { name: "Диагностика магазинов" });
    expect(within(t).getAllByRole("row")).toHaveLength(3);
    expect(t).toHaveTextContent("ключ недействителен; данные отстают на 5 дн.");
    expect(t).toHaveTextContent("Ключ отклонён");
    await userEvent.click(screen.getByLabelText(/Только с проблемами/));
    expect(within(screen.getByRole("table", { name: "Диагностика магазинов" })).getAllByRole("row")).toHaveLength(2);
  });
});
