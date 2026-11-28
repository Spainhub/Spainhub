import type { CSSProperties } from "react";
import type { CalcValues } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { periodLabel } from "../utils/format";

/** Таблица отчёта целиком из расчётных полей: период — в шапке (колонки), показатели — в строках.
 *  Первый столбец закреплён при горизонтальной прокрутке, шапка — при вертикальной. Ничего встроенного: состав строк,
 *  порядок, отступы, стиль, знаки и единицы задаёт администратор во вкладке «Расчёты». */
export default function ReportTable({ data, label }: { data: CalcValues; label: string }) {
  const cols = [...data.periods, "total"];
  return (
    <div className="table-wrap rep-wrap" role="region" aria-label={label} tabIndex={0}>
      <table className="rep">
        <thead>
          <tr>
            <th className="sticky-col" scope="col">Показатель</th>
            {cols.map((c) => <th key={c} scope="col" className="num">{c === "total" ? "Итого" : periodLabel(c)}</th>)}
          </tr>
        </thead>
        <tbody>
          {data.fields.map((f) => {
            const header = f.row_style === "header";
            return (
              <tr key={f.code} data-line={f.code} className={`rep-${f.row_style}`}>
                <th scope="row" className="sticky-col" style={{ "--lvl": f.level } as CSSProperties} title={f.description ?? undefined}>
                  {f.name}
                </th>
                {header ? <td colSpan={cols.length} />
                  : f.error ? <td colSpan={cols.length} className="rep-error" title={f.error}>Формула не вычислена: {f.error}</td>
                  : cols.map((c) => {
                    if (c === "total" && !f.show_total) return <td key={c} className="num muted">—</td>;
                    const v = f.values[c];
                    if (v === null || v === undefined) return <td key={c} className="num"><span className="cell-missing">нет данных</span></td>;
                    const { text, negative } = formatCell(v, f);
                    return <td key={c} className={`num ${negative ? "neg" : ""}`}>{text}</td>;
                  })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
