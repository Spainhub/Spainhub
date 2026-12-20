import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { LogUser } from "../../api/types";
import { me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const ORGS = [{ id: ORG, name: "ООО Ромашка", is_active: true }, { id: "org-2", name: "ИП Лютик", is_active: true }];
const USERS = [
  { id: "u1", email: "owner@example.com", full_name: "Владелец", is_active: true, is_platform_admin: true, memberships: [] },
  { id: "u2", email: "seller@example.com", full_name: null, is_active: true, is_platform_admin: false, memberships: [{ organization_id: ORG, organization_name: "ООО Ромашка", role: "admin" }] },
];
const adm = (extra: Record<string, unknown> = {}) => ({ "GET /api/v1/auth/me": me("admin", true), "GET /api/v1/admin/organizations": ORGS, "GET /api/v1/admin/users": USERS, ...extra });

describe("видимость разделов", () => {
  it("обычный пользователь не видит «Администрирование» и «Логи» и не может открыть их по ссылке", async () => {
    mockFetch({ "GET /api/v1/auth/me": me("admin", false), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [] });
    const a = renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    expect(nav).not.toHaveTextContent("Администрирование");
    expect(nav).not.toHaveTextContent("Логи");
    expect(nav).not.toHaveTextContent("Расчёты");
    a.unmount();
    for (const path of ["/admin", "/logs"]) {
      mockFetch({ "GET /api/v1/auth/me": me("member", false), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [] });
      const r = renderApp(path);
      expect(await screen.findByRole("heading", { name: "Подключения" })).toBeInTheDocument();
      expect(screen.queryByText(/Нет доступа/)).toBeNull();
      r.unmount();
    }
  });

  it("администратор платформы видит «Администрирование» и «Логи»", async () => {
    mockFetch(adm({ [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [] }));
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    expect(nav).toHaveTextContent("Администрирование");
    expect(nav).toHaveTextContent("Логи");
  });
});

describe("администрирование: пользователи, пароли и права", () => {
  it("обычный пользователь: по умолчанию «Администратор личного кабинета» — подключит магазины и добавит коллег", async () => {
    const { calls } = mockFetch(adm({ "POST /api/v1/admin/users": { id: "u9" } }));
    renderApp("/admin");
    const form = await screen.findByRole("form", { name: "Новый пользователь" });
    await userEvent.type(within(form).getByLabelText("Логин (email)"), "new@example.com");
    await userEvent.type(within(form).getByLabelText("Пароль (от 12 символов)"), "long-enough-password");
    await userEvent.selectOptions(within(form).getByLabelText("Личный кабинет (организация)"), ORG);
    expect((within(form).getByLabelText("Права в организации") as HTMLSelectElement).value).toBe("admin");
    await userEvent.click(within(form).getByRole("button", { name: "Создать" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toMatchObject({ email: "new@example.com", organization_id: ORG, role: "admin" });
  });

  it("список с организациями и правами; смена логина, пароля, роли и прав в организации", async () => {
    const { calls } = mockFetch(adm({ "PATCH /api/v1/admin/users/u2": USERS[1], [`PATCH /api/v1/admin/organizations/${ORG}/members/u2`]: { status: "ok" }, [`POST /api/v1/admin/organizations/org-2/members`]: { status: "ok" } }));
    renderApp("/admin");
    expect(await screen.findByText("ООО Ромашка · Администратор личного кабинета")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Изменить seller@example.com" }));
    const form = await screen.findByRole("form", { name: "Данные пользователя" });
    await userEvent.clear(within(form).getByLabelText("Логин (email)")); await userEvent.type(within(form).getByLabelText("Логин (email)"), "new-login@example.com");
    await userEvent.type(within(form).getByLabelText(/Новый пароль/), "another-long-password");
    await userEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await screen.findByText(/Прежние сессии пользователя завершены/);
    expect(JSON.parse(String(calls.find((c) => c.method === "PATCH" && c.url.pathname === "/api/v1/admin/users/u2")!.init?.body))).toEqual({ email: "new-login@example.com", password: "another-long-password" });
    await userEvent.selectOptions(screen.getByLabelText("Права в ООО Ромашка"), "viewer");
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith(`/organizations/${ORG}/members/u2`) && c.method === "PATCH")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith(`/organizations/${ORG}/members/u2`))!.init?.body))).toEqual({ role: "viewer" });
    await userEvent.selectOptions(screen.getByLabelText("Добавить в организацию"), "org-2");
    await userEvent.selectOptions(screen.getByLabelText("Права в новой организации"), "member");
    await userEvent.click(screen.getByRole("button", { name: "Добавить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/organizations/org-2/members"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith("/organizations/org-2/members"))!.init?.body))).toEqual({ user_id: "u2", role: "member" });
  });

  it("свою учётную запись нельзя отключить и лишить роли администратора", async () => {
    mockFetch(adm());
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("button", { name: "Изменить owner@example.com" }));
    const form = await screen.findByRole("form", { name: "Данные пользователя" });
    expect(within(form).getByLabelText(/Доступ разрешён/)).toBeDisabled();
    expect(within(form).queryByLabelText(/Администратор платформы/)).toBeNull();
  });
});

