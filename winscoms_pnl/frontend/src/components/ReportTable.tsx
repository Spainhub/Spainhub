import { useMemo, useState, type CSSProperties } from "react";
import type { CalcValues } from "../api/types";
import { formatCell } from "../utils/calcFormat";
import { periodLabel } from "../utils/format";
import { delta } from "../utils/delta";

/** Таблица отчёта целиком из расчётных полей: период — в шапке (колонки), показатели — в строках.
 *  Первый столбец закреплён при горизонтальной прокрутке, шапка — при вертикальной. Ничего встроенного: состав строк,
 *  порядок, отступы, стиль, знаки и единицы задаёт администратор во вкладке «Расчёты». */
export default function ReportTable({ data, label }: { data: CalcValues; label: string }) {
  const cols = useMemo(() => [...data.periods.filter((p) => data.fields.some((f) => f.row_style !== "header" && !f.error && f.values[p] != null && Number(f.values[p]) !== 0)), "total"], [data]);   // колонки без значений (пустые периоды) не показываем
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const [deltas, setDeltas] = useState(() => { try { return localStorage.getItem("winscoms.pnl-deltas") !== "off"; } catch { return true; } });
  const switchDeltas = (v: boolean) => { setDeltas(v); try { localStorage.setItem("winscoms.pnl-deltas", v ? "on" : "off"); } catch { /* не критично */ } };
  /** Группа = строка и идущие за ней строки с большим уровнем; заголовок раздела (header) охватывает строки до следующего заголовка. */
  const ends = useMemo(() => {
    const out = new Map<string, number>();                        // код строки-родителя → индекс последней строки группы
    const fs = data.fields;
    fs.forEach((f, i) => {
      let j = i;
      if (fs[i + 1] && fs[i + 1].level > f.level) { while (fs[j + 1] && fs[j + 1].level > f.level) j++; }
      else if (f.row_style === "header") { while (fs[j + 1] && fs[j + 1].row_style !== "header") j++; }
      if (j > i) out.set(f.code, j);
    });
    return out;
  }, [data.fields]);
  const hidden = useMemo(() => {
    const h = new Set<number>();
    data.fields.forEach((f, i) => { const e = ends.get(f.code); if (e !== undefined && folded.has(f.code)) for (let k = i + 1; k <= e; k++) h.add(k); });
    return h;
  }, [data.fields, ends, folded]);
  const toggle = (code: string) => setFolded((s) => { const n = new Set(s); if (n.has(code)) n.delete(code); else n.add(code); return n; });
  return (
    <>
    <div className="rep-tools">
      <label className="check rep-delta-switch"><input type="checkbox" checked={deltas} onChange={(e) => switchDeltas(e.target.checked)} /> Изменение к предыдущему периоду</label>
      {ends.size > 0 && <>
        <button type="button" className="btn" onClick={() => setFolded(new Set(ends.keys()))}>Свернуть все группы</button>
        <button type="button" className="btn" onClick={() => setFolded(new Set())} disabled={folded.size === 0}>Развернуть все</button>
      </>}
    </div>
    <div className="table-wrap rep-wrap" role="region" aria-label={label} tabIndex={0}>
      <table className="rep">
        <thead>
          <tr>
            <th className="sticky-col" scope="col">Показатель</th>
            {cols.map((c) => <th key={c} scope="col" className="num">{c === "total" ? "Итого" : periodLabel(c)}</th>)}
          </tr>
        </thead>
        <tbody>
          {data.fields.map((f, i) => {
            if (hidden.has(i)) return null;
            const header = f.row_style === "header";
            const group = ends.has(f.code), open = !folded.has(f.code);
            return (
              <tr key={f.code} data-line={f.code} className={`rep-${f.row_style}`}>
                <th scope="row" className="sticky-col" style={{ "--lvl": f.level } as CSSProperties} title={f.description ?? undefined}>
                  {group
                    ? <button type="button" className="fold" aria-expanded={open} aria-label={`${open ? "Свернуть" : "Развернуть"}: ${f.name}`} onClick={() => toggle(f.code)}>{open ? "▾" : "▸"}</button>
                    : <span className="fold-gap" aria-hidden="true" />}
                  {f.name}{f.warning && <span className="warn-mark" role="img" aria-label={f.warning} title={f.warning}> ⚠</span>}
                </th>
                {header ? <td colSpan={cols.length} />
                  : f.error ? <td colSpan={cols.length} className="rep-error" title={f.error}>Формула не вычислена: {f.error}</td>
                  : cols.map((c) => {
                    if (c === "total" && !f.show_total) return <td key={c} className="num muted">—</td>;
                    const v = f.values[c];
                    if (v === null || v === undefined) return <td key={c} className="num muted">—</td>;
                    const { text, negative } = formatCell(v, f);
                    const prevCol = c === "total" ? undefined : cols[cols.indexOf(c) - 1];
                    const d = deltas && prevCol && prevCol !== "total" ? delta(Number(v), f.values[prevCol] == null ? null : Number(f.values[prevCol]), f.output_type === "percent") : null;
                    return <td key={c} className={`num ${negative ? "neg" : ""}`}>{text}{d && <span className={`delta ${d.dir}`} title="Изменение к предыдущему периоду">{d.text}</span>}</td>;
                  })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
    </>
  );
}
