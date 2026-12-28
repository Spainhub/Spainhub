import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { dashboard, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const MEMBERS = `/api/v1/orgs/${ORG}/members`;
const S = `/api/v1/orgs/${ORG}/settings`;
const withAccess = (sections: string[] | null) => { const m = me("viewer"); m.memberships[0].sections = sections as never; m.memberships[0].position = "accountant"; return m; };

beforeEach(() => localStorage.clear());

describe("доступ к разделам, который выдаёт владелец", () => {
  it("коллега видит в меню только выданные разделы; закрытый раздел ведёт на первый доступный", async () => {
    mockFetch({ "GET /api/v1/auth/me": withAccess(["pnl", "costs"]), [`GET ${ORG ? `/api/v1/orgs/${ORG}/seller-accounts` : ""}`]: [], [`GET /api/v1/orgs/${ORG}/reports/dashboard`]: dashboard() });
    renderApp("/analytics");                                                   // аналитика не выдана
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    expect(within(nav).getByRole("link", { name: "P&L отчёт" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Себестоимость" })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Аналитика" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Дашборд" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Сверка" })).toBeNull();
    expect(within(nav).getByRole("link", { name: "Подключения" })).toBeInTheDocument();   // вспомогательные страницы открыты
  });

  it("без ограничений (sections = null) видны все разделы", async () => {
    mockFetch({ "GET /api/v1/auth/me": withAccess(null), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [], [`GET ${S}`]: null });
    renderApp("/settings");
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    for (const n of ["Дашборд", "Аналитика", "P&L отчёт", "Сверка", "Себестоимость"]) expect(within(nav).getByRole("link", { name: n })).toBeInTheDocument();
  });

  it("владелец добавляет коллегу: должность подставляет разделы, их можно изменить; у существующего — переключатели", async () => {
    const { calls } = mockFetch({
      "GET /api/v1/auth/me": me(), [`GET ${S}`]: null,
      [`GET ${MEMBERS}`]: [{ user_id: "u2", email: "dir@example.com", full_name: null, role: "viewer", position: "director", sections: ["dashboard"] }],
      [`POST ${MEMBERS}`]: { user_id: "u3" }, [`PATCH ${MEMBERS}/u2`]: { user_id: "u2" },
    });
    renderApp("/settings");
    const form = await screen.findByRole("form", { name: "Новый участник" });
    await userEvent.selectOptions(within(form).getByLabelText("Должность"), "accountant");
    const boxes = within(form).getByRole("group", { name: "Доступные разделы" });
    expect(within(boxes).getByLabelText("Сверка")).toBeChecked();
    expect(within(boxes).getByLabelText("Дашборд")).not.toBeChecked();
    await userEvent.click(within(boxes).getByLabelText("Дашборд"));
    await userEvent.type(within(form).getByLabelText("Логин (email)"), "acc@example.com");
    await userEvent.type(within(form).getByLabelText(/Пароль/), "very-long-password-1");
    await userEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    const post = calls.find((c) => c.method === "POST" && c.url.pathname === MEMBERS)!;
    const body = JSON.parse(String(post.init?.body));
    expect(body.position).toBe("accountant");
    expect(body.sections).toEqual(["dashboard", "pnl", "reconciliation", "costs", "expenses"]);

    const row = within(await screen.findByRole("group", { name: "Доступ dir@example.com" }));
    expect(row.getByLabelText("Дашборд")).toBeChecked();
    expect(row.getByLabelText("P&L отчёт")).not.toBeChecked();
    await userEvent.click(row.getByLabelText("P&L отчёт"));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(JSON.parse(String(patch.init?.body)).sections).toEqual(["dashboard", "pnl"]);
  });
});
