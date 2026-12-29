import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";
import { Badge, Button, Card, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";

interface Cfg { configured: boolean; kind?: "s3" | "sftp" | "rsync"; endpoint?: string; bucket?: string | null; path?: string | null; key_hint?: string | null; has_keys?: boolean; encrypt_backups?: boolean; enabled?: boolean; updated_at?: string | null; note?: string }
const KINDS = { s3: "S3-совместимое (Yandex, Selectel, Backblaze…)", sftp: "SFTP", rsync: "Другой сервер (rsync по SSH)" };

/** Внешнее хранилище резервных копий. Заглушка: настройки сохраняются (ключи — зашифрованно и не показываются), отправку пока выполняет серверный скрипт. */
export default function BackupTab() {
  const q = useAsync(() => api.get<Cfg>("/admin/backup"), []);
  const [f, setF] = useState({ kind: "s3", endpoint: "", bucket: "", path: "", access_key: "", secret_key: "", encrypt_backups: true, enabled: false });
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const c = q.data;
    if (c?.configured) setF((x) => ({ ...x, kind: c.kind!, endpoint: c.endpoint ?? "", bucket: c.bucket ?? "", path: c.path ?? "", encrypt_backups: !!c.encrypt_backups, enabled: !!c.enabled, access_key: "", secret_key: "" }));
  }, [q.data]);
  const set = (p: Partial<typeof f>) => setF((x) => ({ ...x, ...p }));

  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg(null);
    try {
      await api.put("/admin/backup", { ...f, bucket: f.bucket || null, path: f.path || null, access_key: f.access_key || null, secret_key: f.secret_key || null });
      setMsg({ kind: "ok", text: "Настройки сохранены." }); q.reload();
    } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось сохранить" }); }
    setBusy(false);
  }
  async function remove() {
    if (!window.confirm("Удалить настройки внешнего хранилища? Копии, уже отправленные в него, не удаляются.")) return;
    try { await api.del("/admin/backup"); setMsg({ kind: "ok", text: "Настройки удалены." }); setF({ ...f, endpoint: "", bucket: "", path: "", access_key: "", secret_key: "", enabled: false }); q.reload(); }
    catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось удалить" }); }
  }
  const c = q.data;
  return (
    <Card title="Внешнее хранилище резервных копий">
      {q.loading && !c && <Spinner />}
      <Notice kind="info">Заглушка: настройки сохраняются, ключи хранятся зашифрованно и больше не показываются. Автоматическую отправку копий из приложения подключим позже; сейчас копии на внешний диск отправляет серверный скрипт (переменные OFFSITE_*).</Notice>
      {c?.configured && <p className="muted small">Сохранено: {KINDS[c.kind!]} · ключ …{c.key_hint} {c.enabled ? <Badge tone="ok">включено</Badge> : <Badge>выключено</Badge>}</p>}
      <form className="form-grid cols" onSubmit={save} aria-label="Внешнее хранилище">
        <Field label="Тип"><select value={f.kind} onChange={(e) => set({ kind: e.target.value })}>{Object.entries(KINDS).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></Field>
        <Field label={f.kind === "s3" ? "Адрес (endpoint)" : "Сервер"}><input value={f.endpoint} onChange={(e) => set({ endpoint: e.target.value })} required minLength={3} maxLength={300} placeholder={f.kind === "s3" ? "https://storage.yandexcloud.net" : "backup.example.com"} /></Field>
        {f.kind === "s3" && <Field label="Бакет"><input value={f.bucket} onChange={(e) => set({ bucket: e.target.value })} required maxLength={200} /></Field>}
        <Field label="Папка"><input value={f.path} onChange={(e) => set({ path: e.target.value })} maxLength={300} placeholder="winscoms/daily" /></Field>
        <Field label={f.kind === "s3" ? "Access key" : "Пользователь"} hint={c?.configured ? "Оставьте пустым, чтобы не менять" : undefined}><input value={f.access_key} autoComplete="off" onChange={(e) => set({ access_key: e.target.value })} required={!c?.configured} /></Field>
        <Field label={f.kind === "s3" ? "Secret key" : "Пароль / ключ"} hint={c?.configured ? "Оставьте пустым, чтобы не менять" : undefined}><input type="password" value={f.secret_key} autoComplete="new-password" onChange={(e) => set({ secret_key: e.target.value })} required={!c?.configured} /></Field>
        <label className="check"><input type="checkbox" checked={f.encrypt_backups} onChange={(e) => set({ encrypt_backups: e.target.checked })} /> Шифровать копии перед отправкой (рекомендуется)</label>
        <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Включить отправку</label>
        <div className="row-gap"><Button type="submit" variant="primary" disabled={busy}>Сохранить</Button>{c?.configured && <Button type="button" variant="ghost" className="danger-text" onClick={remove}>Удалить настройки</Button>}</div>
      </form>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
    </Card>
  );
}
