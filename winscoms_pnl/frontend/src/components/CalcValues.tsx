import { api } from "../api/client";
import type { CalcOutput, CalcValues } from "../api/types";
import { useAsync } from "../hooks";
import { formatMoney, formatPercent, periodLabel } from "../utils/format";
import { Card, ErrorState, Spinner } from "./ui";

export function formatCalc(v: string | null | undefined, t: CalcOutput): string {
  if (v === null || v === undefined) return "—";
  if (t === "percent") return formatPercent(v);
  if (t === "integer") return formatMoney(v, { decimals: 0 });
  return t === "currency" ? `${formatMoney(v)} ₽` : formatMoney(v);
}

/** Значения расчётных полей, заданных администратором («Администрирование → Расчёты»), по периодам выбранного маркетплейса. */
export default function CalcValuesCard({ orgId, marketplace, from, to, granularity, accountId, title = "Расчётные показатели", quiet = false }: {
  title?: string; quiet?: boolean; orgId: string; marketplace: string; from: string; to: string; granularity: "total" | "month" | "day"; accountId?: string;
}) {
  const q = useAsync(() => api.get<CalcValues>(`/orgs/${orgId}/reports/calculations`, {
    marketplace, date_from: from, date_to: to, granularity, account_id: accountId || undefined,
  }), [orgId, marketplace, from, to, granularity, accountId]);
  if (quiet && (q.error || (q.loading && !q.data))) return null;            // второстепенный блок на дашборде: сбой не должен шуметь
  if (q.loading && !q.data) return <Card title={title}><Spinner /></Card>;
  if (q.error) return <Card title={title}><ErrorState message={q.error} onRetry={q.reload} /></Card>;
  if (!q.data || q.data.fields.length === 0) return null;                        // админ не задавал расчётов — блок не показываем
  const cols = [...q.data.periods, "total"];
  return (
    <Card title={title} className="calc-card">
      <div className="table-wrap">
        <table className="plain" aria-label="Расчётные показатели">
          <thead><tr><th>Показатель</th>{cols.map((c) => <th key={c} className="num">{c === "total" ? "Итого" : periodLabel(c)}</th>)}</tr></thead>
          <tbody>
            {q.data.fields.map((f) => (
              <tr key={f.code} data-calc={f.code}>
                <th scope="row" title={f.code}>{f.name}</th>
                {f.error
                  ? <td colSpan={cols.length} className="warn-text small" title={f.error}>Формула не вычислена: {f.error}</td>
                  : cols.map((c) => <td key={c} className="num">{f.values[c] == null ? <span className="cell-missing">нет данных</span> : formatCalc(f.values[c], f.output_type)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">Значения считаются по формулам, которые администратор задал для отчёта.</p>
    </Card>
  );
}
