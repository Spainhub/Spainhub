import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { calcValues, me, mockFetch, ORG, row } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const CALC = `GET /api/v1/orgs/${ORG}/reports/calculations`;
const accounts = [
  { id: "a1", marketplace: "wildberries", name: "WB магазин", token_hint: "abcd", status: "active", last_validated_at: null, last_sync_at: null, created_at: "2026-07-01T00:00:00Z" },
  { id: "a2", marketplace: "ozon", name: "Ozon магазин", client_id: "1", token_hint: "wxyz", status: "active", last_validated_at: null, last_sync_at: null, created_at: "2026-07-01T00:00:00Z" },
];
const base = (extra: Record<string, unknown> = {}, accs = accounts) => ({ "GET /api/v1/auth/me": me(), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: accs, ...extra });
const DATA = calcValues(["2026-06", "2026-07"], [
  row("sec", "Выручка", {}, { row_style: "header" }),
  row("sales", "Продажи по цене продажи", { "2026-06": "1000.00", "2026-07": "2500.50", total: "3500.50" }, { output_type: "currency", level: 1, description: "Сумма продаж" }),
  row("costs", "Расходы", { "2026-06": "-300.00", "2026-07": "-100.5", total: "-400.50" }, { output_type: "currency", negative_style: "parens", row_style: "subtotal" }),
  row("qty", "Продано", { "2026-06": "10", "2026-07": null, total: "10" }, { output_type: "integer", unit: "шт.", show_total: false }),
  row("bad", "Сломано", {}, { error: "Поля «ghost» нет в данных этого отчёта." }),
]);

beforeEach(() => localStorage.clear());

