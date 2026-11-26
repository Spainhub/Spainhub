import type { CellValue, LineStatus, Me, Metric, MetricKey, MetricStatus, Metrics, Overview, PnlLine, PnlReport } from "../api/types";

export const ORG = "11111111-1111-1111-1111-111111111111";

export const me = (role: "admin" | "member" | "viewer" = "admin", platform = false): Me => ({
  user: { id: "u1", email: "owner@example.com", full_name: null, is_active: true, is_platform_admin: platform },
  memberships: [{ organization_id: ORG, organization_name: "ООО Ромашка", role }],
  csrf_token: "csrf-1",
});

export const cell = (value: string | null, status: LineStatus = "ok", extra: Partial<CellValue> = {}): CellValue => ({
  value, preliminary: null, status, notes: [], contributions: [], ...extra,
});

const line = (id: string, name: string, parent: string | null, level: number, kind: string, values: Record<string, CellValue>, memo = false): PnlLine =>
  ({ id, name, parent, level, kind, memo, note: null, values });

export function report(over: Partial<PnlReport> = {}): PnlReport {
  const P = ["2026-07", "total"];
  const both = (c: CellValue) => Object.fromEntries(P.map((p) => [p, c]));
  return {
    date_from: "2026-07-01", date_to: "2026-07-31", granularity: "month", currency: "RUB", account_id: null,
    settings: { tax_regime: "usn_income", usn_rate: "6", profit_tax_rate: "20", vat_sales_rate: "22", vat_services_rate: "22" },
    quality: { transactions_by_status: { ok: 30, review: 2 }, excluded_pending_amounts: { rebill_logistics_cost: "1006.610000" }, import_issues: 0 },
    coverage: { days_in_range: 31, days_with_data: 11, missing_days: ["2026-07-12"], missing_days_count: 20 },
    periods: P,
    lines: [
      line("revenue", "Выручка", null, 0, "header", {}),
      line("sales_gross", "Продажи (по цене продажи)", "revenue", 1, "imported", both(cell("171774.00"))),
      line("net_revenue", "Чистая выручка", null, 0, "formula", both(cell("171774.00"))),
      line("marketplace_costs", "Затраты маркетплейса", null, 0, "group", both(cell("77000.50"))),
      line("commission", "Комиссия маркетплейса", "marketplace_costs", 1, "imported", both(cell("58880.62", "incomplete", { notes: ["В импорте 3 строк с ошибками"] }))),
      line("acquiring", "Эквайринг", "marketplace_costs", 1, "imported", both(cell("4157.21"))),
      line("cogs", "Себестоимость (COGS)", null, 0, "group", both(cell(null, "blocked", { notes: ["Нет себестоимости для 2 из 87 шт."], preliminary: "1000.00" }))),
      line("gross_profit", "Валовая прибыль", null, 0, "formula", both(cell(null, "blocked", { preliminary: "94000.00", notes: ["Нет данных для расчёта: cogs"] }))),
      line("opex_other", "Прочие операционные расходы", "opex", 1, "manual", both(cell(null, "missing", { notes: ["Нет записей"] }))),
      line("net_profit", "Чистая прибыль", null, 0, "formula", both(cell("-1500.50"))),
    ],
    ...over,
  };
}

