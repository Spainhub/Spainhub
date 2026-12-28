import { useState } from "react";
import { api } from "../api/client";
import { Modal, Spinner, ErrorState } from "./ui";
import { useAsync } from "../hooks";

interface Leaf { index: number; label: string; value: string | null; rows: number }
interface Head { name: string; expression: string; leaves: Leaf[] }
interface Row { date: string; source: string; source_id: string | null; value: string | null; fields: Record<string, string | null> }
interface Page { total_rows: number; total_value: string; columns: string[]; rows: Row[]; offset: number }
export interface TraceQuery { org: string; marketplace: string; code: string; period: string; from: string; to: string; gran: string; accountIds?: string; filters?: string }

const num = (v: string | null | undefined) => (v == null ? "—" : Number(v).toLocaleString("ru-RU", { maximumFractionDigits: 2 }));

function Rows({ q, leaf }: { q: TraceQuery; leaf: number }) {
  const [offset, setOffset] = useState(0);
  const p = useAsync(() => api.get<Page>(`/orgs/${q.org}/reports/calculations/trace`, params(q, { leaf, limit: 50, offset })), [q.code, q.period, leaf, offset]);
  if (p.loading && !p.data) return <Spinner />;
  if (p.error || !p.data) return <ErrorState message="Не удалось загрузить строки" onRetry={p.reload} />;
  const d = p.data;
  return (
    <>
      <p className="muted small">Строк: {d.total_rows} · сумма {num(d.total_value)}</p>
      <div className="table-wrap trace-rows"><table className="plain">
        <thead><tr><th>Дата</th><th>Источник</th><th>№ строки</th>{d.columns.map((c) => <th key={c}>{c}</th>)}<th className="num">Значение</th></tr></thead>
        <tbody>{d.rows.map((r, i) => <tr key={i}><td className="nowrap">{r.date}</td><td>{r.source === "accrual" ? "Начисление" : "Отчёт"}</td><td>{r.source_id ?? "—"}</td>{d.columns.map((c) => <td key={c}>{r.fields[c] ?? "—"}</td>)}<td className="num">{num(r.value)}</td></tr>)}</tbody>
      </table></div>
      {d.total_rows > 50 && (
        <div className="recon-pager">
          <button type="button" className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>← Назад</button>
          <span className="muted small">{offset + 1}–{Math.min(d.total_rows, offset + 50)} из {d.total_rows}</span>
          <button type="button" className="btn" disabled={offset + 50 >= d.total_rows} onClick={() => setOffset(offset + 50)}>Вперёд →</button>
        </div>
      )}
    </>
  );
}

function params(q: TraceQuery, extra: Record<string, string | number | undefined> = {}) {
  return { marketplace: q.marketplace, code: q.code, period: q.period, date_from: q.from, date_to: q.to, granularity: q.gran, account_ids: q.accountIds, filters: q.filters, ...extra };
}

/** Расшифровка ячейки: слагаемые формулы → строки данных, из которых сложено значение. */
export default function TraceModal({ q, onClose }: { q: TraceQuery; onClose: () => void }) {
  const head = useAsync(() => api.get<Head>(`/orgs/${q.org}/reports/calculations/trace`, params(q)), [q.code, q.period]);
  const [leaf, setLeaf] = useState<number | null>(null);
  const sel = leaf ?? (head.data?.leaves.length === 1 ? 0 : null);
  return (
    <Modal title={`${head.data?.name ?? "Расшифровка"} · ${q.period === "total" ? "Итого" : q.period}`} onClose={onClose} wide>
      {head.loading && !head.data && <Spinner />}
      {head.error && <ErrorState message="Не удалось загрузить расшифровку" onRetry={head.reload} />}
      {head.data && (
        <>
          <p className="muted small">Формула: <code>{head.data.expression}</code></p>
          {head.data.leaves.length > 1 && (
            <ul className="trace-leaves">{head.data.leaves.map((l) => (
              <li key={l.index}><button type="button" className={`link-btn${sel === l.index ? " active" : ""}`} aria-pressed={sel === l.index} onClick={() => setLeaf(l.index)}>{l.label}</button> <span className="muted small">{num(l.value)} · строк: {l.rows}</span></li>
            ))}</ul>
          )}
          {head.data.leaves.length === 0 && <p className="muted small">В значении нет строк данных (константа или пустой период).</p>}
          {sel !== null && <Rows q={q} leaf={sel} />}
        </>
      )}
    </Modal>
  );
}
