import { screen, waitFor, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { CalcDef, CalcFieldInfo } from "../../api/types";
import { display, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const A = "/api/v1/admin/calculations";
const def = (over: Partial<CalcDef> = {}): CalcDef => ({ id: "d1", report: "wildberries", code: "sales", name: "Продажи", expression: "[quantity]", position: 10, is_active: true, is_general: false, version: 1, updated_at: "2026-07-01T00:00:00Z", filters: [], ...display(), ...over });
const FIELDS: CalcFieldInfo[] = [
  { key: "retailPriceWithDisc", label: "retailPriceWithDisc", type: "number", in_data: true, sample: "100" },
  { key: "quantity", label: "quantity", type: "number", in_data: true, sample: "2" },
  { key: "docTypeName", label: "docTypeName", type: "string", in_data: true, sample: "Продажа" },
  { key: "acquiringFee", label: "acquiringFee", type: "number", in_data: false, sample: null },
];
const routes = (defs: CalcDef[] = []) => ({
  "GET /api/v1/auth/me": me("admin", true),
  [`GET ${A}/wildberries/definitions`]: defs, [`GET ${A}/ozon/definitions`]: [],
  [`GET ${A}/wildberries/filters`]: [], [`GET ${A}/ozon/filters`]: [],
  [`GET ${A}/wildberries/fields`]: FIELDS, [`GET ${A}/ozon/fields`]: [{ key: "delivery_commission.amount", label: "Доставка: Сумма", type: "number", in_data: false, sample: null }],
  "GET /api/v1/admin/organizations": [{ id: ORG, name: "ООО", is_active: true }],
});
async function openTab() {
  renderApp("/admin");
  await userEvent.click(await screen.findByRole("tab", { name: "Расчёты" }));
}

describe("вкладка «Расчёты»", () => {
  it("показывает поля выбранного отчёта; переключение отчёта подгружает его поля", async () => {
    mockFetch(routes());
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    const picker = await screen.findByRole("complementary", { name: "Поля отчёта" });
    expect(within(picker).getByText("retailPriceWithDisc")).toBeInTheDocument();
    expect(within(picker).getByText("нет в данных")).toBeInTheDocument();            // поле из справочника без данных помечено
    await userEvent.type(screen.getByLabelText("Поиск поля"), "doc");
    expect(within(picker).queryByText("quantity")).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Ozon" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    expect(await screen.findByText("Доставка: Сумма")).toBeInTheDocument();
    expect(screen.queryByText("retailPriceWithDisc")).toBeNull();
  });

  it("поля и операции вставляются в формулу из выбора; формула проверяется и сохраняется", async () => {
    const { calls } = mockFetch({
      ...routes(),
      [`POST ${A}/wildberries/validate`]: (_u: URL, init?: RequestInit) => (JSON.parse(String(init?.body)).expression.includes("[quantity]")
        ? { ok: true, mode: "row", mode_hint: "Построчно: выражение считается для каждой строки и суммируется", fields: ["quantity"], calcs: [] }
        : { ok: false, error: { message: "Поля «x» нет в данных этого отчёта.", pos: 0 } }),
      [`POST ${A}/wildberries/definitions`]: def({ code: "revenue", name: "Выручка", expression: "[retailPriceWithDisc] * [quantity]" }),
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Выручка");
    await userEvent.type(screen.getByLabelText(/^Код/), "revenue");
    expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();             // пока нет формулы
    await userEvent.click(await screen.findByText("retailPriceWithDisc", { selector: ".picker-label" }));
    await userEvent.click(screen.getByRole("button", { name: "Вставить ×" }));
    await userEvent.click(screen.getByText("quantity", { selector: ".picker-label" }));
    expect(screen.getByLabelText("Формула")).toHaveValue("[retailPriceWithDisc] * [quantity]");
    expect(await screen.findByText(/Формула корректна/)).toBeInTheDocument();
    expect(screen.getByText(/Построчно/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Поле «Выручка» сохранено")).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions"))!;
    expect(JSON.parse(String(post.init?.body))).toMatchObject({ code: "revenue", name: "Выручка", expression: "[retailPriceWithDisc] * [quantity]", output_type: "number", is_active: true, row_style: "normal", level: 0, on_dashboard: false, in_chart: false });
  });

  it("ошибка формулы показывается с понятным текстом и блокирует сохранение", async () => {
    mockFetch({ ...routes(), [`POST ${A}/wildberries/validate`]: { ok: false, error: { message: "Поля «zzz» нет в данных этого отчёта.", pos: 4 } } });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "X");
    await userEvent.type(screen.getByLabelText(/^Код/), "x");
    await userEvent.type(screen.getByLabelText("Формула"), "[zzz] * 2");
    expect(await screen.findByText(/нет в данных этого отчёта/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
  });

  it("существующее поле: код не меняется, есть удаление и история версий; ошибка сервера при сохранении видна", async () => {
    mockFetch({
      ...routes([def()]),
      [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: ["quantity"], calcs: [] },
      [`PUT ${A}/wildberries/definitions/sales`]: () => new Response(JSON.stringify({ detail: { message: "Циклическая ссылка: {a} → {b} → {a}", pos: null } }), { status: 422, headers: { "content-type": "application/json" } }),
      [`GET ${A}/wildberries/definitions/sales/versions`]: [{ version: 1, action: "create", name: "Продажи", expression: "[quantity]", output_type: "number", is_active: true, changed_by: "u1", changed_at: "2026-07-01T10:00:00Z" }],
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Продажи" }));
    expect(screen.getByLabelText(/^Код/)).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Формула"), " + 1");
    await waitFor(() => expect(screen.getByRole("button", { name: "Опубликовать" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Опубликовать" }));
    expect(await screen.findByText(/Циклическая ссылка/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "История изменений" }));
    expect(await screen.findByText("создано")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Вернуть в редактор" }));                      // версия загружается в редактор, сохранять её нужно отдельно
    expect(screen.getByLabelText("Формула")).toHaveValue("[quantity]");
  });

  it("«Что изменится»: показывает значения было/станет по периодам, ничего не сохраняет", async () => {
    const { calls } = mockFetch({
      ...routes([def()]),
      [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: ["quantity"], calcs: [] },
      [`POST ${A}/wildberries/definitions/sales/impact`]: { periods: ["2026-07", "total"], dependents: [], changed: [{ code: "sales", name: "Продажи", edited: true, error: null, rows: { total: { old: "250.00", new: "150.00" } } }] },
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Продажи" }));
    const btn = screen.getByRole("button", { name: "Что изменится" });
    expect(btn).toBeDisabled();                                                                 // сначала нужно выбрать организацию для предпросмотра
    await userEvent.selectOptions(screen.getByLabelText(/Предпросмотр на данных организации/), ORG);
    await userEvent.click(screen.getByRole("button", { name: "Что изменится" }));
    expect(await screen.findByText("250.00")).toBeInTheDocument();
    expect(screen.getByText("150.00")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  });

  it("черновик: сохраняется отдельно от публикации, виден в редакторе и публикуется с комментарием", async () => {
    const { calls } = mockFetch({
      ...routes([def()]),
      [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: ["quantity"], calcs: [] },
      [`GET ${A}/wildberries/definitions/sales/draft`]: { base_version: 1, comment: "новая логика", updated_at: "2026-07-02T10:00:00Z", payload: { name: "Продажи", expression: "[quantity] * 2", output_type: "number", is_active: true } },
      [`PUT ${A}/wildberries/definitions/sales/draft`]: { base_version: 1, comment: "c", updated_at: "2026-07-03T10:00:00Z", payload: {} },
      [`POST ${A}/wildberries/definitions/sales/draft/publish`]: def({ version: 2 }),
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Продажи" }));
    expect(await screen.findByText(/Есть неопубликованный черновик/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Открыть в редакторе" }));
    expect(screen.getByLabelText("Формула")).toHaveValue("[quantity] * 2");
    await userEvent.type(screen.getByLabelText("Комментарий к версии"), "c");
    await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить черновик" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Сохранить черновик" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/draft"))).toBe(true));
    expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/definitions/sales"))).toBe(false);      // отчёты не затронуты
    await userEvent.click(screen.getByRole("button", { name: "Опубликовать черновик" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/draft/publish"))).toBe(true));
  });

  it("вкладка доступна только в администрировании платформы", async () => {
    mockFetch({ ...routes(), "GET /api/v1/auth/me": me("admin", false) });
    renderApp("/admin");
    expect(screen.queryByRole("tab", { name: "Расчёты" })).toBeNull();
  });

  it("параметры отображения уходят на сервер; заголовок раздела — без формулы; предпросмотр формата", async () => {
    const { calls } = mockFetch({
      ...routes(),
      [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: [], calcs: [] },
      [`POST ${A}/wildberries/definitions`]: def({ code: "x" }),
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Выручка");
    await userEvent.type(screen.getByLabelText(/^Код/), "revenue");
    await userEvent.type(screen.getByLabelText("Формула"), "[[quantity]");           // «[[» — буквальная «[» для userEvent
    await userEvent.selectOptions(screen.getByLabelText("Вид строки"), "subtotal");
    await userEvent.selectOptions(screen.getByLabelText("Отступ"), "2");
    await userEvent.selectOptions(screen.getByLabelText("Знаков после запятой"), "0");
    await userEvent.type(screen.getByLabelText(/^Единица/), "шт.");
    await userEvent.selectOptions(screen.getByLabelText("Отрицательные"), "parens");
    await userEvent.type(screen.getByLabelText("Подсказка при наведении"), "Всего продано");
    fireEvent.change(screen.getByLabelText("Цвет в диаграммах"), { target: { value: "#112233" } });
    await userEvent.click(screen.getByLabelText("Добавить значение в виджет"));
    await userEvent.click(screen.getByLabelText("Добавить в диаграмму «по магазинам»"));
    await userEvent.click(screen.getByLabelText("Колонка «Итого»"));
    expect(screen.getByText(/Так будет выглядеть/)).toHaveTextContent("(1 235 шт.)");                      // −1234,5 → скобки, 0 знаков, единица
    await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await screen.findByText("Поле «Выручка» сохранено");
    const body = JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions"))!.init?.body));
    expect(body).toMatchObject({ row_style: "subtotal", level: 2, decimals: 0, unit: "шт.", negative_style: "parens", description: "Всего продано", color: "#112233", on_dashboard: true, in_chart: true, show_total: false });

    await userEvent.click(screen.getByRole("button", { name: "+ Новое поле" }));
    await userEvent.selectOptions(await screen.findByLabelText("Вид строки"), "header");
    expect(screen.queryByLabelText("Формула")).toBeNull();                                                      // у заголовка формулы нет
    expect(screen.queryByLabelText("Добавить значение в виджет")).toBeNull();
    await userEvent.type(screen.getByLabelText("Название"), "Раздел");
    await userEvent.type(screen.getByLabelText(/^Код/), "sec");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions")).length).toBe(2));
    expect(JSON.parse(String(calls.filter((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions"))[1].init?.body))).toMatchObject({ row_style: "header", expression: "" });
  });

  it("порядок строк меняется стрелками, строку можно скопировать; расширенные функции доступны в панели", async () => {
    const a = def({ id: "1", code: "a", name: "Первая", position: 10 }), b = def({ id: "2", code: "b", name: "Вторая", position: 20, on_dashboard: true });
    const { calls } = mockFetch({ ...routes([a, b]), [`PUT ${A}/wildberries/order`]: undefined });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "Ниже: Первая" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/order"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body))).toEqual({ codes: ["b", "a"] });
    expect(screen.getByText("виджет")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Копировать: Вторая" }));
    expect(await screen.findByLabelText("Название")).toHaveValue("Вторая (копия)");
    expect(screen.getByLabelText(/^Код/)).toHaveValue("b_copy");
    expect(screen.getByLabelText(/^Код/)).toBeEnabled();
    for (const f of ["IF", "ABS", "ROUND", "MIN", "MAX", "COUNTIFS", "SUMIFS"]) expect(screen.getByRole("button", { name: f })).toBeInTheDocument();
  });

  it("флажки графиков и фильтры расчёта: поле, условие, значение с подсказками; уходят на сервер", async () => {
    const { calls } = mockFetch({
      ...routes(),
      [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: [], calcs: [] },
      [`GET ${A}/wildberries/values`]: ["Обувь", "Одежда"],
      [`POST ${A}/wildberries/definitions`]: def({ code: "x" }),
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Обувь");
    await userEvent.type(screen.getByLabelText(/^Код/), "shoes");
    await userEvent.type(screen.getByLabelText("Формула"), "[[quantity]");
    await userEvent.click(screen.getByLabelText("Добавить значение в виджет"));
    await userEvent.click(screen.getByLabelText("Добавить в диаграмму сравнения"));
    await userEvent.click(screen.getByLabelText("Добавить в круговую диаграмму"));
    await userEvent.click(screen.getByRole("button", { name: "+ Добавить фильтр" }));
    await userEvent.selectOptions(screen.getByLabelText("Поле фильтра 1"), "docTypeName");
    expect(within(screen.getByLabelText("Условие фильтра 1")).getAllByRole("option").map((o) => o.textContent)).toEqual(["равно", "не равно", "любое из списка", "больше", "больше или равно", "меньше", "меньше или равно"]);
    await waitFor(() => expect(calls.some((c) => c.url.pathname.endsWith("/values") && c.url.searchParams.get("field") === "docTypeName")).toBe(true));   // подсказки значений
    await waitFor(() => expect(document.querySelectorAll("#fv-0 option")).toHaveLength(2));
    await userEvent.type(screen.getByLabelText("Значение фильтра 1"), "Продажа");
    await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await screen.findByText("Поле «Обувь» сохранено");
    const body = JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/definitions"))!.init?.body));
    expect(body).toMatchObject({ on_dashboard: true, in_combo: true, in_pie: true, in_chart: false, filters: [{ field: "docTypeName", op: "=", value: "Продажа" }] });
    const v = calls.filter((c) => c.method === "POST" && c.url.pathname.endsWith("/validate")).at(-1)!;
    expect(JSON.parse(String(v.init?.body)).filters).toEqual([{ field: "docTypeName", op: "=", value: "Продажа" }]);      // проверка формулы учитывает фильтры
  });

  it("фильтры существующего поля показываются и снимаются; в списке — отметки", async () => {
    mockFetch({ ...routes([def({ filters: [{ field: "docTypeName", op: "in", value: "Продажа; Возврат" }], in_pie: true })]), [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", fields: [], calcs: [] }, [`GET ${A}/wildberries/values`]: [] });
    await openTab();
    expect(await screen.findByText("фильтры: 1")).toBeInTheDocument();
    expect(screen.getByText("круговая")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Продажи" }));
    expect(await screen.findByLabelText("Значение фильтра 1")).toHaveValue("Продажа; Возврат");
    await userEvent.click(screen.getByRole("button", { name: "Убрать фильтр 1" }));
    expect(screen.queryByLabelText("Значение фильтра 1")).toBeNull();
  });

  it("фильтры отчёта: создаются в настройках расчётов, у каждого маркетплейса свои; можно изменить и удалить", async () => {
    let list: unknown[] = [];
    const { calls } = mockFetch({
      ...routes(),
      [`GET ${A}/wildberries/filters`]: () => list,
      [`POST ${A}/wildberries/filters`]: (_u: URL, init?: RequestInit) => { const b = JSON.parse(String(init?.body)); list = [{ id: "f1", report: "wildberries", position: 10, ...b }]; return list[0]; },
      [`PUT ${A}/wildberries/filters/f1`]: (_u: URL, init?: RequestInit) => { const b = JSON.parse(String(init?.body)); list = [{ id: "f1", report: "wildberries", position: 10, ...b }]; return list[0]; },
      [`DELETE ${A}/wildberries/filters/f1`]: () => { list = []; return undefined; },
    });
    await openTab();
    await userEvent.click(await screen.findByRole("button", { name: "+ Фильтр в панель" }));
    await userEvent.type(screen.getByLabelText("Название в панели"), "Категория");
    await userEvent.selectOptions(screen.getByLabelText("Поле данных"), "docTypeName");
    expect(screen.getByLabelText("Тип фильтра")).toHaveValue("select");                           // по умолчанию — список значений
    await userEvent.click(within(screen.getByRole("form", { name: "Фильтр отчёта" })).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Категория")).toHaveClass("rf-wildberries");                    // фиолетовый — Wildberries
    expect(JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/filters"))!.init?.body))).toEqual({ name: "Категория", field: "docTypeName", kind: "select", is_active: true });
    await userEvent.click(screen.getByRole("button", { name: "Изменить фильтр Категория" }));
    await userEvent.clear(screen.getByLabelText("Название в панели")); await userEvent.type(screen.getByLabelText("Название в панели"), "Тип документа");
    await userEvent.click(within(screen.getByRole("form", { name: "Фильтр отчёта" })).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Тип документа")).toBeInTheDocument();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Удалить фильтр Тип документа" }));
    await waitFor(() => expect(screen.queryByText("Тип документа")).toBeNull());
    await userEvent.click(screen.getByRole("tab", { name: "Ozon" }));
    expect(await screen.findByText("Фильтров пока нет.")).toBeInTheDocument();                       // у Ozon свой список
  });
});

describe("проверка расчётов", () => {
  it("замечания целостности показываются администратору над вкладками", async () => {
    mockFetch({ ...routes(), [`GET ${A}/health`]: { ok: false, issues: [{ severity: "warn", report: "ozon", code: "total", message: "Общее поле «Итого» не задано для Ozon — оно не войдёт в итог по этому маркетплейсу" }] }, [`GET ${A}/general`]: [] });
    await openTab();
    expect(await screen.findByText("Проверка расчётов: замечаний 1")).toBeInTheDocument();
    expect(screen.getByText(/Ozon: Общее поле «Итого» не задано для Ozon/)).toBeInTheDocument();
  });

  it("структура отчётов: пропавшее поле из формулы видно, псевдоним добавляется", async () => {
    const drift = { new: [{ id: 1, endpoint: "wb:sales-reports/detailed", field: "newCol", type: "int", first_seen: "2026-12-01T00:00:00Z", last_seen: "2026-12-10T00:00:00Z", seen_count: 50, acknowledged: false }],
      missing: [{ id: 2, endpoint: "wb:sales-reports/detailed", field: "vwNds", type: "float", first_seen: "2026-07-01T00:00:00Z", last_seen: "2026-12-01T00:00:00Z", seen_count: 900, acknowledged: false, used_in: ["wildberries:commission"] }], aliases: [] };
    const { calls } = mockFetch({ ...routes(), [`GET ${A}/health`]: { ok: true, issues: [] }, [`GET ${A}/general`]: [], "GET /api/v1/admin/schema-drift": drift, "POST /api/v1/admin/schema-drift/aliases": { ...drift, aliases: [{ id: 9, marketplace: "wildberries", canonical: "vwNds", alias: "ndsOnCommission" }] } });
    await openTab();
    expect(await screen.findByText(/используется в: wildberries:commission/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Прежнее имя поля"), "vwNds");
    await userEvent.type(screen.getByLabelText("Новое имя поля"), "ndsOnCommission");
    await userEvent.click(screen.getByRole("button", { name: "Добавить псевдоним" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/schema-drift/aliases"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toEqual({ marketplace: "wildberries", canonical: "vwNds", alias: "ndsOnCommission" });
  });
});

describe("вкладка «Общие формулы»", () => {
  const REV = { code: "revenue", name: "Выручка", output_type: "currency", is_active: true, position: 10, display: { ...display(), unit: "₽" }, expressions: { wildberries: "{wb_rev}", ozon: "{oz_rev}" }, versions: { wildberries: 1, ozon: 1 } };
  const G = `${A}/general`;

  it("третья вкладка рядом с Wildberries и Ozon: общее название/отображение и формула на маркетплейс сохраняются одним запросом", async () => {
    const { calls } = mockFetch({ ...routes(), [`GET ${G}`]: [REV], [`PUT ${G}/revenue`]: { ...REV, name: "Выручка всего" } });
    await openTab();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(expect.arrayContaining(["Wildberries", "Ozon", "Общие формулы"]));
    await userEvent.click(screen.getByRole("tab", { name: "Общие формулы" }));
    await userEvent.click(await screen.findByRole("button", { name: "Выручка" }));
    expect((screen.getByLabelText("Формула Ozon") as HTMLTextAreaElement).value).toBe("{oz_rev}");
    expect(calls.some((c) => c.url.pathname.endsWith("/general/definitions"))).toBe(false);        // обычный редактор полей не запрашивается
    await userEvent.clear(screen.getByLabelText("Название"));
    await userEvent.type(screen.getByLabelText("Название"), "Выручка всего");
    await userEvent.click(screen.getByLabelText("Добавить значение в виджет"));
    await userEvent.click(screen.getByRole("button", { name: "Сохранить для всех маркетплейсов" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.pathname.endsWith("/general/revenue"))).toBe(true));
    const body = JSON.parse(String(calls.find((c) => c.method === "PUT")!.init?.body));
    expect(body).toMatchObject({ name: "Выручка всего", on_dashboard: true, expressions: { wildberries: "{wb_rev}", ozon: "{oz_rev}" } });
    expect(await screen.findByText(/Общее поле «Выручка всего» сохранено/)).toBeInTheDocument();
  });

  it("новое поле: без формулы у маркетплейса он в итог не входит; «одна формула для всех» подставляет её обоим", async () => {
    const { calls } = mockFetch({ ...routes(), [`GET ${G}`]: [], [`POST ${G}`]: REV });
    await openTab();
    await userEvent.click(screen.getByRole("tab", { name: "Общие формулы" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Прибыль");
    await userEvent.type(screen.getByLabelText("Код (для ссылок {код})"), "profit");
    await userEvent.type(screen.getByLabelText("Формула Wildberries"), "{{revenue} - {{cogs}");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить для всех маркетплейсов" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/general"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body)).expressions).toEqual({ wildberries: "{revenue} - {cogs}" });   // у Ozon формулы нет — не отправляется
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.click(screen.getByLabelText(/Одна формула для всех маркетплейсов/));
    expect(screen.queryByLabelText("Формула Ozon")).toBeNull();
  });

  it("общая формула строится прямо по полям данных маркетплейсов; совпадение с готовым расчётом маркетплейса даёт предупреждение о дубле", async () => {
    const { calls } = mockFetch({ ...routes([def({ code: "revenue_wb", name: "Выручка WB", expression: "[quantity]" })]), [`GET ${G}`]: [], [`POST ${G}`]: REV });
    await openTab();
    await userEvent.click(screen.getByRole("tab", { name: "Общие формулы" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Общая выручка");
    await userEvent.type(screen.getByLabelText("Код (для ссылок {код})"), "total_revenue");
    await userEvent.click(await screen.findByRole("button", { name: "[delivery_commission.amount]" }));        // поле данных Ozon — без предварительной настройки в его расчётах
    expect((screen.getByLabelText("Формула Ozon") as HTMLTextAreaElement).value).toBe("[delivery_commission.amount]");
    await userEvent.click(screen.getAllByRole("button", { name: "[quantity]" })[0]);
    expect((screen.getByLabelText("Формула Wildberries") as HTMLTextAreaElement).value).toBe("[quantity]");
    expect(screen.getByText(/Такая же формула уже есть в расчётах Wildberries: «Выручка WB»/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Сохранить для всех маркетплейсов" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/general"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body)).expressions).toEqual({ wildberries: "[quantity]", ozon: "[delivery_commission.amount]" });
  });

  it("«Одна формула для всех»: видны поля данных обоих маркетплейсов; служебное поле маркетплейса сохраняется с флагом hidden", async () => {
    const { calls } = mockFetch({ ...routes([def({ code: "wb_rev", name: "Выручка WB", hidden: true })]), [`GET ${G}`]: [], [`POST ${A}/wildberries/definitions`]: def(), [`POST ${A}/wildberries/validate`]: { ok: true, mode: "row", mode_hint: "Построчно", fields: [], calcs: [] } });
    await openTab();
    await userEvent.click(screen.getByRole("tab", { name: "Общие формулы" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.click(screen.getByLabelText(/Одна формула для всех маркетплейсов/));
    expect(await screen.findByRole("button", { name: "[delivery_commission.amount]" })).toBeInTheDocument();     // поле Ozon доступно и при одной формуле
    expect(screen.getByRole("button", { name: "[quantity]" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "{wb_rev}" })).toBeInTheDocument();                                 // служебное поле можно использовать в формуле
    await userEvent.click(screen.getByRole("tab", { name: "Wildberries" }));
    await userEvent.click(await screen.findByRole("button", { name: "+ Новое поле" }));
    await userEvent.type(screen.getByLabelText("Название"), "Служебная");
    await userEvent.type(screen.getByLabelText(/^Код/), "svc");
    await userEvent.type(screen.getByLabelText("Формула"), "[[quantity]");
    await userEvent.click(screen.getByLabelText(/Служебное: не показывать/));
    expect(await screen.findByText(/Формула корректна/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/wildberries/definitions"))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.pathname.endsWith("/wildberries/definitions"))!.init?.body))).toMatchObject({ hidden: true });
  });

  it("в списке строк отчёта общее поле помечено и ведёт на вкладку «Общие формулы»", async () => {
    mockFetch({ ...routes([def({ code: "revenue", name: "Выручка", is_general: true })]), [`GET ${G}`]: [REV] });
    await openTab();
    expect(await screen.findByText(/общее · вкладка «Общие формулы»/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Выручка" }));
    expect(await screen.findByText("Общие строки")).toBeInTheDocument();
  });
});
