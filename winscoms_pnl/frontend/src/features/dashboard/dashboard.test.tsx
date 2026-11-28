import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { jsonError, me, metric, mockFetch, ORG, overview } from "../../test/fixtures";
import { renderApp } from "../../test/render";
import { Kpi } from "./Dashboard";

const OV = `GET /api/v1/orgs/${ORG}/reports/overview`;
const steps = {
  [`GET /api/v1/orgs/${ORG}/settings`]: { tax_regime: "usn_income" },
  [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [{ id: "a", last_sync_at: "x" }, { id: "b", last_sync_at: "x" }],
  [`GET /api/v1/orgs/${ORG}/costs`]: [{ id: 1 }],
  [`GET /api/v1/orgs/${ORG}/manual-entries`]: [{ id: 1 }],
};
const base = (extra: Record<string, unknown> = {}) => ({ "GET /api/v1/auth/me": me(), ...steps, ...extra });

describe("единый дашборд по всем магазинам", () => {
  it("показывает выручку, логистику и прибыль по каждому маркетплейсу и итог", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    const total = await screen.findByTestId("total-kpis");
    expect(within(total).getByTestId("kpi-total-revenue")).toHaveTextContent("123 600");
    expect(within(await screen.findByTestId("kpi-wildberries-revenue")).getByText(/120 000/)).toBeInTheDocument();
    expect(screen.getByTestId("kpi-ozon-revenue")).toHaveTextContent("3 600");
    expect(screen.getByRole("heading", { name: /Wildberries/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Ozon/ })).toBeInTheDocument();
    expect(screen.getByText("97.1% выручки".replace(".", ","))).toBeInTheDocument();          // доля WB в общей выручке
  });

  it("фильтр по маркетплейсу: остаётся только выбранный, итог = его показатели", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    await screen.findByTestId("total-kpis");
    await userEvent.selectOptions(screen.getByLabelText("Маркетплейс"), "ozon");
    expect(screen.getByTestId("kpi-total-revenue")).toHaveTextContent("3 600");
    expect(screen.queryByTestId("kpi-wildberries-revenue")).toBeNull();
    expect(screen.queryByText("Сравнение маркетплейсов")).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText("Маркетплейс"), "all");
    expect(screen.getByTestId("kpi-total-revenue")).toHaveTextContent("123 600");
  });

  it("недоступные метрики — «—» с причиной, а не нули", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    const log = await screen.findByTestId("kpi-ozon-logistics");
    expect(within(log).getByText("—")).toBeInTheDocument();
    expect(log).toHaveTextContent("нет логистики и услуг");
    expect(log).not.toHaveTextContent(/^Логистика0/);
    const profit = screen.getByTestId("kpi-ozon-profit");
    expect(profit).toHaveTextContent("Нет себестоимости для 2 из 6 шт.");
    expect(profit).toHaveTextContent("Предварительно: 2 260 ₽");
    // в итоге логистика — известная часть с пометкой, прибыль заблокирована
    expect(screen.getByTestId("kpi-total-logistics")).toHaveTextContent("Данные неполные: Ozon: нет данных");
    expect(screen.getByTestId("kpi-total-profit")).toHaveTextContent("Предварительно: 32 260 ₽");
    expect(screen.getByText(/Часть показателей не рассчитана/)).toBeInTheDocument();
  });

  it("сравнение с предыдущим периодом: рост расходов — плохо, снижение — хорошо", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    const wbLog = await screen.findByTestId("kpi-wildberries-logistics");
    expect(wbLog).toHaveTextContent("\u221220,00 % к предыдущему периоду".replace("\u2212", "\u2212"));
    expect(within(wbLog).getByText(/к предыдущему периоду/)).toHaveClass("good");            // логистика 15 000 → 12 000
    expect(within(screen.getByTestId("kpi-wildberries-revenue")).getByText(/к предыдущему периоду/)).toHaveClass("good");
  });

  it("график сравнения: три группы показателей, столбец на каждый маркетплейс, «н/д» вместо нулевого столбца", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    const chart = await screen.findByRole("img", { name: "Сравнение маркетплейсов: выручка, логистика и прибыль" });
    const titles = Array.from(chart.querySelectorAll("title")).map((t) => (t.textContent ?? "").replace(/\u00a0/g, " "));
    expect(titles).toHaveLength(6);                                                          // 3 показателя × 2 маркетплейса
    expect(titles).toContain("Выручка, Wildberries: 120 000,00");
    expect(titles).toContain("Выручка, Ozon: 3 600,00");
    expect(titles.some((t) => t?.startsWith("Логистика, Ozon: В отчёте реализации Ozon нет логистики и услуг"))).toBe(true);
    expect(chart.querySelectorAll("rect").length).toBeGreaterThanOrEqual(6);
    expect(within(chart.parentElement as HTMLElement).getByText("н/д", { selector: "li" , exact: false } as never)).toBeDefined();
  });

  it("динамика выручки по месяцам и таблица дополнительных показателей", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    expect(await screen.findByRole("img", { name: "Динамика выручки по маркетплейсам" })).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Дополнительные показатели" });
    const row = (name: string) => within(table).getByText(name).closest("tr") as HTMLElement;
    expect(within(row("Продано, шт.")).getAllByRole("cell").map((c) => c.textContent)).toEqual(["100", "6", "106"]);
    expect(within(row("Доля возвратов")).getAllByRole("cell")[1]).toHaveTextContent("16,67 %");
    expect(within(row("Начислено к выплате*")).getAllByRole("cell")[2]).toHaveTextContent("нет данных");     // итог не заполнен — не 0
    expect(within(row("Себестоимость")).getAllByRole("cell")[1]).toHaveTextContent("нет данных");
  });

  it("смена периода запрашивает сводку заново", async () => {
    const { calls } = mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    await screen.findByTestId("total-kpis");
    await userEvent.selectOptions(screen.getByLabelText("Период"), "last");
    const last = calls.filter((c) => c.url.pathname.endsWith("/reports/overview")).at(-1)!;
    expect(last.url.searchParams.get("granularity")).toBe("month");
    expect(calls.filter((c) => c.url.pathname.endsWith("/reports/overview")).length).toBeGreaterThanOrEqual(2);
  });

  it("если магазины не подключены — приглашение подключить; без политики — мастер настройки", async () => {
    mockFetch(base({ [OV]: () => jsonError(409, "Нет подключённых магазинов. Подключите маркетплейс в разделе «Подключения».") }));
    renderApp("/");
    expect(await screen.findByText("Магазины ещё не подключены")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Подключить магазин" })).toHaveAttribute("href", "/connections");
  });

  it("пустое состояние и ошибка загрузки", async () => {
    mockFetch(base({ [OV]: overview({ has_any_data: false }) }));
    const { unmount } = renderApp("/");
    expect(await screen.findByText("За выбранный период нет данных")).toBeInTheDocument();
    unmount();
    mockFetch(base({ [OV]: () => jsonError(500, "x") }));
    renderApp("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("Ошибка сервера");
  });

  it("один маркетплейс — тоже работает (без сетки сравнения)", async () => {
    const ov = overview();
    mockFetch(base({ [OV]: { ...ov, marketplaces: [ov.marketplaces[0]], total: { ...ov.total, metrics: ov.marketplaces[0].metrics } } }));
    renderApp("/");
    expect(await screen.findByTestId("kpi-wildberries-profit")).toHaveTextContent("30 000");
    expect(screen.queryByTestId("mp-ozon")).toBeNull();
  });

  it("KPI: неполные данные помечены, рост затрат отмечен как плохой", () => {
    const { rerender } = render(<Kpi title="Логистика" now={metric("120.00")} before={metric("100.00")} costLike />);
    expect(screen.getByText(/\+20,00 % к предыдущему периоду/)).toHaveClass("bad");
    rerender(<Kpi title="Прибыль" now={metric("120.00", "incomplete", ["Нет логистики Ozon"])} before={metric("100.00")} />);
    expect(screen.getByText(/Данные неполные: Нет логистики Ozon/)).toBeInTheDocument();
    expect(screen.getByText(/\+20,00 % к предыдущему периоду/)).toHaveClass("good");
  });
});

