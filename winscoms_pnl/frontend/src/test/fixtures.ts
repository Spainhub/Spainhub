import { vi } from "vitest";
import type { CalcDisplay, CalcRow, CalcValues, Dashboard, DashKpi, Me } from "../api/types";

export const ORG = "11111111-1111-1111-1111-111111111111";

export const me = (role: "admin" | "member" | "viewer" = "admin", platform = false): Me => ({
  user: { id: "u1", email: "owner@example.com", full_name: null, is_active: true, is_platform_admin: platform },
  memberships: [{ organization_id: ORG, organization_name: "ООО Ромашка", role }],
  csrf_token: "csrf-1",
});

export const display = (over: Partial<CalcDisplay> = {}): CalcDisplay => ({
  output_type: "number", row_style: "normal", level: 0, decimals: null, unit: null, negative_style: "red", show_total: true,
  description: null, color: null, on_dashboard: false, in_chart: false, in_combo: false, combo_line: false, in_pie: false, in_dynamics: false, in_analytics: false, hidden: false, ...over,
});

export const row = (code: string, name: string, values: Record<string, string | null>, over: Partial<CalcDisplay> & { error?: string | null } = {}): CalcRow => {
  const { error = null, ...d } = over;
  return { code, name, error, values, ...display(d) };
};

export const calcValues = (periods: string[], fields: CalcRow[]): CalcValues => ({ periods, fields });

export const kpi = (over: Partial<DashKpi> & { code: string; name: string }): DashKpi => ({
  output_type: "currency", decimals: null, unit: null, description: null, color: null, negative_style: "red", errors: [], total: null, previous: null,
  by_marketplace: [], series: {}, series_by_marketplace: {}, ...over,
});

const dashboardBase = (over: Partial<Dashboard> = {}): Dashboard => ({
  date_from: "2026-07-01", date_to: "2026-07-31", previous_from: "2026-05-31", previous_to: "2026-06-30", granularity: "month", periods: ["2026-06", "2026-07"],
  has_formulas: true, has_data: true, combo: null, pie: null,
  kpis: [
    kpi({ code: "revenue", name: "Выручка", total: "123600.00", previous: "100000.00", description: "Продажи без возвратов",
      by_marketplace: [{ marketplace: "wildberries", title: "Wildberries", value: "120000.00", previous: "95000.00" }, { marketplace: "ozon", title: "Ozon", value: "3600.00", previous: "5000.00" }],
      series: { "2026-06": "100000.00", "2026-07": "123600.00" },
      series_by_marketplace: { wildberries: { "2026-06": "95000.00", "2026-07": "120000.00" }, ozon: { "2026-06": "5000.00", "2026-07": "3600.00" } } }),
    kpi({ code: "margin", name: "Маржа", output_type: "percent", total: null, by_marketplace: [{ marketplace: "wildberries", title: "Wildberries", value: "25.00", previous: null }, { marketplace: "ozon", title: "Ozon", value: "10.00", previous: null }] }),
  ],
  chart_fields: [
    { code: "revenue", name: "Выручка", color: "#336699", unit: null, output_type: "currency", decimals: null },
    { code: "costs", name: "Расходы", color: null, unit: null, output_type: "currency", decimals: null },
  ],
  stores: [
    { id: "s1", name: "WB основной", marketplace: "wildberries", title: "Wildberries", values: { revenue: "100000.00", costs: "30000.00" } },
    { id: "s2", name: "WB второй", marketplace: "wildberries", title: "Wildberries", values: { revenue: "20000.00", costs: "5000.00" } },
    { id: "s3", name: "Ozon магазин", marketplace: "ozon", title: "Ozon", values: { revenue: "3600.00", costs: null } },
  ],
  ...over,
});

/** Дашборд; «Динамика» по умолчанию строится из виджетов без процентов (как поля с отметкой «Динамика»), по маркетплейсам и магазинам. */
export const dashboard = (over: Partial<Dashboard> = {}): Dashboard => {
  const d = dashboardBase(over);
  if (over.dynamics !== undefined) return d;
  const fields = d.kpis.filter((k) => k.output_type !== "percent").map((k) => ({
    code: k.code, name: k.name, color: k.color, unit: k.unit, output_type: k.output_type, decimals: k.decimals, series: k.series,
    by_marketplace: k.series_by_marketplace,
    by_store: Object.fromEntries(d.stores.filter((st) => st.values[k.code] != null).map((st) => [st.id, { [d.periods[d.periods.length - 1]]: st.values[k.code] ?? null }])),
  }));
  return { ...d, dynamics: fields.length ? { periods: d.periods, fields } : null };
};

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
