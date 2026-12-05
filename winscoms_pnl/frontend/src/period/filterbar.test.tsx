import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { calcValues, dashboard, me, mockFetch, ORG, row } from "../test/fixtures";
import { renderApp } from "../test/render";

const B = `/api/v1/orgs/${ORG}`;
const acc = (id: string, name: string, mp: string) => ({ id, marketplace: mp, name, token_hint: "1", status: "active", last_validated_at: null, last_sync_at: "x", created_at: "x" });
const FILTERS = [
  { id: "f-wb", report: "wildberries", report_title: "Wildberries", name: "Категория", field: "subjectName", position: 10 },
  { id: "f-oz", report: "ozon", report_title: "Ozon", name: "Артикул", field: "item.offer_id", position: 10 },
];
const routes = (extra: Record<string, unknown> = {}) => ({
  "GET /api/v1/auth/me": me(),
  [`GET ${B}/seller-accounts`]: [acc("s1", "WB основной", "wildberries"), acc("s2", "Ozon магазин", "ozon")],
  [`GET ${B}/report-filters`]: FILTERS,
  [`GET ${B}/report-filters/f-wb/values`]: ["Обувь", "Одежда"],
  [`GET ${B}/report-filters/f-oz/values`]: ["A-1", "A-2"],
  [`GET ${B}/reports/dashboard`]: dashboard(),
  [`GET ${B}/reports/calculations`]: calcValues(["2026-07"], [row("s", "Продажи", { "2026-07": "1", total: "1" })]),
  ...extra,
});

beforeEach(() => localStorage.clear());

describe("текстовый фильтр (поле ввода)", () => {
  it("вводимый текст уходит в запросы как значение фильтра после паузы; значения списка не запрашиваются", async () => {
    const filters = [{ id: "f-txt", report: "wildberries", report_title: "Wildberries", name: "Поиск", field: "subjectName", kind: "text", position: 10 }];
    const { calls } = mockFetch(routes({ [`GET ${B}/report-filters`]: filters }));
    renderApp("/");
    const input = await screen.findByLabelText("Поиск (Wildberries)");
    expect(input.tagName).toBe("INPUT");
    await userEvent.type(input, "обув");
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith("/reports/dashboard") && (c.url.searchParams.get("filters") ?? "").includes("обув"))).toBe(true), { timeout: 3000 });
    expect(JSON.parse(calls.filter((c) => c.url.pathname.endsWith("/reports/dashboard")).at(-1)!.url.searchParams.get("filters")!)).toEqual([{ id: "f-txt", value: "обув" }]);
    expect(calls.some((c) => c.url.pathname.includes("/report-filters/f-txt/values"))).toBe(false);
  });
});