describe("мастер первой настройки", () => {
  const empty = (over: Record<string, unknown> = {}) => ({
    "GET /api/v1/auth/me": me(), [OV]: overview(),
    [`GET /api/v1/orgs/${ORG}/settings`]: null, [`GET /api/v1/orgs/${ORG}/seller-accounts`]: [],
    [`GET /api/v1/orgs/${ORG}/costs`]: [], [`GET /api/v1/orgs/${ORG}/manual-entries`]: [], ...over,
  });

  it("показывает шаги, подсвечивает следующий и ведёт к нужному разделу", async () => {
    mockFetch(empty());
    renderApp("/");
    const box = await screen.findByRole("region", { name: "Начало работы" });
    expect(box).toHaveTextContent("Выполнено 0 из 5");
    expect(within(box).getByRole("link", { name: "Открыть настройки" })).toHaveAttribute("href", "/settings");
    expect(within(box).getByRole("link", { name: "Загрузить себестоимость" })).toHaveAttribute("href", "/expenses?tab=costs");
  });

  it("скрывается, когда всё настроено", async () => {
    mockFetch(base({ [OV]: overview() }));
    renderApp("/");
    await screen.findByTestId("total-kpis");
    expect(screen.queryByRole("region", { name: "Начало работы" })).toBeNull();
  });
});
