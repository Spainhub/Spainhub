export type Role = "admin" | "member" | "viewer";

export interface User { id: string; email: string; full_name: string | null; is_active: boolean; is_platform_admin: boolean }
export type Section = "dashboard" | "analytics" | "pnl" | "reconciliation" | "costs" | "expenses";
export type Position = "accountant" | "director" | "financier" | "manager";
export interface Membership { organization_id: string; organization_name: string; role: Role; position?: Position | null; sections?: Section[] | null }
export interface Me { user: User; memberships: Membership[]; csrf_token: string }

export type Marketplace = "wildberries" | "ozon";
export interface SellerAccount { id: string; marketplace: Marketplace; name: string; client_id: string | null; legal_entity?: string | null; token_hint: string | null; status: "active" | "auth_error" | "disconnected"; last_validated_at: string | null; last_sync_at: string | null; created_at: string; ozon_mode?: "premium" | "base" | null; ozon_mode_checked_at?: string | null; last_job?: LastJob | null }
export interface LastJob { id: string; kind: string; status: SyncJob["status"]; mode: string | null; error_code: string | null; error_message: string | null; pages_fetched: number; records_saved: number; started_at: string | null; finished_at: string | null; created_at: string }
export interface SyncJob {
  id: string; seller_account_id: string; kind: string; period_from: string; period_to: string;
  status: "queued" | "running" | "succeeded" | "failed" | "partial" | "cancelled";
  pages_fetched: number; records_fetched: number; records_saved: number; attempts: number;
  mode?: string | null; error_code: string | null; error_message: string | null; scheduled_at: string; started_at: string | null; finished_at: string | null; created_at: string;
}
export interface NormalizationSummary { raw_records: number; normalized: number; by_status: Record<string, number>; by_category: Record<string, number>; needs_attention: number }

export interface ManualEntry { id: number; entry_date: string; category: string; amount: string; currency: string; description: string | null; seller_account_id: string | null; marketplace: string | null; created_at: string; granularity?: "day" | "month"; vat_included?: boolean | null; vat_rate?: string | null; amount_net?: string | null; amount_vat?: string | null }
export interface Cost { id: number; marketplace: Marketplace; nm_id: number; vendor_code: string | null; cost_per_unit: string; currency: string; valid_from: string }
export interface OrgSettings { tax_regime: "usn_income" | "osno"; usn_rate: string; profit_tax_rate: string; vat_sales_rate: string; vat_services_rate: string }
export interface Organization { id: string; name: string; is_active: boolean }
export interface AdminUser { id: string; email: string; full_name: string | null; is_active: boolean; is_platform_admin: boolean; memberships?: { organization_id: string; organization_name: string; role: Role }[] }
export interface OrgMember { user_id: string; email: string; full_name: string | null; role: Role; position?: Position | null; sections?: Section[] | null }

export type CalcOutput = "number" | "integer" | "currency" | "percent";
export type RowStyle = "normal" | "subtotal" | "header" | "memo";
export type NegativeStyle = "red" | "parens" | "plain";
/** Как показывается строка (настраивает администратор); на сам расчёт не влияет. */
export interface CalcDisplay {
  output_type: CalcOutput; row_style: RowStyle; level: number; decimals: number | null; unit: string | null; negative_style: NegativeStyle;
  show_total: boolean; description: string | null; color: string | null; on_dashboard: boolean; in_chart: boolean; in_combo: boolean; combo_line: boolean; in_pie: boolean; in_dynamics: boolean; in_analytics: boolean; hidden: boolean;
}
export type FilterOp = "=" | "<>" | ">" | ">=" | "<" | "<=" | "in";
export interface CalcFilter { field: string; op: FilterOp; value: string }
export interface CalcDef extends CalcDisplay { is_general: boolean; filters: CalcFilter[]; id: string; report: string; code: string; name: string; expression: string; position: number; is_active: boolean; version: number; updated_at: string }
export interface CalcVersion { comment?: string | null; version: number; action: "create" | "update" | "delete"; name: string; expression: string; output_type: CalcOutput; is_active: boolean; display: (Partial<CalcDisplay> & { filters?: CalcFilter[] }) | null; changed_by: string | null; changed_at: string }
export interface CalcFieldInfo { key: string; label: string; type: "number" | "string" | "date"; in_data: boolean; sample: string | null }
export interface CalcValidation { ok: boolean; mode?: "row" | "aggregate"; mode_hint?: string; fields?: string[]; calcs?: string[]; error?: { message: string; pos: number | null }; preview?: { value: string | null; error: string | null } }
export interface CalcRow extends CalcDisplay { code: string; name: string; error: string | null; warning?: string | null; values: Record<string, string | null> }  // warning — итог неполный (маркетплейс без формулы или с ошибкой)
export interface CalcValues { periods: string[]; fields: CalcRow[] }

