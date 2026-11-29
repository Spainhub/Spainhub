import { useEffect, useMemo, useRef, useState } from "react";
import { addDays, formatDate, isoDate } from "../utils/format";

const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const pad = (n: number) => String(n).padStart(2, "0");
const firstOf = (iso: string) => `${iso.slice(0, 7)}-01`;
const shiftMonth = (iso: string, n: number) => { const [y, m] = iso.split("-").map(Number); const d = new Date(Date.UTC(y, m - 1 + n, 1)); return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-01`; };

/** Сетка месяца: недели с понедельника; пустые ячейки до 1-го числа. */
function grid(first: string): (string | null)[] {
  const [y, m] = first.split("-").map(Number);
  const offset = (new Date(Date.UTC(y, m - 1, 1)).getUTCDay() + 6) % 7;
  const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return [...Array(offset).fill(null), ...Array.from({ length: days }, (_, i) => `${y}-${pad(m)}-${pad(i + 1)}`)];
}

function Month({ first, from, to, hover, onDown, onEnter, onUp, today }: {
  first: string; from: string | null; to: string | null; hover: string | null; today: string;
  onDown: (d: string) => void; onEnter: (d: string) => void; onUp: (d: string) => void;
}) {
  const [y, m] = first.split("-").map(Number);
  const lo = from && (to ?? hover) ? (from < (to ?? hover!) ? from : (to ?? hover!)) : from;
  const hi = from && (to ?? hover) ? (from < (to ?? hover!) ? (to ?? hover!) : from) : from;
  return (
    <div className="cal-month">
      <div className="cal-title">{MONTHS[m - 1]} {y}</div>
      <div className="cal-grid" role="grid" aria-label={`${MONTHS[m - 1]} ${y}`}>
        {WEEKDAYS.map((w) => <div key={w} className="cal-wd" aria-hidden>{w}</div>)}
        {grid(first).map((d, i) => d === null ? <div key={`e${i}`} /> : (
          <button key={d} type="button" data-date={d} aria-label={formatDate(d)} aria-pressed={d === from || d === to}
            className={`cal-day ${lo && hi && d >= lo && d <= hi ? "in" : ""} ${d === lo ? "start" : ""} ${d === hi ? "end" : ""} ${d === today ? "today" : ""}`}
            onMouseDown={(e) => { e.preventDefault(); onDown(d); }} onMouseEnter={() => onEnter(d)} onMouseUp={() => onUp(d)}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onDown(d); onUp(d); } }}>
            {Number(d.slice(8))}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Один календарь вместо двух полей дат: диапазон выбирается протягиванием мыши от начальной даты к конечной
 *  или двумя кликами (начало → конец). Показываются два месяца рядом, стрелками можно листать. */
export default function DateRangePicker({ from, to, onChange }: { from: string; to: string; onChange: (from: string, to: string) => void }) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState(firstOf(from));
  const [anchor, setAnchor] = useState<string | null>(null);      // выбранное начало, ждём конец
  const [hover, setHover] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const today = useMemo(() => isoDate(new Date()), []);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) { setOpen(false); setAnchor(null); setDrag(false); } };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); setAnchor(null); setDrag(false); } };
    const up = () => setDrag(false);
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc); document.addEventListener("mouseup", up);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); document.removeEventListener("mouseup", up); };
  }, [open]);

  const commit = (a: string, b: string) => { onChange(a < b ? a : b, a < b ? b : a); setOpen(false); setAnchor(null); setHover(null); setDrag(false); };
  const down = (d: string) => { if (anchor === null) { setAnchor(d); setDrag(true); } };
  const up = (d: string) => {
    if (anchor === null) return;
    if (drag && d !== anchor) commit(anchor, d);                  // протянули от начала до конца
    else if (!drag && d !== undefined && anchor !== null) commit(anchor, d);   // второй клик
    setDrag(false);
  };
  const second = shiftMonth(view, 1);

  return (
    <div className="range" ref={box}>
      <button type="button" className="range-btn" aria-haspopup="dialog" aria-expanded={open} aria-label={`Период: ${formatDate(from)} — ${formatDate(to)}`}
        onClick={() => { setOpen(!open); setView(firstOf(from)); setAnchor(null); }}>
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></svg>
        <span>{formatDate(from)} — {formatDate(to)}</span>
      </button>
      {open && (
        <div className="range-pop" role="dialog" aria-label="Выбор периода">
          <div className="range-nav">
            <button type="button" className="icon-btn" aria-label="Предыдущий месяц" onClick={() => setView(shiftMonth(view, -1))}>‹</button>
            <span className="muted small">{anchor ? `Начало ${formatDate(anchor)} — выберите конец` : "Выберите начало и конец периода"}</span>
            <button type="button" className="icon-btn" aria-label="Следующий месяц" onClick={() => setView(shiftMonth(view, 1))}>›</button>
          </div>
          <div className="range-months" onMouseLeave={() => setHover(null)}>
            {[view, second].map((f) => (
              <Month key={f} first={f} today={today} from={anchor ?? from} to={anchor ? null : to} hover={anchor ? hover : null}
                onDown={down} onEnter={(d) => setHover(d)} onUp={up} />
            ))}
          </div>
          <div className="range-foot">
            <button type="button" className="link-btn" onClick={() => commit(addDays(today, -6), today)}>7 дней</button>
            <button type="button" className="link-btn" onClick={() => commit(addDays(today, -29), today)}>30 дней</button>
          </div>
        </div>
      )}
    </div>
  );
}
