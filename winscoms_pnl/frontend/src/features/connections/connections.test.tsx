import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { SellerAccount, SyncJob } from "../../api/types";
import { jsonError, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const B = `/api/v1/orgs/${ORG}/seller-accounts`;
const acc = (over: Partial<SellerAccount> = {}): SellerAccount => ({ id: "a1", marketplace: "wildberries", name: "Магазин 1", client_id: null, token_hint: "ab12", status: "active", last_validated_at: null, last_sync_at: "2026-07-11T10:00:00Z", created_at: "2026-07-01T00:00:00Z", ...over });
const job = (over: Partial<SyncJob> = {}): SyncJob => ({ id: "j1", seller_account_id: "a1", kind: "initial", period_from: "2026-07-01", period_to: "2026-07-31", status: "succeeded", pages_fetched: 2, records_fetched: 592, records_saved: 592, attempts: 0, error_code: null, error_message: null, scheduled_at: "2026-07-01T00:00:00Z", started_at: null, finished_at: null, created_at: "2026-07-01T10:00:00Z", ...over });
const summary = { raw_records: 592, normalized: 592, by_status: { ok: 590, review: 2 }, by_category: {}, needs_attention: 2 };

const routes = (role: "admin" | "viewer" = "admin", list: SellerAccount[] = [acc()], jobs: SyncJob[] = [job()]) => ({
  "GET /api/v1/auth/me": me(role),
  [`GET ${B}`]: list,
  [`GET ${B}/a1/sync-jobs`]: jobs,
  [`GET ${B}/a1/normalization`]: summary,
});

describe("подключения", () => {
  it("показывает аккаунт, статус, последнюю загрузку и маскированный токен", async () => {
    mockFetch(routes());
    renderApp("/connections");
    expect(await screen.findByText("Магазин 1")).toBeInTheDocument();
    expect(screen.getByText("Подключён")).toBeInTheDocument();
    expect(screen.getByText("•••• ab12")).toBeInTheDocument();
    expect(await screen.findByText("Готово")).toBeInTheDocument();
    expect(screen.getByText(/2 строки требуют внимания/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/eyJ|SECRET/);
  });

  it("добавление аккаунта отправляет токен один раз и очищает поле", async () => {
    let list: SellerAccount[] = [];
    const { calls } = mockFetch({ ...routes(), [`GET ${B}`]: () => list, [`POST ${B}`]: () => { list = [acc()]; return acc(); } });
    renderApp("/connections");
    expect(await screen.findByText("Подключите магазин")).toBeInTheDocument();      // пустое состояние сразу ведёт к подключению
    expect(screen.getByText("Где взять ключи (Wildberries)")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Название магазина/), "Магазин 1");
    const tokenInput = screen.getByLabelText(/API-токен Wildberries/);
    expect(tokenInput).toHaveAttribute("type", "password");
    await userEvent.type(tokenInput, "my-secret-token-0123456789");
    await userEvent.click(screen.getByRole("button", { name: "Подключить магазин" }));
    expect(await screen.findByText("Магазин 1", { selector: "h2" })).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST")!;
    expect(JSON.parse(String(post.init?.body))).toMatchObject({ name: "Магазин 1", token: "my-secret-token-0123456789", marketplace: "wildberries" });
    expect(document.body.textContent).not.toContain("my-secret-token");
  });

  it("проверка подключения: успех и ошибка токена", async () => {
    let valid = true;
    mockFetch({ ...routes(), [`POST ${B}/a1/validate`]: () => (valid ? { valid: true, message: "Подключение работает" } : { valid: false, message: "Токен недействителен или просрочен (401)." }) });
    renderApp("/connections");
    await userEvent.click(await screen.findByRole("button", { name: "Проверить подключение" }));
    expect(await screen.findByText("Подключение работает")).toBeInTheDocument();
    valid = false;
    await userEvent.click(screen.getByRole("button", { name: "Проверить подключение" }));
    expect(await screen.findByText(/Токен недействителен/)).toBeInTheDocument();
  });

  it("лимит запросов WB при проверке показывается как понятное сообщение", async () => {
    mockFetch({ ...routes(), [`POST ${B}/a1/validate`]: () => jsonError(429, "Лимит запросов WB: повторите через 60 с") });
    renderApp("/connections");
    await userEvent.click(await screen.findByRole("button", { name: "Проверить подключение" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Лимит запросов WB");
  });

  it("запуск загрузки и повтор неудавшейся", async () => {
    const { calls } = mockFetch({
      ...routes("admin", [acc()], [job({ status: "failed", error_message: "Токен недействителен", records_saved: 0, records_fetched: 0 })]),
      [`POST ${B}/a1/sync`]: job({ id: "j2", status: "queued" }),
      [`POST ${B}/a1/sync-jobs/j1/retry`]: job({ status: "queued" }),
    });
    renderApp("/connections");
    expect(await screen.findByText("Токен недействителен")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith("/sync-jobs/j1/retry"))).toBe(true));
    await userEvent.click(screen.getByRole("button", { name: "Загрузить за 3 месяца" }));
    expect(await screen.findByText(/Загрузка запущена/)).toBeInTheDocument();
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith("/a1/sync"))!.init?.body))).toEqual({ months: 3 });
  });

  it("отключение требует подтверждения", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const { calls } = mockFetch({ ...routes(), [`DELETE ${B}/a1`]: undefined });
    renderApp("/connections");
    const btn = await screen.findByRole("button", { name: "Отключить" });
    await userEvent.click(btn);
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(btn);
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it("аккаунт с недействительным токеном предлагает заменить его", async () => {
    mockFetch(routes("admin", [acc({ status: "auth_error" })]));
    renderApp("/connections");
    expect(await screen.findByText("Нужен новый токен")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Загрузить за 3 месяца" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Заменить ключ" })).toBeEnabled();
  });

  it("когда аккаунты есть, добавление ещё одного — по кнопке в шапке (в окне)", async () => {
    mockFetch(routes());
    renderApp("/connections");
    await userEvent.click(await screen.findByRole("button", { name: "+ Добавить магазин" }));
    expect(within(await screen.findByRole("dialog")).getByLabelText(/API-токен/)).toHaveAttribute("type", "password");
  });

  it("Ozon: форма просит Client-Id и Api-Key, отправляет их и не показывает ключ", async () => {
    let list: SellerAccount[] = [];
    const { calls } = mockFetch({ ...routes(), [`GET ${B}`]: () => list, [`POST ${B}`]: () => { list = [acc({ marketplace: "ozon", name: "Ozon магазин", client_id: "98765", token_hint: "6789" })]; return list[0]; } });
    renderApp("/connections");
    await userEvent.click(await screen.findByRole("radio", { name: "Ozon" }));
    expect(screen.getByLabelText(/Client-Id Ozon/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Api-Key Ozon/)).toHaveAttribute("type", "password");
    expect(screen.getByText(/Premium Plus или Premium Pro/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Название магазина/), "Ozon магазин");
    await userEvent.type(screen.getByLabelText(/Client-Id Ozon/), "98765");
    await userEvent.type(screen.getByLabelText(/Api-Key Ozon/), "ozon-secret-key-0123456789");
    await userEvent.click(screen.getByRole("button", { name: "Подключить магазин" }));
    expect(await screen.findByText("Ozon магазин", { selector: "h2" })).toBeInTheDocument();
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toEqual({ marketplace: "ozon", name: "Ozon магазин", client_id: "98765", token: "ozon-secret-key-0123456789" });
    expect(document.body.textContent).not.toContain("ozon-secret-key");
  });

  it("карточка Ozon: Client-Id, подпись Api-Key, загрузка за 3 месяца без параметра months, режим загрузки", async () => {
    const oz = acc({ marketplace: "ozon", name: "Ozon магазин", client_id: "98765", ozon_mode: "base" });
    const { calls } = mockFetch({ ...routes("admin", [oz]), [`POST ${B}/a1/sync`]: job({ status: "queued" }) });
    renderApp("/connections");
    expect(await screen.findByText("Client-Id")).toBeInTheDocument();
    expect(screen.getByText("98765")).toBeInTheDocument();
    expect(screen.getByText("Api-Key")).toBeInTheDocument();
    expect(screen.getByTestId("ozon-mode")).toHaveTextContent(/Базовый/);                // режим загрузки виден пользователю
    await userEvent.click(screen.getByRole("button", { name: "Загрузить за 3 месяца" }));
    expect(await screen.findByText(/последние 3 полных месяца/)).toBeInTheDocument();
    expect(JSON.parse(String(calls.find((c) => c.url.pathname.endsWith("/a1/sync"))!.init?.body))).toEqual({});
  });

  it("несколько магазинов разных маркетплейсов показываются списком", async () => {
    mockFetch({ ...routes("admin", [acc(), acc({ id: "a2", marketplace: "ozon", name: "Ozon магазин", client_id: "1" })]), [`GET ${B}/a2/sync-jobs`]: [], [`GET ${B}/a2/normalization`]: summary });
    renderApp("/connections");
    expect(await screen.findByText("Магазин 1", { selector: "h2" })).toBeInTheDocument();
    expect(await screen.findByText("Ozon магазин", { selector: "h2" })).toBeInTheDocument();
  });

  it("читателю недоступны добавление и управление", async () => {
    mockFetch(routes("viewer"));
    renderApp("/connections");
    expect(await screen.findByText("Магазин 1")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Добавить аккаунт Wildberries" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Проверить подключение" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Отключить" })).toBeNull();
  });

  it("ошибка загрузки списка", async () => {
    mockFetch({ "GET /api/v1/auth/me": me(), [`GET ${B}`]: () => jsonError(500, "x") });
    renderApp("/connections");
    expect(await screen.findByRole("alert")).toHaveTextContent("Ошибка сервера");
  });

  it("Premium-режим Ozon отображается; ошибка последней загрузки показана понятным текстом", async () => {
    const oz = acc({ marketplace: "ozon", name: "Ozon магазин", client_id: "98765", ozon_mode: "premium" });
    mockFetch(routes("admin", [oz], [job({ status: "failed", error_message: "Ozon не принял Client-Id или Api-Key (401)." })]));
    renderApp("/connections");
    expect(await screen.findByTestId("ozon-mode")).toHaveTextContent(/Premium/);
    expect(await screen.findByText(/Последняя загрузка: Ozon не принял Client-Id/)).toBeInTheDocument();
  });

  it("неверный ключ при добавлении не сохраняется: показано сообщение сервера", async () => {
    mockFetch({ ...routes(), [`GET ${B}`]: [], [`POST ${B}`]: () => jsonError(422, "Ozon не принял Client-Id или Api-Key (401)") });
    renderApp("/connections");
    await userEvent.type(await screen.findByLabelText(/Название магазина/), "М");
    await userEvent.type(screen.getByLabelText(/API-токен Wildberries/), "my-secret-token-0123456789");
    await userEvent.click(screen.getByRole("button", { name: "Подключить магазин" }));
    expect(await screen.findByText(/Ozon не принял Client-Id/)).toBeInTheDocument();
    expect(screen.queryByText("Магазин 1", { selector: "h2" })).toBeNull();
  });

  it("инструкция по токену Wildberries и пояснение про автоимпорт при первом подключении", async () => {
    mockFetch({ ...routes(), [`GET ${B}`]: [] });
    renderApp("/connections");
    expect(await screen.findByText("Как создать токен в Wildberries")).toBeInTheDocument();
    const help = screen.getByText("Как создать токен в Wildberries").closest("div")!;
    expect(help).toHaveTextContent("Настройки → Доступ к API (API-интеграции) → Создать токен");
    expect(help).toHaveTextContent("«Для ручной интеграции»");
    expect(help).toHaveTextContent("«Персональный токен»");
    expect(help).toHaveTextContent("Статистика, Финансы, Аналитика, Цены и скидки, Поставки, Контент");
    expect(help).toHaveTextContent("«Только чтение»");
    expect(help).toHaveTextContent("без риска случайных изменений");
    expect(screen.getByText("Дополнительно: отзывы и реклама")).toBeInTheDocument();
    expect(screen.getByText(/данные за последние 3 месяца загрузятся автоматически, дальше обновление идёт каждый день/)).toBeInTheDocument();
  });

  it("уведомление о строках, требующих внимания: правильное склонение и честная формулировка", async () => {
    for (const [n, text] of [[1, "1 строка требует внимания"], [3, "3 строки требуют внимания"], [5, "5 строк требуют внимания"], [11, "11 строк требуют внимания"], [21, "21 строка требует внимания"]] as const) {
      mockFetch({ ...routes(), [`GET ${B}/a1/normalization`]: { ...summary, needs_attention: n } });
      const r = renderApp("/connections");
      const note = await screen.findByRole("status", {}, { timeout: 2000 }).catch(() => null);
      expect(await screen.findByText(new RegExp(text))).toBeInTheDocument();
      expect(document.body.textContent).toContain("Формулы учитывают такие строки как есть");
      expect(document.body.textContent).not.toContain("не входят в P&L");
      void note;
      r.unmount();
    }
  });
});
