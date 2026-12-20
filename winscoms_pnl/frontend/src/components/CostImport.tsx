import { useRef, useState } from "react";
import { api, ApiError, download } from "../api/client";
import { Button, Notice } from "./ui";

interface Err { row: number; field: string; error: string }

/** Обновление себестоимости через Excel-шаблон: скачать (в нём уже все товары и текущие цены), заполнить, загрузить. Всегда доступен, в том числе после загрузки. */
export default function CostImport({ org, canWrite, onDone }: { org: string; canWrite: boolean; onDone?: () => void }) {
  const file = useRef<HTMLInputElement>(null);
  const [picked, setPicked] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ kind: "ok" | "error"; text: string; errors?: Err[] } | null>(null);

  async function upload() {
    const f = file.current?.files?.[0];
    if (!f) return;
    setBusy(true); setResult(null);
    const form = new FormData();
    form.append("file", f);
    try {
      const r = await api.upload<{ imported: number; skipped_blank: number }>(`/orgs/${org}/costs/import`, form);
      setResult({ kind: "ok", text: `Загружено строк: ${r.imported}. Пропущено без цены: ${r.skipped_blank}.` });
      onDone?.();
    } catch (x) {
      const d = x instanceof ApiError ? (x.detail as { errors?: Err[] } | undefined) : undefined;
      setResult({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось загрузить", errors: d?.errors });
    } finally { setBusy(false); if (file.current) file.current.value = ""; setPicked(""); }
  }

  return (
    <>
      <ol className="steps">
        <li>Скачайте шаблон — в нём уже перечислены ваши товары и текущие цены.</li>
        <li>Заполните колонку <b>costPerUnit</b> — себестоимость одной единицы (при ОСНО — без НДС). Колонка <b>validFrom</b> — дата, с которой цена действует (необязательно).</li>
        <li>Загрузите файл — цены обновятся. При любой ошибке не загрузится ничего — вы увидите, какие строки исправить.</li>
      </ol>
      <div className="actions">
        <Button onClick={() => download(`/orgs/${org}/costs/template`, "cost_template.xlsx").catch(() => setResult({ kind: "error", text: "Не удалось скачать шаблон" }))}>Скачать шаблон</Button>
        {canWrite && <>
          <input ref={file} type="file" accept=".xlsx" aria-label="Файл с себестоимостью" className="file-hidden" onChange={(e) => setPicked(e.target.files?.[0]?.name ?? "")} />
          <Button onClick={() => file.current?.click()}>Выбрать файл</Button>
          <span className="file-name muted" title={picked}>{picked || "Файл не выбран"}</span>
          <Button variant="primary" onClick={upload} disabled={busy || !picked}>Загрузить файл</Button>
        </>}
      </div>
      {result && <Notice kind={result.kind}>{result.text}</Notice>}
      {result?.errors && <ul className="errors">{result.errors.map((e, i) => <li key={i}>Строка {e.row}, {e.field}: {e.error}</li>)}</ul>}
    </>
  );
}