describe("удаление пользователей и кабинеты", () => {
  it("удаление пользователя с подтверждением", async () => {
    const { calls } = mockFetch(adm({ "DELETE /api/v1/admin/users/u2": null }));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("button", { name: "Удалить seller@example.com" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url.pathname === "/api/v1/admin/users/u2")).toBe(true));
    expect(await screen.findByText(/seller@example.com удалён/)).toBeInTheDocument();
  });

  it("удаление кабинета с подтверждением", async () => {
    const { calls } = mockFetch(adm({ [`DELETE /api/v1/admin/organizations/${ORG}`]: null }));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("button", { name: "Удалить кабинет ООО Ромашка" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url.pathname === `/api/v1/admin/organizations/${ORG}`)).toBe(true));
  });

  it("переименование кабинета и открытие в режиме просмотра", async () => {
    const { calls } = mockFetch(adm({ [`PATCH /api/v1/admin/organizations/${ORG}`]: ORGS[0], [`POST /api/v1/admin/organizations/${ORG}/view`]: null, [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [] }));
    renderApp("/admin");
    await userEvent.click(await screen.findByRole("button", { name: "Переименовать ООО Ромашка" }));
    const input = screen.getByLabelText("Название личного кабинета");
    await userEvent.clear(input); await userEvent.type(input, "Новая Ромашка");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(JSON.parse(String(calls.find((c) => c.method === "PATCH")!.init?.body))).toEqual({ name: "Новая Ромашка" }));
    await userEvent.click(await screen.findByRole("button", { name: "Открыть кабинет ООО Ромашка" }));
    expect(await screen.findByText(/Режим просмотра: личный кабинет «ООО Ромашка»/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith(`/organizations/${ORG}/view`))).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Выйти из просмотра" }));
    await waitFor(() => expect(screen.queryByText(/Режим просмотра/)).toBeNull());
  });
});