/** Простой роутер для подмены fetch: ключ "METHOD /path" → ответ либо функция. */
type Handler = unknown | ((url: URL, init?: RequestInit) => unknown);
export function mockFetch(routes: Record<string, Handler>) {
  const calls: { method: string; url: URL; init?: RequestInit }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({ method, url, init });
    const key = Object.keys(routes).find((k) => k === `${method} ${url.pathname}`) ?? Object.keys(routes).find((k) => `${method} ${url.pathname}`.startsWith(k));
    if (!key) return new Response(JSON.stringify({ detail: `нет мока: ${method} ${url.pathname}` }), { status: 404, headers: { "content-type": "application/json" } });
    let h = routes[key] as Handler;
    if (typeof h === "function") h = (h as (u: URL, i?: RequestInit) => unknown)(url, init);
    h = await h;
    if (h instanceof Response) return h;
    if (h === undefined) return new Response(null, { status: 204 });
    return new Response(JSON.stringify(h), { status: 200, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", fn);
  return { fn, calls };
}

export const jsonError = (status: number, detail: unknown) =>
  new Response(JSON.stringify({ detail }), { status, headers: { "content-type": "application/json" } });


export const metric = (value: string | null, status: MetricStatus = "ok", notes: string[] = [], preliminary: string | null = null): Metric => ({ value, status, notes, preliminary });

const KEYS: MetricKey[] = ["revenue", "logistics", "profit", "returns", "sales_gross", "commission", "commission_pct", "marketplace_costs", "cogs",
  "units_sold", "units_returned", "return_rate_pct", "avg_price", "profit_margin_pct", "payout"];
export const metrics = (over: Partial<Record<MetricKey, Metric>> = {}): Metrics =>
  Object.fromEntries(KEYS.map((k) => [k, over[k] ?? metric("0.00")])) as Metrics;

/** Сводка: WB с полными данными и Ozon без логистики и с заблокированной прибылью. */
export function overview(over: Partial<Overview> = {}): Overview {
  const wb = metrics({ revenue: metric("120000.00"), logistics: metric("12000.00"), profit: metric("30000.00"), units_sold: metric("100"), units_returned: metric("5"),
    return_rate_pct: metric("5.00"), avg_price: metric("1263.16"), commission: metric("40000.00"), commission_pct: metric("33.33"), cogs: metric("50000.00"),
    marketplace_costs: metric("52000.00"), profit_margin_pct: metric("25.00"), sales_gross: metric("125000.00"), returns: metric("5000.00"), payout: metric("80000.00") });
  const oz = metrics({ revenue: metric("3600.00"), logistics: metric(null, "missing", ["В отчёте реализации Ozon нет логистики и услуг (хранение, реклама) — они не учтены"]),
    profit: metric(null, "blocked", ["Нет себестоимости для 2 из 6 шт."], "2260.00"), units_sold: metric("6"), units_returned: metric("1"), return_rate_pct: metric("16.67"),
    avg_price: metric("720.00"), commission: metric("540.00"), commission_pct: metric("11.74"), cogs: metric(null, "blocked", ["Нет себестоимости"], "800.00"),
    sales_gross: metric("4600.00"), returns: metric("1000.00"), marketplace_costs: metric("540.00") });
  const total = metrics({ revenue: metric("123600.00", "ok"), logistics: metric("12000.00", "incomplete", ["Ozon: нет данных"]), profit: metric(null, "blocked", ["Ozon: Нет себестоимости"], "32260.00"),
    units_sold: metric("106"), units_returned: metric("6"), return_rate_pct: metric("5.66"), avg_price: metric("1266.67"), commission: metric("40540.00"), commission_pct: metric("31.00"),
    cogs: metric(null, "blocked", ["Ozon: Нет себестоимости"], "50800.00"), payout: metric(null, "missing", ["Ozon: нет данных"]) });
  const prevWb = metrics({ revenue: metric("100000.00"), logistics: metric("15000.00"), profit: metric("20000.00") });
  const prevTotal = metrics({ revenue: metric("100000.00"), logistics: metric("15000.00"), profit: metric(null, "missing") });
  const pt = (rev: string) => ({ revenue: metric(rev), logistics: metric("1.00"), profit: metric("1.00") });
  return {
    date_from: "2026-07-01", date_to: "2026-07-31", previous_from: "2026-05-31", previous_to: "2026-06-30", granularity: "month", currency: "RUB",
    tax_regime: "usn_income", periods: ["2026-06", "2026-07"], has_any_data: true,
    total: { metrics: total, previous: prevTotal, series: { "2026-06": pt("100000.00"), "2026-07": pt("123600.00") } },
    marketplaces: [
      { marketplace: "wildberries", title: "Wildberries", accounts: 1, has_data: true, metrics: wb, previous: prevWb, series: { "2026-06": pt("100000.00"), "2026-07": pt("120000.00") },
        coverage: { days_in_range: 31, days_with_data: 11, missing_days_count: 20 }, needs_attention: 0 },
      { marketplace: "ozon", title: "Ozon", accounts: 1, has_data: true, metrics: oz, previous: metrics({ revenue: metric(null, "missing", ["Нет импортированных данных за период"]) }),
        series: { "2026-06": { revenue: metric(null, "missing"), logistics: metric(null, "missing"), profit: metric(null, "missing") }, "2026-07": pt("3600.00") },
        coverage: { days_in_range: 31, days_with_data: 3, missing_days_count: 28 }, needs_attention: 2 },
    ],
    ...over,
  };
}