describe("единая панель фильтров", () => {
  it("порядок: календарь, период, детализация, магазин, затем фильтры администратора; все в одной панели над линией", async () => {
    mockFetch(routes());
    renderApp("/");
    const bar = await screen.findByRole("group", { name: "Фильтры отчётов" });
    await within(bar).findByLabelText("Категория (Wildberries)");
    const order = Array.from(bar.children).map((e) => e.getAttribute("aria-label") ?? e.querySelector("[aria-label]")?.getAttribute("aria-label") ?? e.textContent);
    expect(order.map((o) => (o ?? "").replace(/^Период: .*/, "Календарь"))).toEqual(["Календарь", "Детализация", "Маркетплейс", "Магазин", "Категория (Wildberries)", "Артикул (Ozon)"]);
    expect(bar.nextElementSibling?.className ?? "").not.toContain("period-bar");                 // фильтров вне панели нет
  });

  it("фильтр Wildberries — фиолетовый, Ozon — синий (по классам); значения подгружаются из данных организации", async () => {
    mockFetch(routes());
    renderApp("/");
    const wb = await screen.findByLabelText("Категория (Wildberries)");
    const oz = await screen.findByLabelText("Артикул (Ozon)");
    expect(wb).toHaveClass("flt-wildberries");
    expect(oz).toHaveClass("flt-ozon");
    await waitFor(() => expect(within(wb).getAllByRole("option").map((o) => o.textContent)).toEqual(["Категория: все", "Категория: Обувь", "Категория: Одежда"]));
    expect((wb as HTMLSelectElement).value).toBe("");                                            // по умолчанию — все
  });

  it("выбранные значения уходят на сервер и в дашборд, и в P&L; сброс — «все»", async () => {
    const dash: URL[] = [];
    const { calls } = mockFetch(routes({ [`GET ${B}/reports/dashboard`]: (u: URL) => { dash.push(u); return dashboard(); } }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    expect(dash[0].searchParams.get("filters")).toBeNull();
    await userEvent.selectOptions(await screen.findByLabelText("Категория (Wildberries)"), "Обувь");
    await waitFor(() => expect(JSON.parse(dash.at(-1)!.searchParams.get("filters")!)).toEqual([{ id: "f-wb", value: "Обувь" }]));
    await userEvent.selectOptions(screen.getByLabelText("Артикул (Ozon)"), "A-2");
    await waitFor(() => expect(JSON.parse(dash.at(-1)!.searchParams.get("filters")!)).toEqual([{ id: "f-wb", value: "Обувь" }, { id: "f-oz", value: "A-2" }]));
    await userEvent.selectOptions(screen.getByLabelText("Категория (Wildberries)"), "");
    await waitFor(() => expect(JSON.parse(dash.at(-1)!.searchParams.get("filters")!)).toEqual([{ id: "f-oz", value: "A-2" }]));
    // тот же выбор действует на P&L
    await userEvent.click(screen.getByRole("link", { name: "P&L отчёт" }));
    await screen.findByRole("tablist", { name: "Маркетплейс" });
    await waitFor(() => expect(calls.filter((c) => c.url.pathname.endsWith("/reports/calculations")).length).toBeGreaterThan(0));
    expect(JSON.parse(calls.filter((c) => c.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams.get("filters")!)).toEqual([{ id: "f-oz", value: "A-2" }]);
  });

  it("на P&L показываются фильтры только выбранного маркетплейса; при переключении вкладки — фильтры другого", async () => {
    mockFetch(routes());
    renderApp("/pnl");
    await screen.findByRole("tab", { name: /Все/ });
    expect(screen.queryByLabelText("Категория (Wildberries)")).toBeNull();                       // «Все» — сводка общих полей: фильтров маркетплейсов нет
    await userEvent.click(screen.getByRole("tab", { name: /Wildberries/ }));
    await screen.findByLabelText("Категория (Wildberries)");
    expect(screen.queryByLabelText("Артикул (Ozon)")).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: /Ozon/ }));
    expect(await screen.findByLabelText("Артикул (Ozon)")).toHaveClass("flt-ozon");
    expect(screen.queryByLabelText("Категория (Wildberries)")).toBeNull();
  });

  it("детализация предлагает только то, что есть в данных: Ozon с месячными отчётами — месяцы и итог; текущая детализация подстраивается", async () => {
    localStorage.setItem("winscoms.period", JSON.stringify({ from: "2026-07-01", to: "2026-07-31", gran: "day", preset: "custom" }));
    mockFetch(routes({ [`GET ${B}/reports/granularities`]: { granularities: ["month", "total"], default: "month" } }));
    renderApp("/");
    const bar = await screen.findByRole("group", { name: "Фильтры отчётов" });
    const sel = within(bar).getByLabelText("Детализация") as HTMLSelectElement;
    await waitFor(() => expect(sel.value).toBe("month"));                                             // «По дням» недоступно — переключились на месяцы
    expect(Array.from(sel.options).map((o) => o.value)).toEqual(["month", "total"]);
  });

  it("если фильтров нет — панель содержит только календарь, детализацию, маркетплейс и магазин", async () => {
    mockFetch(routes({ [`GET ${B}/report-filters`]: [] }));
    renderApp("/");
    const bar = await screen.findByRole("group", { name: "Фильтры отчётов" });
    await screen.findByTestId("kpi-revenue");
    expect(bar.querySelectorAll("select")).toHaveLength(2);          // детализация и маркетплейс; магазин — список с галочками
  });
});
