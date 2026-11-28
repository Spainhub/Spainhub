import { presets, usePeriod, type Gran } from "./PeriodContext";

/** Общий фильтр периода: один на все отчёты. Период и детализация применяются сразу. */
export default function PeriodBar() {
  const { period, problem, setPreset, setRange, setGran } = usePeriod();
  return (
    <div className="period-bar" role="group" aria-label="Период отчётов">
      <div className="period-group">
        <span>Период</span>
        <div className="period-presets">
        {presets().map((p) => (
          <button key={p.id} type="button" className={`chip ${period.preset === p.id ? "chip-on" : ""}`} aria-pressed={period.preset === p.id} onClick={() => setPreset(p.id)}>{p.label}</button>
        ))}
        </div>
      </div>
      <label className="period-field"><span>С</span><input type="date" value={period.from} onChange={(e) => setRange(e.target.value, period.to)} /></label>
      <label className="period-field"><span>По</span><input type="date" value={period.to} onChange={(e) => setRange(period.from, e.target.value)} /></label>
      <label className="period-field"><span>Детализация</span>
        <select value={period.gran} onChange={(e) => setGran(e.target.value as Gran)}>
          <option value="month">По месяцам</option><option value="day">По дням</option><option value="total">Итого</option>
        </select>
      </label>
      {problem && <span className="period-problem" role="alert">{problem}</span>}
    </div>
  );
}