describe("участники организации (владелец добавляет коллег)", () => {
  const S = `/api/v1/orgs/${ORG}/settings`, M = `/api/v1/orgs/${ORG}/members`;
  const members = [{ user_id: "u1", email: "owner@example.com", full_name: null, role: "admin" }, { user_id: "u3", email: "col@example.com", full_name: "Коллега", role: "member" }];
  const base = (role: "admin" | "member" | "viewer" = "admin", extra = {}) => ({ "GET /api/v1/auth/me": me(role), [`GET ${S}`]: { tax_regime: "usn_income", usn_rate: "6", profit_tax_rate: "20", vat_sales_rate: "22", vat_services_rate: "22" }, [`GET ${M}`]: members, ...extra });

  it("владелец организации видит участников; member и viewer раздел не видят", async () => {
    mockFetch(base("admin"));
    const a = renderApp("/settings");
    expect(await screen.findByText("Участники личного кабинета")).toBeInTheDocument();
    expect(await screen.findByText("col@example.com")).toBeInTheDocument();
    a.unmount();
    for (const role of ["member", "viewer"] as const) {
      mockFetch(base(role));
      const r = renderApp("/settings");
      await screen.findByText("Учётная политика");
      expect(screen.queryByText("Участники личного кабинета")).toBeNull();
      r.unmount();
    }
  });

  it("добавление коллеги: логин, пароль и права (расходы или просмотр); администратора выбрать нельзя", async () => {
    const { calls } = mockFetch(base("admin", { [`POST ${M}`]: { user_id: "u9", email: "new@example.com", full_name: null, role: "viewer" } }));
    renderApp("/settings");
    const form = await screen.findByRole("form", { name: "Новый участник" });
    expect(within(within(form).getByLabelText(/^Права/)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Только просмотр", "Участник"]);
    await userEvent.type(within(form).getByLabelText("Логин (email)"), "new@example.com");
    await userEvent.type(within(form).getByLabelText(/Пароль/), "long-enough-password");
    await userEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    await screen.findByText(/Коллега добавлен/);
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toMatchObject({ email: "new@example.com", password: "long-enough-password", role: "viewer" });
  });

  it("смена прав и удаление коллеги; у администратора организации (в том числе у себя) кнопок нет; ошибка сервера показана", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { calls } = mockFetch(base("admin", { [`PATCH ${M}/u3`]: { user_id: "u3", email: "col@example.com", full_name: null, role: "viewer" }, [`DELETE ${M}/u3`]: undefined }));
    renderApp("/settings");
    await screen.findByText("col@example.com");
    expect(screen.queryByLabelText("Права owner@example.com")).toBeNull();
    expect(screen.queryByRole("button", { name: "Удалить owner@example.com" })).toBeNull();
    expect(screen.getByText("это вы")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Права col@example.com"), "viewer");
    await waitFor(() => expect(JSON.parse(String(calls.find((c) => c.method === "PATCH")!.init?.body))).toEqual({ role: "viewer" }));
    await userEvent.click(screen.getByRole("button", { name: "Удалить col@example.com" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });
});

describe("логи", () => {
  const U = (over: Partial<LogUser>): LogUser => ({ id: "x", email: "a@b.co", full_name: null, is_active: true, is_platform_admin: false, memberships: [], status: "today", last_login_at: "2026-11-29T09:00:00Z", last_seen_at: "2026-11-29T10:00:00Z", active_sessions: 1, failed_logins_24h: 0, created_at: "x", ...over });
  const job = (i: number, st = "succeeded") => ({ id: `j${i}`, organization_id: ORG, organization_name: "ООО Ромашка", account_id: "a1", account_name: "WB основной", marketplace: "wildberries", kind: "initial", status: st, mode: null, period_from: "2026-08-01", period_to: "2026-11-27", pages_fetched: 1, records_fetched: 10, records_saved: 10, attempts: 0, error_code: null, error_message: st === "failed" ? "Ключ отклонён" : null, created_at: "2026-11-28T10:00:00Z", started_at: null, finished_at: null });

  it("загрузки: сводка по статусам, фильтры, постраничный вывод, понятные статусы", async () => {
    const calls: URL[] = [];
    mockFetch(adm({ "GET /api/v1/admin/logs/uploads": (u: URL) => { calls.push(u); return { total: 45, summary: { succeeded: 40, failed: 3, queued: 2 }, items: [job(1, "failed"), job(2)] }; } }));
    renderApp("/logs");
    const table = await screen.findByRole("table", { name: "Загрузки данных" });
    expect(within(table).getByText("Ошибка")).toBeInTheDocument();
    expect(within(table).getByText("Ключ отклонён")).toBeInTheDocument();
    expect(within(table).getAllByText("ООО Ромашка").length).toBe(2);
    expect(screen.getByRole("button", { name: /3 Ошибка/ })).toBeInTheDocument();                       // сводка
    await userEvent.click(screen.getByRole("button", { name: /3 Ошибка/ }));
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("status")).toBe("failed"));
    expect(calls.at(-1)!.searchParams.get("offset")).toBe("0");
    await userEvent.click(screen.getByRole("button", { name: "Вперёд" }));
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("offset")).toBe("20"));
    await userEvent.selectOptions(screen.getByLabelText("Организация"), ORG);
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("organization_id")).toBe(ORG));
    expect(calls.at(-1)!.searchParams.get("offset")).toBe("0");                                          // смена фильтра возвращает на первую страницу
  });

  it("активность пользователей: статусы, права в организациях, последний вход, неудачные входы", async () => {
    mockFetch(adm({ "GET /api/v1/admin/logs/users": [
      U({ id: "1", email: "online@b.co", status: "online", memberships: [{ organization_name: "ООО Ромашка", role: "admin" }] }),
      U({ id: "2", email: "never@b.co", status: "never", last_login_at: null, last_seen_at: null, active_sessions: 0 }),
      U({ id: "3", email: "off@b.co", status: "disabled", is_active: false, failed_logins_24h: 4 }),
      U({ id: "4", email: "root@b.co", status: "today", is_platform_admin: false }),
    ] }));
    renderApp("/logs");
    await userEvent.click(await screen.findByRole("tab", { name: "Активность пользователей" }));
    const t = await screen.findByRole("table", { name: "Активность пользователей" });
    const row = (e: string) => within(t).getByText(e).closest("tr")!;
    expect(within(row("online@b.co")).getByText("В сети")).toBeInTheDocument();
    expect(within(row("online@b.co")).getByText("ООО Ромашка · Администратор личного кабинета")).toBeInTheDocument();
    expect(within(row("never@b.co")).getByText("Не входил")).toBeInTheDocument();
    expect(within(row("off@b.co")).getByText("Отключён")).toBeInTheDocument();
    expect(within(row("off@b.co")).getByText("4")).toHaveClass("warn-text");
    expect(within(row("root@b.co")).queryByText("админ платформы")).toBeNull();
  });

  it("журнал действий: русские названия, кто и где, подробности без идентификаторов, фильтр по типу", async () => {
    const calls: URL[] = [];
    mockFetch(adm({ "GET /api/v1/admin/logs/events": (u: URL) => { calls.push(u); return { total: 2, items: [
      { id: "e1", created_at: "2026-11-29T10:00:00Z", action: "auth.login_failed", actor_email: "a@b.co", organization_name: null, ip: "10.0.0.1", details: {} },
      { id: "e2", created_at: "2026-11-29T09:00:00Z", action: "membership.added", actor_email: "owner@b.co", organization_name: "ООО Ромашка", ip: "10.0.0.2", details: { user_id: "secret-id", role: "viewer", by_owner: true } },
    ] }; } }));
    renderApp("/logs");
    await userEvent.click(await screen.findByRole("tab", { name: "Журнал действий" }));
    const t = await screen.findByRole("table", { name: "Журнал действий" });
    expect(within(t).getByText("Неудачный вход")).toBeInTheDocument();
    expect(within(t).getByText("Добавлен в организацию")).toBeInTheDocument();
    expect(within(t).getByText("role: viewer · by_owner: true")).toBeInTheDocument();                  // технические id скрыты
    expect(t.textContent).not.toContain("secret-id");
    await userEvent.selectOptions(screen.getByLabelText("Тип действия"), "membership");
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("action")).toBe("membership"));
  });
});
