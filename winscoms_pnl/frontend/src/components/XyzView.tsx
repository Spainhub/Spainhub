import { formatCell } from "../utils/calcFormat";
import type { BiData } from "../api/types";

const fmt = (v: string | null | undefined, d = 1) => (v == null ? "—" : Number(v).toLocaleString("ru-RU", { minimumFractionDigits: d, maximumFractionDigits: d }));

function Spark({ series }: { series: string[] }) {
  const v = series.map(Number), hi = Math.max(...v, 1), W = 84, H = 22, step = v.length > 1 ? W / (v.length - 1) : 0;
  return <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} aria-hidden="true"><polyline fill="none" stroke="#4f7cff" strokeWidth="1.6" points={v.map((x, i) => `${(i * step).toFixed(1)},${(H - 2 - (x / hi) * (H - 4)).toFixed(1)}`).join(" ")} /></svg>;
}

const BADGE: Record<string, string> = { X: "badge-ok", Y: "badge-warn", Z: "badge-error", A: "badge-ok", B: "badge-warn", C: "" };

/** XYZ (стабильность спроса) и ABC-XYZ (матрица 3×3 + список). Классы считает сервер; здесь только показ. */
export default function XyzView({ d, title, dimTitle }: { d: BiData; title: string; dimTitle: string }) {
  const z = d.xyz!, m = d.measures[0], both = !!d.matrix && !!d.abc_measure;
  const rows = d.table.filter((r) => z.rows[r.key]);
  return (
    <>
      {!z.enough && <p className="muted small bi-note">Для XYZ нужно минимум 3 периода — расширьте даты или выберите более мелкую детализацию. Классы не присвоены.</p>}
      <p className="muted small bi-note">Вариация спроса «{m.name}» по периодам ({z.periods.length}): X — до {z.limits[0]} % (стабильный), Y — до {z.limits[1]} %, Z — выше (нерегулярный). Периоды без продаж считаются нулями. Сейчас: X — {z.counts.X}, Y — {z.counts.Y}, Z — {z.counts.Z}{z.counts["-"] ? `, без класса — ${z.counts["-"]}` : ""}.</p>
      {both && (
        <div className="table-wrap" data-nosort><table className="plain bi-matrix" aria-label={`${title}: матрица ABC-XYZ`}>
          <thead><tr><th>ABC \ XYZ</th>{["X", "Y", "Z"].map((j) => <th key={j} className="num">{j}</th>)}</tr></thead>
          <tbody>{["A", "B", "C"].map((i) => (
            <tr key={i}><th scope="row">{i}</th>{["X", "Y", "Z"].map((j) => { const c = d.matrix![i + j]; return (
              <td key={j} className="num" data-cell={i + j}><b>{c.count}</b>{c.count > 0 && <span className="muted small"> · {formatCell(c.amount, { ...d.abc_measure!, negative_style: "plain" }).text}</span>}</td>); })}</tr>))}</tbody>
        </table></div>
      )}
      <div className="table-wrap"><table className="plain bi-table" aria-label={title}>
        <thead><tr><th>{dimTitle}</th><th className="num">Среднее за период</th><th className="num">Вариация, %</th>{both && <th>ABC</th>}<th>XYZ</th><th>Динамика</th></tr></thead>
        <tbody>{rows.map((r) => { const x = z.rows[r.key]; return (
          <tr key={r.key}><td>{r.label}</td><td className="num">{fmt(x.mean, 2)}</td><td className="num">{fmt(x.cv)}</td>
            {both && <td><span className={`badge ${BADGE[x.abc ?? "C"]}`}>{x.abc}</span></td>}
            <td><span className={`badge ${BADGE[x.cls] ?? ""}`}>{x.cls === "-" ? "—" : x.cls}</span></td><td data-sort-skip><Spark series={x.series} /></td></tr>); })}</tbody>
      </table></div>
    </>
  );
}
