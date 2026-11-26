import { formatMoney } from "../utils/format";

export interface BarSeries { id: string; title: string; color: string }
export interface BarValue { series: string; value: string | null; note?: string }
export interface BarGroup { label: string; values: BarValue[] }

const W = 640, H = 260, PAD = { l: 8, r: 8, t: 22, b: 40 };

/** Сокращённая подпись суммы над столбцом: 25 606 → «25,6 тыс.», 1 200 000 → «1,2 млн». */
export function compact(v: number): string {
  const a = Math.abs(v);
  const sign = v < 0 ? "−" : "";
  const f = (x: number) => x.toLocaleString("ru-RU", { maximumFractionDigits: 1 });
  if (a >= 1_000_000) return `${sign}${f(a / 1_000_000)} млн`;
  if (a >= 10_000) return `${sign}${f(a / 1_000)} тыс.`;
  return `${sign}${Math.round(a).toLocaleString("ru-RU")}`;
}

/** Сгруппированные столбцы: группа = показатель, столбец = маркетплейс. Общая шкала; нет данных — пометка, не нулевой столбец. */
export default function GroupedBars({ groups, series, label }: { groups: BarGroup[]; series: BarSeries[]; label: string }) {
  const nums = groups.flatMap((g) => g.values.map((v) => (v.value === null ? null : Number(v.value))));
  const max = Math.max(1, ...nums.filter((n): n is number => n !== null && n > 0));
  const min = Math.min(0, ...nums.filter((n): n is number => n !== null));
  const range = max - min || 1;
  const plotH = H - PAD.t - PAD.b;
  const y = (v: number) => PAD.t + ((max - v) / range) * plotH;
  const y0 = y(0);
  const gw = (W - PAD.l - PAD.r) / groups.length;
  const bw = Math.min(54, (gw * 0.72) / series.length);

  return (
    <svg className="gbars" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} preserveAspectRatio="xMidYMid meet">
      <line x1={PAD.l} x2={W - PAD.r} y1={y0} y2={y0} className="gb-axis" />
      {groups.map((g, gi) => {
        const gx = PAD.l + gi * gw;
        const start = gx + (gw - bw * series.length - 6 * (series.length - 1)) / 2;
        return (
          <g key={g.label}>
            {g.values.map((v, si) => {
              const x = start + si * (bw + 6);
              const s = series.find((x2) => x2.id === v.series)!;
              const n = v.value === null ? null : Number(v.value);
              const title = `${g.label}, ${s.title}: ${n === null ? v.note ?? "нет данных" : formatMoney(v.value)}`;
              if (n === null) {
                return (
                  <g key={v.series}>
                    <title>{title}</title>
                    <rect x={x} y={y0 - 16} width={bw} height={16} className="gb-na" />
                    <text x={x + bw / 2} y={y0 - 4} textAnchor="middle" className="gb-na-text">н/д</text>
                  </g>
                );
              }
              const top = Math.min(y(n), y0), h = Math.max(2, Math.abs(y(n) - y0));
              return (
                <g key={v.series}>
                  <title>{title}</title>
                  <rect x={x} y={top} width={bw} height={h} rx={2} fill={s.color} />
                  <text x={x + bw / 2} y={n >= 0 ? top - 5 : top + h + 12} textAnchor="middle" className="gb-val">{compact(n)}</text>
                </g>
              );
            })}
            <text x={gx + gw / 2} y={H - 14} textAnchor="middle" className="gb-label">{g.label}</text>
          </g>
        );
      })}
    </svg>
  );
}