describe("P&L: таблица только из формул", () => {
  it("период в шапке колонками, показатели строками; формат, стили и подсказки заданы настройками поля", async () => {
    mockFetch(base({ [CALC]: DATA }));
    renderApp("/pnl");
    const region = await screen.findByRole("region", { name: "Отчёт Wildberries" });
    const heads = within(region).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads).toEqual(["Показатель", "июн 2026", "июл 2026", "Итого"]);                      // период сверху, строки — показатели
    const r = (code: string) => region.querySelector(`tr[data-line="${code}"]`) as HTMLElement;
    expect(r("sec")).toHaveClass("rep-header");
    expect(r("sec").querySelectorAll("td")).toHaveLength(1);                                    // у заголовка раздела значений нет
    expect(within(r("sales")).getByText("1 000,00 ₽")).toBeInTheDocument();
    expect(within(r("sales")).getByText("3 500,50 ₽")).toBeInTheDocument();
    expect(r("sales").querySelector("th")).toHaveAttribute("title", "Сумма продаж");            // подсказка из настроек
    expect(r("sales").querySelector("th")).toHaveStyle("--lvl: 1");
    expect(within(r("costs")).getByText("(300,00 ₽)")).toBeInTheDocument();                     // скобки вместо минуса
    expect(r("costs")).toHaveClass("rep-subtotal");
    expect(within(r("qty")).getByText("10 шт.")).toBeInTheDocument();                           // целое + своя единица
    expect(within(r("qty")).getAllByText("—")).toHaveLength(2);                                 // нет данных за период и «Итого» выключено — прочерк, не 0 и не «н/д»
    expect(region.textContent).not.toMatch(/н\/д|N\/A|нет данных/i);
    expect(within(r("bad")).getByText(/Формула не вычислена/)).toBeInTheDocument();
    // первый столбец закреплён, шапка — тоже
    expect(region.querySelector("thead th.sticky-col")).not.toBeNull();
    expect(region.querySelectorAll("tbody th.sticky-col").length).toBe(5);
  });

  it("встроенных расчётов и пояснительных текстов нет; данные берутся только из расчётов", async () => {
    const { calls } = mockFetch(base({ [CALC]: DATA }));
    renderApp("/pnl");
    await screen.findByRole("region", { name: "Отчёт Wildberries" });
    expect(screen.queryByText(/Отчёт о прибылях и убытках/)).toBeNull();
    expect(screen.queryByText(/Нажмите на название строки/)).toBeNull();
    expect(screen.queryByRole("heading", { name: /P&L/ })).toBeNull();
    expect(document.body.textContent).not.toMatch(/Налоговый режим|Качество данных|Эквайринг|неполно/);
    const paths = calls.map((c) => c.url.pathname);
    expect(paths.some((p) => p.endsWith("/reports/pnl") || p.includes("/drilldown"))).toBe(false);
    expect(paths.some((p) => p.endsWith("/reports/calculations"))).toBe(true);
  });

  it("переключатель маркетплейсов запрашивает свои формулы; период и детализация — из общего фильтра", async () => {
    const { calls } = mockFetch(base({ [CALC]: (u: URL) => (u.searchParams.get("marketplace") === "ozon" ? calcValues(["2026-07"], [row("net", "Нетто-продажи Ozon", { "2026-07": "900.00", total: "900.00" })]) : DATA) }));
    renderApp("/pnl");
    await screen.findByText("Продажи по цене продажи");
    await userEvent.click(screen.getByRole("tab", { name: /Ozon/ }));
    expect(await screen.findByText("Нетто-продажи Ozon")).toBeInTheDocument();
    expect(screen.queryByText("Продажи по цене продажи")).toBeNull();
    const last = calls.filter((c) => c.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams;
    expect(last.get("marketplace")).toBe("ozon");
    await userEvent.selectOptions(screen.getByLabelText("Детализация"), "day");
    await waitFor(() => expect(calls.filter((c) => c.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams.get("granularity")).toBe("day"));
    await userEvent.selectOptions(screen.getByLabelText("Период"), "last");
    await waitFor(() => {
      const s = calls.filter((c) => c.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams;
      expect(s.get("date_from")!.endsWith("-01")).toBe(true);
    });
  });

  it("магазин выбирается в общей панели фильтров над линией; магазин другого маркетплейса переключает вкладку", async () => {
    const two = [...accounts, { ...accounts[0], id: "a3", name: "WB второй" }];
    const { calls } = mockFetch(base({ [CALC]: DATA }, two));
    renderApp("/pnl");
    const bar = await screen.findByRole("group", { name: "Фильтры отчётов" });
    expect(within(bar).getByLabelText("Магазин")).toBeInTheDocument();                           // в панели, а не внутри страницы
    expect(screen.getByRole("tablist", { name: "Маркетплейс" }).parentElement!.querySelector("select")).toBeNull();
    await userEvent.selectOptions(within(bar).getByLabelText("Магазин"), "a3");
    await waitFor(() => expect(calls.filter((c) => c.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams.get("account_id")).toBe("a3"));
    await userEvent.selectOptions(within(bar).getByLabelText("Магазин"), "a2");                  // Ozon-магазин
    await waitFor(() => expect(screen.getByRole("tab", { name: /Ozon/ })).toHaveAttribute("aria-selected", "true"));
    await userEvent.click(screen.getByRole("tab", { name: /Wildberries/ }));                    // вернулись на WB — выбор магазина Ozon сбрасывается
    await waitFor(() => expect((within(bar).getByLabelText("Магазин") as HTMLSelectElement).value).toBe(""));
  });

  it("состояния: нет магазинов маркетплейса, нет расчётов (админу — ссылка), ошибка API", async () => {
    mockFetch(base({ [CALC]: DATA }, [accounts[0]]));
    const { unmount } = renderApp("/pnl");
    await screen.findByRole("region", { name: "Отчёт Wildberries" });
    await userEvent.click(screen.getByRole("tab", { name: /Ozon/ }));
    expect(await screen.findByText(/Магазины Ozon не подключены/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "+ Добавить магазин" })).toBeInTheDocument();
    unmount();

    mockFetch(base({ "GET /api/v1/auth/me": me("admin", true), [CALC]: calcValues([], []) }, [accounts[0]]));
    const r2 = renderApp("/pnl");
    expect(await screen.findByText("Для этого отчёта не заданы расчёты")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Настроить расчёты" })).toBeInTheDocument();
    r2.unmount();

    mockFetch(base({ [CALC]: () => new Response(JSON.stringify({ detail: "Сбой расчёта" }), { status: 422, headers: { "content-type": "application/json" } }) }, [accounts[0]]));
    renderApp("/pnl");
    expect(await screen.findByRole("alert")).toHaveTextContent("Сбой расчёта");
  });
});

describe("P&L: сворачивание групп и экспорт", () => {
  it("группа сворачивается и разворачивается; «Свернуть все группы» / «Развернуть все»", async () => {
    mockFetch(base({ [CALC]: DATA }));
    renderApp("/pnl");
    const region = await screen.findByRole("region", { name: "Отчёт Wildberries" });
    const line = (code: string) => region.querySelector(`tr[data-line="${code}"]`);
    expect(line("sales")).not.toBeNull();
    expect(line("qty")?.querySelector("button.fold")).toBeNull();                              // у строки без вложенных переключателя нет
    await userEvent.click(screen.getByRole("button", { name: "Свернуть: Выручка" }));          // заголовок раздела прячет вложенную строку
    expect(line("sales")).toBeNull();
    expect(line("costs")).not.toBeNull();                                                      // строка того же уровня остаётся
    await userEvent.click(screen.getByRole("button", { name: "Развернуть: Выручка" }));
    expect(line("sales")).not.toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Свернуть все группы" }));
    expect(line("sales")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Развернуть все" }));
    expect(line("sales")).not.toBeNull();
  });

  it("вложенные уровни: сворачивание родителя скрывает всех потомков, дочерняя группа сворачивается отдельно", async () => {
    const nested = calcValues(["2026-07"], [
      row("a", "Группа", { total: "10" }, { level: 0 }), row("b", "Подгруппа", { total: "6" }, { level: 1 }),
      row("c", "Деталь", { total: "6" }, { level: 2 }), row("d", "Вторая подгруппа", { total: "4" }, { level: 1 }),
    ]);
    mockFetch(base({ [CALC]: nested }));
    renderApp("/pnl");
    const region = await screen.findByRole("region", { name: "Отчёт Wildberries" });
    const lines = () => Array.from(region.querySelectorAll("tbody tr")).map((r) => r.getAttribute("data-line"));
    await userEvent.click(screen.getByRole("button", { name: "Свернуть: Подгруппа" }));
    expect(lines()).toEqual(["a", "b", "d"]);
    await userEvent.click(screen.getByRole("button", { name: "Свернуть: Группа" }));
    expect(lines()).toEqual(["a"]);
    await userEvent.click(screen.getByRole("button", { name: "Развернуть: Группа" }));
    expect(lines()).toEqual(["a", "b", "d"]);                                                  // подгруппа осталась свёрнутой
  });

  it("«Экспорт в Excel» скачивает файл с текущими период, магазином и фильтрами", async () => {
    const { calls } = mockFetch(base({ [CALC]: DATA, [`${CALC}/export`]: new Response("xlsx", { status: 200, headers: { "content-type": "application/octet-stream" } }) }));
    URL.createObjectURL = () => "blob:x"; URL.revokeObjectURL = () => undefined;
    renderApp("/pnl");
    await screen.findByRole("region", { name: "Отчёт Wildberries" });
    await userEvent.click(screen.getByRole("button", { name: "Экспорт в Excel" }));
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith("/reports/calculations/export"))).toBe(true));
    const u = calls.find((c) => c.url.pathname.endsWith("/export"))!.url.searchParams;
    expect(u.get("marketplace")).toBe("wildberries");
    expect(u.get("date_from")).not.toBeNull();
    expect(u.get("granularity")).not.toBeNull();
  });
});
