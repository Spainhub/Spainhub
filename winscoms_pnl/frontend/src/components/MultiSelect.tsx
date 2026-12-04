import { useEffect, useRef, useState } from "react";

export interface MultiOption { id: string; label: string }

/** Выпадающий список с множественным выбором (магазины). Пусто = выбрано всё. Закрывается по клику снаружи и Esc. */
export default function MultiSelect({ label, allLabel, options, value, onChange }: { label: string; allLabel: string; options: MultiOption[]; value: string[]; onChange: (v: string[]) => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const picked = value.filter((v) => options.some((o) => o.id === v));
  const text = picked.length === 0 ? allLabel : picked.length === 1 ? options.find((o) => o.id === picked[0])!.label : `Магазины: ${picked.length} из ${options.length}`;
  const toggle = (id: string) => {
    const next = picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id];
    onChange(next.length === options.length ? [] : next);                // выбраны все — то же, что «все»
  };
  return (
    <div className="multi" ref={box}>
      <button type="button" className="multi-btn" aria-label={label} aria-haspopup="true" aria-expanded={open} onClick={() => setOpen((o) => !o)}>{text}<span aria-hidden="true">▾</span></button>
      {open && (
        <div className="multi-pop" role="group" aria-label={label}>
          <label className="check"><input type="checkbox" checked={picked.length === 0} onChange={() => onChange([])} /> {allLabel}</label>
          {options.map((o) => <label key={o.id} className="check"><input type="checkbox" checked={picked.includes(o.id)} onChange={() => toggle(o.id)} /> {o.label}</label>)}
        </div>
      )}
    </div>
  );
}
