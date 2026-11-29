import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { jsonError, me, mockFetch, ORG } from "../../test/fixtures";
import { renderApp } from "../../test/render";

const B = `/api/v1/orgs/${ORG}`;
const cats = [{ category: "opex_other", name: "Прочие операционные расходы" }, { category: "opex_salaries", name: "Зарплаты и подрядчики" }];
const base = (role: "admin" | "viewer" = "admin", extra = {}) => ({
  "GET /api/v1/auth/me": me(role),
  [`GET ${B}/manual-categories`]: cats,
  [`GET ${B}/seller-accounts`]: [],
  [`GET ${B}/manual-entries`]: [],
  [`GET ${B}/costs`]: [],
  ...extra,
});

describe("расходы и корректировки", () => {
  it("пустое состояние и подсказка про подтверждение нулём", async () => {
    mockFetch(base());
    renderApp("/expenses");
    expect(await screen.findByText("Записей пока нет")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "+ Добавить запись" }).length).toBeGreaterThan(0);
    expect(screen.getByText(/подтверждает, что расходов по статье нет/)).toBeInTheDocument();
  });

  it("добавление записи: запятая в сумме превращается в точку, ошибки сервера видны", async () => {
    let fail = true;
    const { calls } = mockFetch(base("admin", { [`POST ${B}/manual-entries`]: () => (fail ? jsonError(422, "Неизвестная категория: x") : { id: 1 }) }));
    renderApp("/expenses");
    await userEvent.click((await screen.findAllByRole("button", { name: "+ Добавить запись" }))[0]);
    await screen.findByRole("option", { name: "Зарплаты и подрядчики" });
    await userEvent.selectOptions(screen.getByLabelText("Статья"), "opex_salaries");
    await userEvent.type(screen.getByLabelText("Сумма, ₽"), "1500,5");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent("Неизвестная категория");
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(2));
    expect(JSON.parse(String(calls.filter((c) => c.method === "POST")[1].init?.body))).toMatchObject({ category: "opex_salaries", amount: "1500.5" });
  });

  it("ссылка из мастера настройки открывает вкладку себестоимости", async () => {
    mockFetch(base());
    renderApp("/expenses?tab=costs");
    expect(await screen.findByText("Загрузка себестоимости через Excel")).toBeInTheDocument();
  });

  it("читатель видит список, но не форму", async () => {
    mockFetch(base("viewer", { [`GET ${B}/manual-entries`]: [{ id: 1, entry_date: "2026-07-03", category: "opex_salaries", amount: "1500.500000", currency: "RUB", description: "ФОТ", seller_account_id: null, marketplace: null, created_at: "2026-07-03T00:00:00Z" }] }));
    renderApp("/expenses");
    expect(await screen.findByText("ФОТ")).toBeInTheDocument();
    expect(screen.getByText("1 500,50 RUB")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Запись о расходе" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Удалить" })).toBeNull();
  });

  it("себестоимость: ошибки файла показываются построчно", async () => {
    mockFetch(base("admin", { [`POST ${B}/costs/import`]: () => jsonError(422, { message: "Файл не загружен: исправьте ошибки", errors: [{ row: 3, field: "nmId", error: "Нужен числовой nmId" }, { row: 4, field: "costPerUnit", error: "Нужно число от 0" }] }) }));
    renderApp("/expenses");
    await userEvent.click(await screen.findByRole("tab", { name: "Себестоимость товаров" }));
    await screen.findByText("Загрузка себестоимости через Excel");
    expect(screen.queryByText("Себестоимость не задана")).toBeNull();                      // пустого блока под загрузкой нет
    expect(screen.getByText("Файл не выбран")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Загрузить файл" })).toBeDisabled();           // пока файл не выбран
    const file = new File(["x"], "c.xlsx", { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
    await userEvent.upload(screen.getByLabelText("Файл с себестоимостью"), file);
    expect(screen.getByText("c.xlsx")).toBeInTheDocument();                                  // имя выбранного файла
    await userEvent.click(screen.getByRole("button", { name: "Загрузить файл" }));
    expect(await screen.findByText("Файл не загружен: исправьте ошибки")).toBeInTheDocument();
    expect(screen.getByText("Строка 3, nmId: Нужен числовой nmId")).toBeInTheDocument();
    expect(screen.getByText("Строка 4, costPerUnit: Нужно число от 0")).toBeInTheDocument();
  });

  it("успешная загрузка себестоимости", async () => {
    mockFetch(base("admin", { [`POST ${B}/costs/import`]: { imported: 32, skipped_blank: 1 } }));
    renderApp("/expenses");
    await userEvent.click(await screen.findByRole("tab", { name: "Себестоимость товаров" }));
    await userEvent.upload(await screen.findByLabelText("Файл с себестоимостью"), new File(["x"], "c.xlsx"));
    await userEvent.click(screen.getByRole("button", { name: "Загрузить файл" }));
    expect(await screen.findByText("Загружено строк: 32. Пропущено без цены: 1.")).toBeInTheDocument();
  });

  const ACC = [{ id: "a1", marketplace: "wildberries", name: "WB основной", token_hint: "1", status: "active", last_validated_at: null, last_sync_at: null, created_at: "x" },
    { id: "a2", marketplace: "ozon", name: "Ozon магазин", client_id: "1", token_hint: "2", status: "active", last_validated_at: null, last_sync_at: null, created_at: "x" }];

  it("форма расхода: магазин из списка, период за день или за месяц; при УСН НДС не спрашивается", async () => {
    const { calls } = mockFetch(base("admin", { [`GET ${B}/seller-accounts`]: ACC, [`GET ${B}/settings`]: { tax_regime: "usn_income", usn_rate: "6", profit_tax_rate: "20", vat_sales_rate: "22", vat_services_rate: "22" }, [`POST ${B}/manual-entries`]: { id: 1 } }));
    renderApp("/expenses");
    await userEvent.click((await screen.findAllByRole("button", { name: "+ Добавить запись" }))[0]);
    const store = await screen.findByLabelText("Магазин");
    expect(within(store).getAllByRole("option").map((o) => o.textContent)).toEqual(["WB основной · Wildberries", "Ozon магазин · Ozon", "Вся организация (общий расход)"]);
    expect((store as HTMLSelectElement).value).toBe("a1");                                    // по умолчанию — первый магазин
    expect(screen.getByLabelText("Дата")).toHaveAttribute("type", "date");
    await userEvent.click(screen.getByRole("radio", { name: "За месяц" }));
    expect(screen.getByLabelText("Месяц")).toHaveAttribute("type", "month");
    expect(screen.getByText(/УСН — НДС не применяется/)).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Сумма с НДС" })).toBeNull();
    await userEvent.selectOptions(store, "a2");
    await userEvent.type(screen.getByLabelText("Сумма, ₽"), "1000");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const body = JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body));
    expect(body).toMatchObject({ granularity: "month", seller_account_id: "a2", amount: "1000", vat_included: null });
    expect(body.entry_date).toMatch(/^\d{4}-\d{2}-01$/);                                       // месяц → первое число
  });

  it("при ОСНО: выбор «с НДС / без НДС» со ставкой из учётной политики, значение уходит на сервер", async () => {
    const { calls } = mockFetch(base("admin", { [`GET ${B}/seller-accounts`]: ACC, [`GET ${B}/settings`]: { tax_regime: "osno", usn_rate: "6", profit_tax_rate: "20", vat_sales_rate: "22", vat_services_rate: "20", updated_at: null }, [`POST ${B}/manual-entries`]: { id: 1 } }));
    renderApp("/expenses");
    await userEvent.click((await screen.findAllByRole("button", { name: "+ Добавить запись" }))[0]);
    expect(await screen.findByText(/НДС \(20%, ОСНО\)/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Сумма без НДС" })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: "Сумма с НДС" }));
    await userEvent.type(screen.getByLabelText("Сумма, ₽"), "1200");
    await userEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toMatchObject({ granularity: "day", vat_included: true });
  });

  it("список: месячные записи с подписью периода, магазин и разбивка НДС", async () => {
    mockFetch(base("viewer", { [`GET ${B}/seller-accounts`]: ACC, [`GET ${B}/manual-entries`]: [
      { id: 1, entry_date: "2026-07-01", granularity: "month", category: "opex_salaries", amount: "1200.000000", currency: "RUB", description: "ФОТ", seller_account_id: "a1", marketplace: "wildberries", created_at: "x", vat_included: true, vat_rate: "20", amount_net: "1000", amount_vat: "200.000000" },
    ] }));
    renderApp("/expenses");
    expect(await screen.findByText("июл 2026")).toBeInTheDocument();
    expect(screen.getByText("WB основной")).toBeInTheDocument();
    expect(screen.getByText(/с НДС · НДС 200,00/)).toBeInTheDocument();
  });
});
