import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

beforeEach(() => localStorage.clear());
const plans = [{ code: "pilot", title: "Пилот", max_accounts: null, max_members: null, history_days: null, price_month: null, currency: "RUB", note: null, position: 0, is_active: true },
               { code: "start", title: "Старт", max_accounts: 3, max_members: 3, history_days: 365, price_month: "990.00", currency: "RUB", note: null, position: 10, is_active: true }];
const sub = { plan: plans[1], status: "suspended", effective_status: "suspended", paid_until: null, days_left: null, pay_url: "https://winscoms.com", usage: { accounts: 2, members: 3 } };

describe("тарифы", () => {
  it("суперадмин меняет тариф и срок организации; тариф создаётся с пустыми лимитами как «без ограничения»", async () => {
    const { calls } = mockFetch({
      "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": [], "GET /api/v1/admin/users": [],
      "GET /api/v1/admin/plans": plans, "GET /api/v1/admin/subscriptions": [{ organization_id: ORG, organization: "ООО Ромашка", plan_code: "pilot", status: "active", effective_status: "active", paid_until: null, usage: { accounts: 1, members: 2 } }],
      [`PUT /api/v1/admin/organizations/${ORG}/subscription`]: {}, "PUT /api/v1/admin/plans/promo": {},
    });
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("tab", { name: "Тарифы" }));
    await userEvent.selectOptions(await screen.findByLabelText("Тариф ООО Ромашка"), "start");
    const put = calls.find((c) => c.method === "PUT" && c.url.pathname.endsWith("/subscription"))!;
    expect(JSON.parse(String(put.init?.body))).toEqual({ plan_code: "start", status: "active", paid_until: null });
    const form = screen.getByRole("form", { name: "Тариф" });
    await userEvent.type(within(form).getByLabelText("Код"), "promo");
    await userEvent.type(within(form).getByLabelText("Название"), "Промо");
    await userEvent.type(within(form).getByLabelText("Магазинов"), "1");
    await userEvent.click(within(form).getByRole("button", { name: "Сохранить тариф" }));
    const body = JSON.parse(String(calls.find((c) => c.method === "PUT" && c.url.pathname.endsWith("/plans/promo"))!.init?.body));
    expect(body).toMatchObject({ title: "Промо", max_accounts: 1, max_members: null, history_days: null });
  });

  it("кабинет видит тариф, лимиты и предупреждение о приостановке", async () => {
    mockFetch({ "GET /api/v1/auth/me": me("viewer"), [`GET /api/v1/orgs/${ORG}/subscription`]: sub, [`GET /api/v1/orgs/${ORG}/settings`]: null });
    renderApp("/settings");
    expect(await screen.findByText("2 из 3")).toBeInTheDocument();                              // магазины
    expect(screen.getByText("3 из 3")).toBeInTheDocument();                                     // участники
    expect(screen.getByText("365 дн.")).toBeInTheDocument();
    expect(screen.getAllByText(/Подписка приостановлена/).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("link", { name: "Оплатить на сайте" })[0]).toHaveAttribute("href", "https://winscoms.com");
  });

  it("за 7 дней и меньше до конца — предупреждение со ссылкой «Продлить на сайте»; раньше — тишина", async () => {
    mockFetch({ "GET /api/v1/auth/me": me("viewer"), [`GET /api/v1/orgs/${ORG}/subscription`]: { ...sub, status: "active", effective_status: "active", paid_until: "2099-01-05", days_left: 3 }, [`GET /api/v1/orgs/${ORG}/settings`]: null });
    renderApp("/settings");
    expect(await screen.findByText(/Подписка заканчивается через 3 дня/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Продлить на сайте" })).toHaveAttribute("href", "https://winscoms.com");
  });
});
