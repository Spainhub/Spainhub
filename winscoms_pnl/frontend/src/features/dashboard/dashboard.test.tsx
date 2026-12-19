import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { dashboard, jsonError, kpi, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const DASH = `GET /api/v1/orgs/${ORG}/reports/dashboard`;
const ACCS = `GET /api/v1/orgs/${ORG}/seller-accounts`;
const acc = (over = {}) => ({ id: "a1", marketplace: "wildberries", name: "WB", token_hint: "abcd", status: "active", last_validated_at: null, last_sync_at: "x", created_at: "x", ...over });
const base = (extra: Record<string, unknown> = {}) => ({ "GET /api/v1/auth/me": me(), [ACCS]: [acc()], ...extra });

beforeEach(() => localStorage.clear());

async function openStatus(): Promise<HTMLElement> {
  const box = (await screen.findByText("Отчёт может быть неполным:")).closest(".notice") as HTMLElement;
  const toggle = within(box).getByRole("button", { name: /Отчёт может быть неполным/ });
  if (toggle.getAttribute("aria-expanded") !== "true") await userEvent.click(toggle);
  return box;
}

describe("дашборд: ключевые показатели и диаграммы только из формул", () => {
  it("показывает ключевые показатели по всем магазинам; без пояснительного заголовка и блока расчётов", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/");
    const revenue = await screen.findByTestId("kpi-revenue");
    expect(revenue).toHaveTextContent("123 600,00 ₽");
    expect(revenue.querySelector(".kpi-delta.up svg")).not.toBeNull();                                                      // рост к прошлому периоду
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
    const fill = bars[0].querySelector("rect.seg")!.getAttribute("fill")!;
    expect(fill).toMatch(/^url\(#/);                                                                  // сегменты — с градиентом
    const grad = chart.querySelector(fill.slice(4, -1))!;
    expect(grad.tagName.toLowerCase()).toBe("lineargradient");
    expect(grad.querySelector("stop")).toHaveAttribute("stop-color", "#336699");                       // цвет из настроек поля
    await userEvent.hover(bars[0].querySelector("rect.seg")!);
    await waitFor(() => expect(document.querySelector(".chart-tip")).not.toBeNull());
    const t = document.querySelector(".chart-tip") as HTMLElement;
    expect(t).toHaveTextContent("WB основной");
    expect(t).toHaveTextContent("Выручка: 100 000,00");
    expect(t).toHaveTextContent("Расходы: 30 000,00");
    expect(t).toHaveTextContent("77%");                                                               // доля сегмента в столбце
  });

  it("динамика: показатель выбирается из отмеченных в расчётах, проценты по частям не раскладываются, разбивка — по маркетплейсам и магазинам", async () => {
    const f = (code: string, name: string, output_type: "currency" | "percent") => ({ code, name, color: null, unit: null, output_type, decimals: 0, series: { "2026-06": "10", "2026-07": "20" },
      by_marketplace: { wildberries: { "2026-06": "6", "2026-07": "12" }, ozon: { "2026-06": "4", "2026-07": "8" } }, by_store: { s1: { "2026-06": "6", "2026-07": "12" }, s3: { "2026-06": "4", "2026-07": "8" } } });
    mockFetch(base({ [DASH]: dashboard({ dynamics: { periods: ["2026-06", "2026-07"], fields: [f("revenue", "Выручка", "currency"), f("margin", "Маржа %", "percent")] } }) }));
    renderApp("/");
    expect(await screen.findByRole("img", { name: "Динамика: Выручка" })).toBeInTheDocument();
    const card = screen.getByText("Динамика", { exact: true }).closest("section")!;
    const split = within(card).getByRole("combobox", { name: "Разбивка динамики" });
    const first = () => screen.getByRole("img", { name: /Динамика:/ }).querySelectorAll("g[data-bar]:first-of-type rect.seg");
    expect(first()).toHaveLength(1);                                                                // итог по выборке
    await userEvent.selectOptions(split, "marketplace");
    expect(first()).toHaveLength(2);                                                                // Wildberries + Ozon
    await userEvent.selectOptions(split, "store");
    expect(first()).toHaveLength(2);                                                                // магазины s1 и s3
    await userEvent.selectOptions(within(card).getByRole("combobox", { name: "Показатель динамики" }), "margin");
    expect(await screen.findByRole("img", { name: "Динамика: Маржа %" })).toBeInTheDocument();
    expect(within(card).getByRole("combobox", { name: "Разбивка динамики" })).toBeDisabled();       // процент — только итог
  });

  it("в диаграммах нет «н/д» и «нет данных»: у пустых элементов — ничего, строки без значения не попадают в подсказку", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/");
    const chart = await screen.findByRole("img", { name: "Показатели по магазинам" });
    await userEvent.hover(chart.querySelectorAll("[data-bar='s3'] rect.seg")[0]);                    // у Ozon нет значения «расходы»
    await waitFor(() => expect(document.querySelector(".chart-tip")).not.toBeNull());
    expect(document.querySelector(".chart-tip")).not.toHaveTextContent("нет данных");
    expect(document.querySelector(".chart-tip")).not.toHaveTextContent("Расходы");
    expect(document.body.textContent).not.toMatch(/н\/д|N\/A|n\/d/i);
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

const open_ = async () => userEvent.click(screen.getByRole("button", { name: /^Период:/ }));
const day = (iso: string) => document.querySelector(`[data-date="${iso}"]`) as HTMLElement;

describe("общий фильтр периода", () => {
  it("без подписей «С», «По», «Детализация», «Период»; быстрые периоды — выпадающий список быстрых периодов", async () => {
    mockFetch(base({ [DASH]: dashboard() }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    const bar = screen.getByRole("group", { name: "Фильтры отчётов" });
    for (const t of ["С", "По", "Детализация", "Период"]) expect(within(bar).queryByText(t)).toBeNull();       // видимых подписей нет
    expect(screen.queryByLabelText("Период")).toBeNull();                                        // отдельного фильтра «Период» нет — период задаётся календарём
    expect(screen.queryByRole("option", { name: "30 дней" })).toBeNull();
  });

  it("детализация: по дням, неделям, месяцам, кварталам и итого — уходит на сервер", async () => {
    const calls: URL[] = [];
    mockFetch(base({ [DASH]: (u: URL) => { calls.push(u); return dashboard(); } }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    const g = screen.getByLabelText("Детализация");
    expect(within(g).getAllByRole("option").map((o) => o.textContent)).toEqual(["По дням", "По неделям", "По месяцам", "По кварталам", "Итого"]);
    for (const v of ["week", "quarter"]) {
      await userEvent.selectOptions(g, v);
      await waitFor(() => expect(calls.at(-1)!.searchParams.get("granularity")).toBe(v));
    }
  });

  it("один календарь вместо двух полей: диапазон — двумя кликами, начало и конец упорядочиваются", async () => {
    const calls: URL[] = [];
    mockFetch(base({ [DASH]: (u: URL) => { calls.push(u); return dashboard(); } }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    expect(document.querySelectorAll('input[type="date"]')).toHaveLength(0);
    await open_();
    const first = document.querySelector("[data-date]")!.getAttribute("data-date")!;           // 1-е число левого месяца
    const ym = first.slice(0, 7);
    await userEvent.click(day(`${ym}-20`));                                                      // начало
    expect(screen.getByText(/Начало 20\.\d\d\.\d{4} — выберите конец/)).toBeInTheDocument();
    await userEvent.click(day(`${ym}-05`));                                                      // конец раньше начала → порядок меняется
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("date_from")).toBe(`${ym}-05`));
    expect(calls.at(-1)!.searchParams.get("date_to")).toBe(`${ym}-20`);
    expect(screen.queryByRole("dialog", { name: "Выбор периода" })).toBeNull();                 // после выбора закрывается
    expect(screen.queryByRole("option", { name: "Свой период" })).toBeNull();
  });

  it("диапазон можно протянуть мышью от начальной даты к конечной; Esc закрывает без изменений", async () => {
    const calls: URL[] = [];
    mockFetch(base({ [DASH]: (u: URL) => { calls.push(u); return dashboard(); } }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    await open_();
    const ym = document.querySelector("[data-date]")!.getAttribute("data-date")!.slice(0, 7);
    fireEvent.mouseDown(day(`${ym}-03`)); fireEvent.mouseEnter(day(`${ym}-09`)); fireEvent.mouseUp(day(`${ym}-09`));
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("date_from")).toBe(`${ym}-03`));
    expect(calls.at(-1)!.searchParams.get("date_to")).toBe(`${ym}-09`);
    const n = calls.length;
    await open_();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Выбор периода" })).toBeNull();
    expect(calls.length).toBe(n);
  });

  it("быстрый период и детализация — общие для дашборда и P&L; запоминаются", async () => {
    const calls: URL[] = [];
    const { calls: c } = mockFetch(base({
      [DASH]: (u: URL) => { calls.push(u); return dashboard(); },
      [`GET /api/v1/orgs/${ORG}/reports/calculations`]: { periods: [], fields: [] },
    }));
    const first = renderApp("/");
    await screen.findByTestId("kpi-revenue");
    await userEvent.selectOptions(screen.getByLabelText("Детализация"), "quarter");
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("granularity")).toBe("quarter"));
    const lastMonthFrom = calls.at(-1)!.searchParams.get("date_from");
    first.unmount();
    renderApp("/pnl");
    await screen.findByRole("tablist", { name: "Маркетплейс" });
    await waitFor(() => {
      const p = c.filter((x) => x.url.pathname.endsWith("/reports/calculations")).at(-1)!.url.searchParams;
      expect(p.get("date_from")).toBe(lastMonthFrom);
      expect(p.get("granularity")).toBe("quarter");
    });
    expect(screen.getByLabelText("Магазин")).toBeInTheDocument();                              // магазин — в той же общей панели и на P&L
  });
});

describe("дашборд: магазин, комбинированная и круговая диаграммы", () => {
  const ACCS_2 = [acc({ id: "s1", name: "WB основной" }), acc({ id: "s3", marketplace: "ozon", name: "Ozon магазин" })];

  it("фильтр «Магазин»: несколько магазинов; «Маркетплейс» — агрегат по маркетплейсу", async () => {
    const calls: URL[] = [];
    mockFetch(base({ [ACCS]: [...ACCS_2, acc({ id: "s2", name: "WB второй" })], [DASH]: (u: URL) => { calls.push(u); return dashboard(); } }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    expect(calls[0].searchParams.get("account_ids")).toBeNull();
    expect(calls[0].searchParams.get("marketplace")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Магазин" }));
    expect(screen.getByLabelText("Все магазины")).toBeChecked();
    await userEvent.click(screen.getByLabelText("WB основной"));
    await userEvent.click(screen.getByLabelText("Ozon магазин"));
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("account_ids")!.split(",").sort()).toEqual(["s1", "s3"]));          // 2 из 3
    await userEvent.selectOptions(screen.getByLabelText("Маркетплейс"), "ozon");                  // сменили маркетплейс — выбор магазинов сброшен
    await waitFor(() => expect(calls.at(-1)!.searchParams.get("marketplace")).toBe("ozon"));
    expect(calls.at(-1)!.searchParams.get("account_ids")).toBeNull();
  });

  const COMBO = { periods: ["2026-06", "2026-07"], fields: [
    { code: "revenue", name: "Выручка", color: "#336699", unit: null, output_type: "currency" as const, decimals: 0, series: { "2026-06": "100000", "2026-07": "150000" } },
    { code: "margin", name: "Маржа", color: null, unit: null, output_type: "percent" as const, decimals: 1, series: { "2026-06": "20", "2026-07": "25.5" } },
  ] };
  const PIE = { fields: [
    { code: "revenue", name: "Выручка", color: null, unit: null, output_type: "currency" as const, decimals: 0 },
    { code: "costs", name: "Расходы", color: null, unit: null, output_type: "currency" as const, decimals: 0 },
  ], slices: [{ code: "profit", name: "Прибыль", color: "#23a26d", unit: null, output_type: "currency" as const, decimals: 0, value: "75000" }, { code: "costs", name: "Расходы", color: null, unit: null, output_type: "currency" as const, decimals: 0, value: "25000" }] };

  it("неполный итог помечается ⚠ с причиной (маркетплейс без формулы)", async () => {
    const d = dashboard();
    mockFetch(base({ [DASH]: dashboard({ kpis: [{ ...d.kpis[0], errors: ["Ozon: нет формулы — маркетплейс в итог не входит"] }, d.kpis[1]] }) }));
    renderApp("/");
    expect(await screen.findByRole("img", { name: /Ozon: нет формулы/ })).toBeInTheDocument();
  });

  it("панель полноты данных: ошибка загрузки, недействительный ключ и устаревшие данные помечаются у цифр", async () => {
    const old = new Date(Date.now() - 5 * 86400_000).toISOString();
    mockFetch(base({ [ACCS]: [
      acc({ id: "a1", name: "WB основной", last_sync_at: new Date().toISOString() }),
      acc({ id: "a2", name: "Ozon ООО-2", marketplace: "ozon", last_sync_at: old, last_job: { status: "failed", error_message: "Ozon отклонил ключ" } }),
      acc({ id: "a3", name: "Ozon ИП", marketplace: "ozon", status: "auth_error", last_sync_at: new Date().toISOString() }),
    ], [DASH]: dashboard() }));
    renderApp("/");
    const box = await openStatus();
    expect(box).toHaveTextContent("Ozon ООО-2 — последняя загрузка завершилась ошибкой: Ozon отклонил ключ; не обновлялись с");
    expect(box).toHaveTextContent("Ozon ИП — ключ недействителен");
    expect(box).not.toHaveTextContent("WB основной");                                              // у исправного магазина замечаний нет
  });

  it("юрлица: фильтр выбирает все магазины юрлица; динамика раскладывается по юрлицам", async () => {
    const f = { code: "revenue", name: "Выручка", color: null, unit: null, output_type: "currency" as const, decimals: 0, series: { "2026-06": "30", "2026-07": "70" },
      by_marketplace: {}, by_store: { s1: { "2026-06": "10", "2026-07": "20" }, s2: { "2026-06": "5", "2026-07": "10" }, s3: { "2026-06": "15", "2026-07": "40" } } };
    const d = dashboard();
    const { calls } = mockFetch(base({ [ACCS]: [acc({ id: "s1", name: "WB-1", legal_entity: "ООО Ромашка" }), acc({ id: "s2", name: "WB-2", legal_entity: "ООО Ромашка" }), acc({ id: "s3", name: "Ozon-1", marketplace: "ozon", legal_entity: "ИП Иванов" })],
      [DASH]: { ...d, stores: d.stores.map((s, i) => ({ ...s, legal_entity: i < 2 ? "ООО Ромашка" : "ИП Иванов" })), dynamics: { periods: ["2026-06", "2026-07"], fields: [f] } } }));
    renderApp("/");
    const card = (await screen.findByText("Динамика", { exact: true })).closest("section") as HTMLElement;
    await userEvent.selectOptions(within(card).getByRole("combobox", { name: "Разбивка динамики" }), "entity");
    expect(screen.getByRole("img", { name: /Динамика:/ }).querySelectorAll("g[data-bar]:first-of-type rect.seg")).toHaveLength(2);       // два юрлица
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Юрлицо" }), "ООО Ромашка");
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith("/reports/dashboard") && c.url.searchParams.get("account_ids") === "s1,s2")).toBe(true));      // выбраны оба магазина юрлица
  });

  it("покрытие периода: данные магазина кончаются раньше конца периода — предупреждение с датой", async () => {
    const today = new Date();
    const iso = (d: Date) => d.toISOString().slice(0, 10);
    const last = new Date(today.getTime() - 20 * 86400_000);
    mockFetch(base({ [ACCS]: [acc({ last_sync_at: today.toISOString() })], [`GET /api/v1/orgs/${ORG}/reports/data-coverage`]: { days_in_period: 31, accounts: { a1: { first_date: "2026-01-01", last_date: iso(last), days_with_data: 10 } } }, [DASH]: dashboard({ date_to: iso(today) }) }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    const box = await openStatus();
    expect(box).toHaveTextContent("данные только до");
  });

  it("себестоимость: доля проданных единиц без себестоимости — предупреждение о завышенной прибыли со ссылкой", async () => {
    mockFetch(base({ [ACCS]: [acc({ last_sync_at: new Date().toISOString() })], [`GET /api/v1/orgs/${ORG}/reports/cogs-coverage`]: { units_total: 100, units_costed: 60, share: 0.6, missing_products: 4, missing: [{ marketplace: "wildberries", nm_id: 1, vendor_code: "B-2", units: 20 }] }, [DASH]: dashboard() }));
    renderApp("/");
    await openStatus();
    const li = (await screen.findByText(/Себестоимость задана для 60% проданных единиц/)).closest("li") as HTMLElement;
    expect(li).toHaveTextContent("товаров без неё: 4, например B-2");
    expect(within(li).getByRole("link", { name: "Задать себестоимость" })).toHaveAttribute("href", "/costs");
  });

  it("замечания к данным свёрнуты в тонкую строку: раскрываются, скрываются и возвращаются значком; новые замечания показываются снова", async () => {
    localStorage.clear();
    const bad = acc({ id: "a2", name: "Ozon ООО-2", marketplace: "ozon", status: "auth_error", last_sync_at: new Date().toISOString() });
    mockFetch(base({ [ACCS]: [bad], [DASH]: dashboard() }));
    renderApp("/");
    const box = (await screen.findByText("Отчёт может быть неполным:")).closest(".notice") as HTMLElement;
    expect(within(box).queryByText(/ключ недействителен/)).toBeNull();                                // по умолчанию подробностей нет
    await userEvent.click(within(box).getByRole("button", { name: /Отчёт может быть неполным/ }));
    expect(within(box).getByText(/ключ недействителен/)).toBeInTheDocument();
    await userEvent.click(within(box).getByRole("button", { name: "Скрыть замечания" }));
    expect(screen.queryByText("Отчёт может быть неполным:")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /Замечания к данным: 1/ }));              // значок возвращает строку
    expect(await screen.findByText("Отчёт может быть неполным:")).toBeInTheDocument();
    localStorage.clear();
  });

  it("панель полноты данных: когда всё в порядке — одна спокойная строка с временем обновления", async () => {
    mockFetch(base({ [ACCS]: [acc({ last_sync_at: new Date().toISOString() })], [DASH]: dashboard() }));
    renderApp("/");
    expect(await screen.findByTestId("data-status")).toHaveTextContent("Данные актуальны");
  });

  it("сравнение по периодам: разбивка по маркетплейсам и магазинам; круговая — «Магазин» и доп. столбцы по отмеченным общим полям", async () => {
    const combo = { periods: ["2026-06", "2026-07"], fields: [{ ...COMBO.fields[0], by_marketplace: { wildberries: { "2026-06": "60000", "2026-07": "90000" }, ozon: { "2026-06": "40000", "2026-07": "60000" } },
      by_store: { s1: { "2026-06": "60000", "2026-07": "90000" }, s3: { "2026-06": "40000", "2026-07": "60000" } } }] };
    mockFetch(base({ [DASH]: dashboard({ combo, pie: PIE, stores: dashboard().stores.map((s) => ({ ...s, values: { ...s.values, costs: "1000" } })) }) }));
    renderApp("/");
    const cmb = await screen.findByRole("img", { name: "Сравнение показателей по периодам" });
    expect(cmb.querySelectorAll("rect[fill^='url(#']")).toHaveLength(2);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Разбивка сравнения" }), "marketplace");
    const split = screen.getByRole("img", { name: "Сравнение показателей по периодам" });
    expect(split.querySelectorAll("rect[fill^='url(#']")).toHaveLength(4);                       // 2 маркетплейса × 2 периода
    const legend = within(split.closest(".chart") as HTMLElement).getByRole("list");
    expect(legend).toHaveTextContent("Выручка · Wildberries");
    expect(legend).toHaveTextContent("Выручка · Ozon");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Разбивка сравнения" }), "store");
    expect(within(screen.getByRole("img", { name: "Сравнение показателей по периодам" }).closest(".chart") as HTMLElement).getByRole("list")).toHaveTextContent("Выручка · WB основной");
    const pie = document.querySelector(".pie") as HTMLElement;
    expect(within(pie).getByText("Магазин")).toBeInTheDocument();                                // колонка «Магазин» остаётся
    expect(within(pie).getAllByText("Расходы").length).toBeGreaterThan(0);                       // второе отмеченное поле — отдельный столбец
  });

  it("комбинированная диаграмма (столбцы с градиентом + линия) и круговая показываются, когда есть значения", async () => {
    mockFetch(base({ [DASH]: dashboard({ combo: COMBO, pie: PIE }) }));
    renderApp("/");
    const combo = await screen.findByRole("img", { name: "Сравнение показателей по периодам" });
    expect(combo.querySelectorAll("linearGradient").length).toBeGreaterThanOrEqual(1);          // градиент столбцов
    expect(combo.querySelectorAll("rect[fill^='url(#']").length).toBe(2);                       // столбцы выручки за два периода
    expect(combo.querySelector("path[stroke^='#']")).not.toBeNull();                            // линия сравниваемого показателя — своим цветом
    await userEvent.hover(combo.querySelectorAll("rect[tabindex='0']")[1]);
    await waitFor(() => expect(document.querySelector(".chart-tip")).not.toBeNull());
    expect(document.querySelector(".chart-tip")).toHaveTextContent("Выручка: 150 000");
    expect(document.querySelector(".chart-tip")).toHaveTextContent("Маржа: 25,5 %");
    const pie = screen.getByRole("img", { name: "Доли магазинов: Выручка" });
    expect(pie.querySelectorAll("path.seg")).toHaveLength(3);                                   // сектор = магазин
    expect(screen.getByText("80,9%")).toBeInTheDocument();                                      // 100000 из 123600
    expect(within(document.querySelector(".pie") as HTMLElement).getByText("WB основной")).toBeInTheDocument();
    expect(screen.queryByLabelText("Показатель круговой диаграммы")).toBeNull();                 // отдельного фильтра у круговой нет — магазины выбираются в общей панели
  });

  it("пустые месяцы в диаграмме сравнения не рисуются: колонки только там, где есть данные", async () => {
    const wide = { periods: ["2026-05", "2026-06", "2026-07", "2026-08", "2026-09"], fields: COMBO.fields.map((f) => ({ ...f, series: { ...f.series, "2026-05": null, "2026-08": "0.00", "2026-09": null } })) };
    mockFetch(base({ [DASH]: dashboard({ combo: wide, pie: PIE }) }));
    renderApp("/");
    const combo = await screen.findByRole("img", { name: "Сравнение показателей по периодам" });
    expect(combo.querySelectorAll("rect[tabindex='0']")).toHaveLength(2);                          // только июнь и июль
  });

  it("если значений нет — диаграммы не отображаются", async () => {
    mockFetch(base({ [DASH]: dashboard({ combo: null, pie: null }) }));
    renderApp("/");
    await screen.findByTestId("kpi-revenue");
    expect(screen.queryByRole("img", { name: "Сравнение показателей по периодам" })).toBeNull();
    expect(screen.queryByRole("img", { name: /Доли магазинов/ })).toBeNull();
    expect(screen.queryByText("Сравнение по периодам")).toBeNull();
    expect(screen.queryByText("Доли магазинов")).toBeNull();
  });

  it("динамика не рисует пустые столбцы: только периоды с данными", async () => {
    mockFetch(base({ [DASH]: dashboard({ periods: ["2026-05", "2026-06", "2026-07", "2026-08"] }) }));
    renderApp("/");
    const dyn = await screen.findByRole("img", { name: /Динамика/ });
    expect(dyn.querySelectorAll("g[data-bar]").length).toBe(2);                              // в фикстуре данные есть только за 2026-06/07
  });

  it("динамика — один агрегированный столбец на период; сравнение: линия задаётся полем, а не процентом", async () => {
    const combo = { periods: ["2026-06", "2026-07"], fields: [
      { code: "revenue", name: "Выручка", color: "#336699", unit: null, output_type: "currency" as const, decimals: 0, line: false, series: { "2026-06": "100", "2026-07": "150" } },
      { code: "orders", name: "Заказы", color: "#e03131", unit: null, output_type: "integer" as const, decimals: 0, line: true, series: { "2026-06": "10", "2026-07": "30" } },
    ] };
    mockFetch(base({ [DASH]: dashboard({ combo }) }));
    renderApp("/");
    const dyn = await screen.findByRole("img", { name: /Динамика/ });
    expect(dyn.querySelectorAll("g[data-bar]")).toHaveLength(2);
    expect(dyn.querySelectorAll("g[data-bar]:first-of-type rect.seg")).toHaveLength(1);        // один сегмент — сумма по выбранным магазинам
    const cmb = await screen.findByRole("img", { name: "Сравнение показателей по периодам" });
    expect(cmb.querySelectorAll("rect[fill^='url(#']")).toHaveLength(2);                        // столбцы — только выручка
    expect(cmb.querySelector("path[stroke='#e03131']")).not.toBeNull();                         // линия «Заказы» — цветом поля
  });

  it("ползунок под «Динамикой»: масштаб с клавиатуры и «Весь график»; легенда — над графиком по центру", async () => {
    const periods = ["2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08"];
    const series = Object.fromEntries(periods.map((p, i) => [p, String((i + 1) * 1000)]));
    const k = dashboard().kpis[0];
    mockFetch(base({ [DASH]: dashboard({ periods, kpis: [{ ...k, series, series_by_marketplace: { wildberries: series } }] }) }));
    renderApp("/");
    const dyn = await screen.findByRole("img", { name: /Динамика/ });
    expect(dyn.querySelectorAll("g[data-bar]")).toHaveLength(6);
    const slider = screen.getByRole("slider", { name: /Масштаб и прокрутка: Динамика/ });
    expect(screen.getAllByRole("button", { name: "Весь график" })[0]).toBeDisabled();
    slider.focus();
    await userEvent.keyboard("+++");                                                            // приблизили: видно 3 из 6
    expect(dyn.querySelectorAll("g[data-bar]")).toHaveLength(3);
    await userEvent.keyboard("{ArrowRight}{ArrowRight}");                                       // прокрутка к концу
    expect(slider).toHaveAttribute("aria-valuenow", "3");
    expect(dyn.querySelector("g[data-bar]")).toHaveAttribute("data-bar", "2026-06");
    await userEvent.click(screen.getAllByRole("button", { name: "Весь график" })[0]);
    expect(dyn.querySelectorAll("g[data-bar]")).toHaveLength(6);
    expect(dyn.closest(".chart")!.firstElementChild).toHaveClass("legend-list", "top");
  });

  it("недельные и квартальные периоды подписаны понятно", async () => {
    mockFetch(base({ [DASH]: dashboard({ granularity: "week", periods: ["2026-W47", "2026-W48"], combo: { ...COMBO, periods: ["2026-W47", "2026-W48"], fields: [{ ...COMBO.fields[0], series: { "2026-W47": "1", "2026-W48": "2" } }] } }) }));
    renderApp("/");
    const combo = await screen.findByRole("img", { name: "Сравнение показателей по периодам" });
    expect(combo).toHaveTextContent("нед. 47, 2026");
    expect(combo).toHaveTextContent("нед. 48, 2026");
  });
});
