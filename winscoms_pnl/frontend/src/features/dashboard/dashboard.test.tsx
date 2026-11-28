import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { dashboard, jsonError, kpi, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const DASH = `GET /api/v1/orgs/${ORG}/reports/dashboard`;
const ACCS = `GET /api/v1/orgs/${ORG}/seller-accounts`;
const acc = (over = {}) => ({ id: "a1", marketplace: "wildberries", name: "WB", token_hint: "abcd", status: "active", last_validated_at: null, last_sync_at: "x", created_at: "x", ...over });
const base = (extra: Record<string, unknown> = {}) => ({ "GET /api/v1/auth/me": me(), [ACCS]: [acc()], ...extra });

beforeEach(() => localStorage.clear());

describe("дашборд: ключевые показатели и диаграммы только из формул", () => {
  it("показывает ключевые показатели по всем магазинам; без пояснительного заголовка и блока расчётов", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/");
    const revenue = await screen.findByTestId("kpi-revenue");
    expect(revenue).toHaveTextContent("123 600,00 ₽");
    expect(revenue).toHaveTextContent("▲");                                                      // рост к прошлому периоду
    expect(screen.getByTestId("kpi-margin")).toHaveTextContent("Wildberries: 25,00 %");         // проценты не суммируются — показаны по маркетплейсам
    expect(screen.queryByText(/Все ваши магазины в одном окне/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Дашборд" })).toBeNull();
    expect(screen.queryByText("Расчётные показатели")).toBeNull();                              // расчётные показатели — только в P&L
    expect(screen.queryByText("Дополнительные показатели")).toBeNull();
  });

  it("подсказка показателя: описание, значения по маркетплейсам и прошлый период", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/");
    const tip = within(await screen.findByTestId("kpi-revenue")).getByRole("tooltip", { hidden: true });
    expect(tip).toHaveTextContent("Продажи без возвратов");
    expect(tip).toHaveTextContent("Wildberries");
    expect(tip).toHaveTextContent("120 000,00 ₽");
    expect(tip).toHaveTextContent("Ozon");
    expect(tip).toHaveTextContent("Пред. период");
    expect(tip).toHaveTextContent("100 000,00 ₽");
  });

  it("столбчатая диаграмма с накоплением: один столбец на магазин, сегменты — выбранные показатели; подсказка при наведении", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/");
    const chart = await screen.findByRole("img", { name: "Показатели по магазинам" });
    const bars = Array.from(chart.querySelectorAll("[data-bar]"));
    expect(bars.map((b) => b.getAttribute("data-bar"))).toEqual(["s1", "s2", "s3"]);                 // каждый магазин — отдельный столбец
    expect(bars[0].querySelectorAll("rect.seg")).toHaveLength(2);                                      // выручка + расходы
    expect(bars[2].querySelectorAll("rect.seg")).toHaveLength(1);                                      // у Ozon нет значения «расходы» — нулевой сегмент не рисуем
    expect(bars[0].querySelector("rect.seg")).toHaveAttribute("fill", "#336699");                      // цвет из настроек поля
    await userEvent.hover(bars[0].querySelector("rect.seg")!);
    await waitFor(() => expect(document.querySelector(".chart-tip")).not.toBeNull());
    const t = document.querySelector(".chart-tip") as HTMLElement;
    expect(t).toHaveTextContent("WB основной");
    expect(t).toHaveTextContent("Выручка: 100 000,00");
    expect(t).toHaveTextContent("Расходы: 30 000,00");
    expect(t).toHaveTextContent("77%");                                                               // доля сегмента в столбце
  });

  it("динамика: переключение показателя; проценты в динамику не попадают", async () => {
    mockFetch(base({ [DASH]: dashboard({ kpis: [...dashboard().kpis, kpi({ code: "costs", name: "Расходы", total: "35000.00", by_marketplace: [{ marketplace: "wildberries", title: "Wildberries", value: "35000.00", previous: null }], series: { "2026-06": "1", "2026-07": "2" }, series_by_marketplace: { wildberries: { "2026-06": "10000.00", "2026-07": "35000.00" } } })] }) }));
    renderApp("/");
    const group = await screen.findByRole("group", { name: "Показатель динамики" });
    expect(within(group).queryByRole("button", { name: "Маржа" })).toBeNull();
    expect(await screen.findByRole("img", { name: "Динамика: Выручка" })).toBeInTheDocument();
    await userEvent.click(within(group).getByRole("button", { name: "Расходы" }));
    expect(await screen.findByRole("img", { name: "Динамика: Расходы" })).toBeInTheDocument();
  });

  it("«Начало работы» — компактно и внизу страницы, после диаграмм", async () => {
    mockFetch(base({ [ACCS]: [acc({ last_sync_at: null })], [DASH]: dashboard() }));
    renderApp("/");
    const setup = await screen.findByRole("region", { name: "Начало работы" });
    expect(setup).toHaveTextContent("Загрузить данные");
    const chart = screen.getByRole("img", { name: "Показатели по магазинам" });
    expect(chart.compareDocumentPosition(setup) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();   // подсказка ниже диаграмм
    expect(setup.closest(".card")).toBeNull();                                                      // не большая карточка
  });

  it("состояния: нет магазинов, формулы не заданы, нет данных, ошибка", async () => {
    mockFetch({ "GET /api/v1/auth/me": me(), [ACCS]: [], [DASH]: () => jsonError(409, "Нет подключённых магазинов") });
    const a = renderApp("/");
    expect(await screen.findByText("Магазины ещё не подключены")).toBeInTheDocument();
    a.unmount();

    mockFetch({ "GET /api/v1/auth/me": me("admin", true), [ACCS]: [acc()], [DASH]: dashboard({ has_formulas: false, kpis: [], stores: [], chart_fields: [], has_data: false }) });
    const b = renderApp("/");
    expect(await screen.findByText("Показатели дашборда не настроены")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Настроить расчёты" }).length).toBeGreaterThan(0);
    b.unmount();

    mockFetch(base({ [DASH]: dashboard({ has_data: false }) }));
    const c = renderApp("/");
    expect(await screen.findByText(/За выбранный период нет данных/)).toBeInTheDocument();
    c.unmount();

    mockFetch(base({ [DASH]: () => jsonError(500, "boom") }));
    renderApp("/");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});

describe("общий фильтр периода", () => {
  it("один период для дашборда и P&L: меняется сверху, запоминается и применяется ко всем отчётам", async () => {
    const calls: URL[] = [];
    const { calls: c } = mockFetch(base({
      [DASH]: (u: URL) => { calls.push(u); return dashboard(); },
      [`GET /api/v1/orgs/${ORG}/reports/calculations`]: { periods: [], fields: [] },
    }));
    const first = renderApp("/");
    await screen.findByTestId("kpi-revenue");
    await userEvent.click(screen.getByRole("button", { name: "Прошлый месяц" }));
    await userEvent.selectOptions(screen.getByLabelText("Детализация"), "total");
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("granularity")).toBe("total"));
    const lastMonthFrom = calls.at(-1)!.searchParams.get("date_from");
    first.unmount();
    renderApp("/pnl");                                                                              // тот же период в другом отчёте
    await screen.findByRole("tablist", { name: "Маркетплейс" });
    await waitFor(() => {
      const p = c.filter((x) => x.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams;
      expect(p.get("date_from")).toBe(lastMonthFrom);
      expect(p.get("granularity")).toBe("total");
    });
    expect(screen.getByRole("button", { name: "Прошлый месяц" })).toHaveAttribute("aria-pressed", "true");
  });

  it("неверный диапазон не отправляется на сервер и показывает причину; панель периода только в отчётах", async () => {
    const { calls } = mockFetch(base({ [DASH]: dashboard(), [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [acc()] }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    const n = calls.filter((x) => x.url.pathname.endsWith("/reports/dashboard")).length;
    const from = screen.getByLabelText("С");
    await userEvent.clear(from); await userEvent.type(from, "2099-12-31");
    expect(await screen.findByText("Дата «По» раньше даты «С»")).toBeInTheDocument();
    expect(calls.filter((x) => x.url.pathname.endsWith("/reports/dashboard")).length).toBe(n);
  });
});
