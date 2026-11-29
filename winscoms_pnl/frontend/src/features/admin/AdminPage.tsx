import { FormEvent, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { AdminUser, Organization, Role } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import { Badge, Button, Card, ErrorState, Field, Modal, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import CalculationsTab from "./CalculationsTab";
import { ROLE_LABEL } from "../../utils/roles";

function Orgs() {
  const q = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function add(e: FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api.post("/admin/organizations", { name: name.trim() }); setName(""); q.reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Ошибка"); }
  }
  return (
    <Card title="Организации">
      <form className="form-grid cols" onSubmit={add}><Field label="Название"><input value={name} onChange={(e) => setName(e.target.value)} required /></Field><Button type="submit" variant="primary">Создать</Button></form>
      {err && <Notice kind="error">{err}</Notice>}
      {q.loading && <Spinner />}{q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      <ul className="plain-list">{q.data?.map((o) => <li key={o.id}><b>{o.name}</b> <span className="muted small">{o.id}</span></li>)}</ul>
    </Card>
  );
}

function MembershipsEditor({ user, orgs, onChanged }: { user: AdminUser; orgs: Organization[]; onChanged: () => void }) {
  const [org, setOrg] = useState(""); const [role, setRole] = useState<Role>("member"); const [err, setErr] = useState<string | null>(null);
  const mine = user.memberships ?? [];
  const free = orgs.filter((o) => !mine.some((m) => m.organization_id === o.id));
  const run = async (fn: () => Promise<unknown>) => { setErr(null); try { await fn(); onChanged(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Ошибка"); } };
  return (
    <fieldset className="stack-sm">
      <legend>Организации и права</legend>
      {mine.length === 0 && <p className="muted small">Пользователь не состоит ни в одной организации.</p>}
      {mine.map((m) => (
        <div className="member-row" key={m.organization_id}>
          <b>{m.organization_name}</b>
          <select aria-label={`Права в ${m.organization_name}`} value={m.role} onChange={(e) => run(() => api.patch(`/admin/organizations/${m.organization_id}/members/${user.id}`, { role: e.target.value }))}>
            {(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
          </select>
          <Button variant="ghost" className="sm danger-text" aria-label={`Убрать из ${m.organization_name}`} onClick={() => { if (window.confirm(`Убрать ${user.email} из «${m.organization_name}»?`)) run(() => api.del(`/admin/organizations/${m.organization_id}/members/${user.id}`)); }}>Убрать</Button>
        </div>
      ))}
      {free.length > 0 && (
        <div className="member-row">
          <select aria-label="Добавить в организацию" value={org} onChange={(e) => setOrg(e.target.value)}><option value="">Добавить в организацию…</option>{free.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
          <select aria-label="Права в новой организации" value={role} onChange={(e) => setRole(e.target.value as Role)}>{(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</select>
          <Button className="sm" disabled={!org} onClick={() => run(async () => { await api.post(`/admin/organizations/${org}/members`, { user_id: user.id, role }); setOrg(""); })}>Добавить</Button>
        </div>
      )}
      {err && <Notice kind="error">{err}</Notice>}
    </fieldset>
  );
}

function EditUser({ user, self, orgs, reload, onClose }: { user: AdminUser; self: boolean; orgs: Organization[]; reload: () => void; onClose: () => void }) {
  const [f, setF] = useState({ email: user.email, full_name: user.full_name ?? "", password: "", is_platform_admin: user.is_platform_admin, is_active: user.is_active });
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg(null);
    const body: Record<string, unknown> = {};
    if (f.email.trim().toLowerCase() !== user.email) body.email = f.email.trim();
    if (f.full_name !== (user.full_name ?? "")) body.full_name = f.full_name;
    if (f.password) body.password = f.password;
    if (f.is_platform_admin !== user.is_platform_admin) body.is_platform_admin = f.is_platform_admin;
    if (f.is_active !== user.is_active) body.is_active = f.is_active;
    try {
      if (Object.keys(body).length) await api.patch(`/admin/users/${user.id}`, body);
      setMsg({ kind: "ok", text: Object.keys(body).length ? "Сохранено. Прежние сессии пользователя завершены, если менялись логин, пароль или права." : "Изменений нет" });
      setF((x) => ({ ...x, password: "" })); reload();
    } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось сохранить" }); } finally { setBusy(false); }
  }
  return (
    <Modal title={`Пользователь: ${user.email}`} onClose={onClose}>
      <form className="form-grid" onSubmit={save} aria-label="Данные пользователя">
        <Field label="Логин (email)"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required /></Field>
        <Field label="Имя"><input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} maxLength={200} /></Field>
        <Field label="Новый пароль (от 12 символов)" hint="Оставьте пустым, чтобы не менять"><input type="password" autoComplete="new-password" minLength={12} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={f.is_active} disabled={self} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Доступ разрешён{self && " (свою учётную запись отключить нельзя)"}</label>
        <label className="check"><input type="checkbox" checked={f.is_platform_admin} disabled={self} onChange={(e) => setF({ ...f, is_platform_admin: e.target.checked })} /> Администратор платформы (администрирование, расчёты, логи){self && " — свою роль менять нельзя"}</label>
        {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
        <div className="form-actions"><Button type="submit" variant="primary" disabled={busy}>Сохранить</Button></div>
      </form>
      <MembershipsEditor user={user} orgs={orgs} onChanged={reload} />
    </Modal>
  );
}

function Users() {
  const { me } = useAuth();
  const users = useAsync(() => api.get<AdminUser[]>("/admin/users"), []);
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), []);
  const [f, setF] = useState({ email: "", password: "", full_name: "", organization_id: "", role: "admin" as Role, is_platform_admin: false });
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const editing = users.data?.find((u) => u.id === editId) ?? null;
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg(null);
    try {
      await api.post("/admin/users", { ...f, full_name: f.full_name || null, organization_id: f.is_platform_admin ? null : f.organization_id || null });
      setF({ ...f, email: "", password: "", full_name: "", is_platform_admin: false }); setMsg({ kind: "ok", text: "Пользователь создан. Передайте ему логин и пароль: после входа он подключит магазины и сможет добавить коллег." }); users.reload();
    } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Ошибка" }); }
  }
  return (
    <Card title="Пользователи и доступ">
      <form className="form-grid cols" onSubmit={add} aria-label="Новый пользователь">
        <Field label="Логин (email)"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required /></Field>
        <Field label="Пароль (от 12 символов)"><input type="password" autoComplete="new-password" minLength={12} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} required /></Field>
        <Field label="Имя"><input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
        {!f.is_platform_admin && <>
          <Field label="Организация"><select value={f.organization_id} onChange={(e) => setF({ ...f, organization_id: e.target.value })}><option value="">—</option>{orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          <Field label="Права в организации"><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Role })}>{(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</select></Field>
        </>}
        <label className="check admin-check"><input type="checkbox" checked={f.is_platform_admin} onChange={(e) => setF({ ...f, is_platform_admin: e.target.checked })} /> Администратор платформы</label>
        <Button type="submit" variant="primary">Создать</Button>
      </form>
      <p className="muted small role-hint">Обычному пользователю назначьте организацию и права «Администратор организации»: он сам подключит магазины и добавит коллег (внесение расходов или только просмотр). Администратор платформы видит «Администрирование», «Расчёты» и «Логи».</p>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      {users.loading && !users.data && <Spinner />}{users.error && <ErrorState message={users.error} onRetry={users.reload} />}
      {users.data && <div className="table-wrap"><table className="plain"><thead><tr><th>Логин</th><th>Организации и права</th><th>Статус</th><th /></tr></thead><tbody>
        {users.data.map((u) => (
          <tr key={u.id}>
            <td>{u.email} {u.is_platform_admin && <Badge tone="accent">платформа</Badge>}{u.full_name && <div className="muted small">{u.full_name}</div>}</td>
            <td className="small">{(u.memberships ?? []).length ? u.memberships!.map((m) => <div key={m.organization_id}>{m.organization_name} · {ROLE_LABEL[m.role]}</div>) : <span className="muted">—</span>}</td>
            <td>{u.is_active ? <Badge tone="ok">активен</Badge> : <Badge>отключён</Badge>}</td>
            <td className="row-actions"><Button variant="ghost" className="sm" aria-label={`Изменить ${u.email}`} onClick={() => setEditId(u.id)}>Изменить</Button></td>
          </tr>
        ))}
      </tbody></table></div>}
      {editing && orgs.data && <EditUser key={editing.id} user={editing} self={editing.id === me?.user.id} orgs={orgs.data} reload={users.reload} onClose={() => setEditId(null)} />}
    </Card>
  );
}

export default function AdminPage() {
  const [tab, setTab] = useState<"general" | "calc">("general");
  return (
    <>
      <PageHeader title="Администрирование" subtitle="Организации, пользователи, пароли и права доступа, правила расчётов" />
      <div className="tabs" role="tablist" aria-label="Разделы администрирования">
        <button role="tab" aria-selected={tab === "general"} className={tab === "general" ? "active" : ""} onClick={() => setTab("general")}>Организации и пользователи</button>
        <button role="tab" aria-selected={tab === "calc"} className={tab === "calc" ? "active" : ""} onClick={() => setTab("calc")}>Расчёты</button>
      </div>
      {tab === "general" ? <><Orgs /><Users /></> : <CalculationsTab />}
    </>
  );
}