export interface DashKpi {
  code: string; name: string; output_type: CalcOutput; decimals: number | null; unit: string | null; description: string | null; color: string | null;
  negative_style: NegativeStyle; errors: string[]; total: string | null; previous: string | null;
  by_marketplace: { marketplace: Marketplace; title: string; value: string | null; previous: string | null }[];
  series: Record<string, string | null>; series_by_marketplace: Record<string, Record<string, string | null>>;
}
export interface DashChartField { code: string; name: string; color: string | null; unit: string | null; output_type: CalcOutput; decimals: number | null }
export interface DashStore { id: string; name: string; legal_entity?: string | null; marketplace: Marketplace; title: string; values: Record<string, string | null> }
export type DashSeries = Record<string, string | null>;
/** Ряд по периодам: итог по выборке + срезы по маркетплейсам и по магазинам (для разбивки в диаграммах). */
export interface DashSeriesField { code: string; name: string; color: string | null; unit: string | null; output_type: CalcOutput; decimals: number | null; line?: boolean; series: DashSeries; by_marketplace?: Record<string, DashSeries>; by_store?: Record<string, DashSeries> }
export interface DashCombo { periods: string[]; fields: DashSeriesField[] }
export type DashPieField = { code: string; name: string; color: string | null; unit: string | null; output_type: CalcOutput; decimals: number | null };
export interface DashPie { fields?: DashPieField[]; slices: { code: string; name: string; color: string | null; unit: string | null; output_type: CalcOutput; decimals: number | null; value: string; sub?: string; subColor?: string; extra?: Record<string, string | null> }[]; extras?: DashPieField[] }
export type WidgetKind = "combo" | "pie" | "stores";
/** Блок «Аналитики», собранный суперадмином: data — готовые данные для диаграммы (combo/pie); для stores данные берутся из stores. */
export interface DashWidget { id: string; title: string; kind: WidgetKind; wide: boolean; fields: DashChartField[]; data: DashCombo | DashPie | Record<string, never> }
export type BiKind = "bar" | "columns" | "line" | "pie" | "pivot" | "table" | "kpi" | "abc" | "waterfall" | "xyz" | "abcxyz";
export interface BiConfig { xyz_x?: number; xyz_y?: number; negate?: string[]; rows: string; columns: "measures" | "period"; measures: string[]; granularity: "day" | "week" | "month" | "quarter"; sort?: string | null; top_n: number; other: boolean; totals: boolean; heat: boolean }
export interface BiReportDef { id: string; title: string; kind: BiKind; config: BiConfig; wide: boolean; position: number; is_active: boolean }
/** Готовый отчёт конструктора: table[строка].cells[столбец][показатель]; столбцы — «Итого» либо периоды. */
export interface BiData {
  kind: BiKind; config: BiConfig; rows: string; columns: { key: string; label: string }[]; measures: DashChartField[];
  table: { key: string; label: string; cells: Record<string, Record<string, string | null>> }[]; totals: Record<string, string | null>; hidden_rows: number; marketplaces: string[];
  xyz?: { rows: Record<string, { mean: string; cv: string | null; cls: "X" | "Y" | "Z" | "-"; series: string[]; abc?: "A" | "B" | "C" | "-"; share?: string | null }>; counts: Record<"X" | "Y" | "Z" | "-", number>; periods: string[]; enough: boolean; limits: [number, number] };
  matrix?: Record<string, { count: number; amount: string }>; abc_measure?: { code: string; name: string; color: string | null; unit: string | null; output_type: "currency" | "number" | "percent" | "integer"; decimals: number | null };
  abc?: { rows: Record<string, { share: string; cum: string; cls: "A" | "B" | "C" }>; counts: Record<"A" | "B" | "C", number>; positive_total: string };
}
export interface Dashboard {
  date_from: string; date_to: string; previous_from: string; previous_to: string; granularity: "total" | "day" | "week" | "month" | "quarter"; periods: string[];
  has_formulas: boolean; has_data: boolean; account_id?: string | null; kpis: DashKpi[]; chart_fields: DashChartField[]; stores: DashStore[];
  combo: DashCombo | null; dynamics?: DashCombo | null; pie: DashPie | null;
  widgets?: DashWidget[];
  structure?: (DashChartField & { total: string | null; previous: string | null })[];
}

export type ReportFilterKind = "select" | "text";
export interface ReportFilterDef { id: string; report: Marketplace; report_title: string; name: string; field: string; kind?: ReportFilterKind; position: number }
export interface ReportFilterAdmin { id: string; report: Marketplace; name: string; field: string; kind?: ReportFilterKind; position: number; is_active: boolean }

export interface LogUpload {
  id: string; organization_id: string; organization_name: string; account_id: string; account_name: string; marketplace: Marketplace; kind: string; status: SyncJob["status"];
  mode: string | null; period_from: string; period_to: string; pages_fetched: number; records_fetched: number; records_saved: number; attempts: number;
  error_code: string | null; error_message: string | null; created_at: string; started_at: string | null; finished_at: string | null;
}
export interface LogUploads { total: number; summary: Record<string, number>; items: LogUpload[] }
export type UserActivity = "online" | "today" | "inactive" | "never" | "disabled";
export interface LogUser {
  id: string; email: string; full_name: string | null; is_active: boolean; is_platform_admin: boolean; memberships: { organization_name: string; role: Role }[];
  status: UserActivity; last_login_at: string | null; last_seen_at: string | null; active_sessions: number; failed_logins_24h: number; created_at: string;
}
export interface LogEvent { id: string; created_at: string; action: string; actor_email: string | null; organization_name: string | null; ip: string | null; details: Record<string, unknown> }
export interface LogEvents { total: number; items: LogEvent[] }
