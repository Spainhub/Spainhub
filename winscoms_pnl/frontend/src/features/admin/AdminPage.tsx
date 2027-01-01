import { FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import type { AdminUser, Organization, Role } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import { Badge, Button, Card, ErrorState, Field, Modal, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import ReconciliationAdmin from "./ReconciliationAdmin";
import AiTab from "./AiTab";
import BackupTab from "./BackupTab";
import PlansTab from "./PlansTab";
import WidgetsTab from "./WidgetsTab";
import BiTab from "./BiTab";
import CalculationsTab from "./CalculationsTab";
import { ROLE_LABEL } from "../../utils/roles";

function OrgRow({ o, reload }: { o: Organization; reload: () => void }) {
  const { startView, stopView, viewOrg } = useAuth();
  const nav = useNavigate();
  const [edit, setEdit] = useState(false);
  const [name, setName] = useState(o.name);
  const [err, setErr] = useState<string | null>(null);
  async function save(e: FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api.patch(`/admin/organizations/${o.id}`, { name: name.trim() }); setEdit(false); reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Ошибка"); }
  }
  async function remove() {
    if (!window.confirm(`Удалить личный кабинет «${o.name}» вместе со всеми магазинами, данными и расходами? Это действие нельзя отменить. Пользователи останутся, но потеряют доступ к этому кабинету.`)) return;
    setErr(null);
    try { await api.del(`/admin/organizations/${o.id}`); if (viewOrg?.id === o.id) stopView(); reload(); } catch (x) { setErr(x instanceof ApiError ? x.message : "Не удалось удалить"); }
  }
  return (
    <li className="org-row">
      {edit ? (
        <form className="inline-form" onSubmit={save} aria-label={`Название кабинета ${o.name}`}>
          <input aria-label="Название личного кабинета" value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />
          <Button type="submit" variant="primary" className="sm">Сохранить</Button>
          <Button type="button" variant="ghost" className="sm" onClick={() => { setEdit(false); setName(o.name); }}>Отмена</Button>
        </form>
      ) : <><b>{o.name}</b>{err && <span className="muted small"> {err}</span>}</>}
      {!edit && <span className="row-actions">
        <Button variant="ghost" className="sm" aria-label={`Переименовать ${o.name}`} onClick={() => setEdit(true)}>Переименовать</Button>
        <Button variant="ghost" className="sm danger-text" aria-label={`Удалить кабинет ${o.name}`} onClick={remove}>Удалить</Button>
        <Button className="sm" aria-label={`Открыть кабинет ${o.name}`} onClick={() => { startView({ id: o.id, name: o.name }); nav("/"); }}>Открыть кабинет</Button>
      </span>}
    </li>
  );
}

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
      <p className="muted small">«Открыть кабинет» — просмотр отчётов и данных клиента без возможности что-либо менять; каждое открытие записывается в «Логи».</p>
      <ul className="plain-list">{q.data?.map((o) => <OrgRow key={o.id} o={o} reload={q.reload} />)}</ul>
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
  const [f, setF] = useState({ email: user.email, full_name: user.full_name ?? "", password: "", is_active: user.is_active });
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg(null);
    const body: Record<string, unknown> = {};
    if (f.email.trim().toLowerCase() !== user.email) body.email = f.email.trim();
    if (f.full_name !== (user.full_name ?? "")) body.full_name = f.full_name;
    if (f.password) body.password = f.password;
    if (f.is_active !== user.is_active) body.is_active = f.is_active;
    try {
      if (Object.keys(body).length) await api.patch(`/admin/users/${user.id}`, body);
      setMsg({ kind: "ok", text: Object.keys(body).length ? "Сохранено. Прежние сессии пользователя завершены, если менялись логин, пароль или доступ." : "Изменений нет" });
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
  const [f, setF] = useState({ email: "", password: "", full_name: "", organization_id: "", role: "admin" as Role });
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const editing = users.data?.find((u) => u.id === editId) ?? null;
  async function add(e: FormEvent) {
    e.preventDefault(); setMsg(null);
    try {
      await api.post("/admin/users", { ...f, full_name: f.full_name || null, organization_id: f.organization_id || null });
      setF({ ...f, email: "", password: "", full_name: "" }); setMsg({ kind: "ok", text: "Пользователь создан. Передайте ему логин и пароль: после входа он подключит магазины и сможет добавить коллег." }); users.reload();
    } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Ошибка" }); }
  }
  async function remove(u: AdminUser) {
    if (!window.confirm(`Удалить пользователя ${u.email}? Он потеряет доступ, это действие нельзя отменить. Созданные им данные останутся в кабинете.`)) return;
    setMsg(null);
    try { await api.del(`/admin/users/${u.id}`); setMsg({ kind: "ok", text: `Пользователь ${u.email} удалён.` }); users.reload(); }
    catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось удалить" }); }
  }
  return (
    <Card title="Пользователи и доступ">
      <form className="form-grid cols" onSubmit={add} aria-label="Новый пользователь">
        <Field label="Логин (email)"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required /></Field>
        <Field label="Пароль (от 12 символов)"><input type="password" autoComplete="new-password" minLength={12} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} required /></Field>
        <Field label="Имя"><input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
        <>
          <Field label="Личный кабинет (организация)"><select value={f.organization_id} onChange={(e) => setF({ ...f, organization_id: e.target.value })}><option value="">—</option>{orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          <Field label="Права в организации"><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Role })}>{(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}</select></Field>
        </>
        <Button type="submit" variant="primary">Создать</Button>
      </form>
      <p className="muted small role-hint">Назначьте пользователю личный кабинет и права «Администратор личного кабинета»: он сам подключит магазины и добавит коллег (внесение расходов или только просмотр). Суперадминистратор приложения (вы) в этом списке не показывается и создаётся только командой на сервере.</p>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
      {users.loading && !users.data && <Spinner />}{users.error && <ErrorState message={users.error} onRetry={users.reload} />}
      {users.data && <div className="table-wrap"><table className="plain"><thead><tr><th>Логин</th><th>Организации и права</th><th>Статус</th><th /></tr></thead><tbody>
        {users.data.map((u) => (
          <tr key={u.id}>
            <td>{u.email}{u.full_name && <div className="muted small">{u.full_name}</div>}</td>
            <td className="small">{(u.memberships ?? []).length ? u.memberships!.map((m) => <div key={m.organization_id}>{m.organization_name} · {ROLE_LABEL[m.role]}</div>) : <span className="muted">—</span>}</td>
            <td>{u.is_active ? <Badge tone="ok">активен</Badge> : <Badge>отключён</Badge>}</td>
            <td className="row-actions">
              <Button variant="ghost" className="sm" aria-label={`Изменить ${u.email}`} onClick={() => setEditId(u.id)}>Изменить</Button>
              <Button variant="ghost" className="sm danger-text" aria-label={`Удалить ${u.email}`} onClick={() => remove(u)}>Удалить</Button>
            </td>
          </tr>
        ))}
      </tbody></table></div>}
      {editing && orgs.data && <EditUser key={editing.id} user={editing} self={editing.id === me?.user.id} orgs={orgs.data} reload={users.reload} onClose={() => setEditId(null)} />}
    </Card>
  );
}

export default function AdminPage() {
  const [tab, setTab] = useState<"general" | "calc" | "recon" | "ai" | "backup" | "plans" | "widgets" | "bi">("general");
  return (
    <>
      <PageHeader title="Администрирование" subtitle="Организации, пользователи, пароли и права доступа, правила расчётов" />
      <div className="tabs" role="tablist" aria-label="Разделы администрирования">
        <button role="tab" aria-selected={tab === "general"} className={tab === "general" ? "active" : ""} onClick={() => setTab("general")}>Организации и пользователи</button>
        <button role="tab" aria-selected={tab === "calc"} className={tab === "calc" ? "active" : ""} onClick={() => setTab("calc")}>Расчёты</button>
        <button role="tab" aria-selected={tab === "recon"} className={tab === "recon" ? "active" : ""} onClick={() => setTab("recon")}>Сверка</button>
        <button role="tab" aria-selected={tab === "ai"} className={tab === "ai" ? "active" : ""} onClick={() => setTab("ai")}>ИИ-помощник</button>
        <button role="tab" aria-selected={tab === "backup"} className={tab === "backup" ? "active" : ""} onClick={() => setTab("backup")}>Резервные копии</button>
        <button role="tab" aria-selected={tab === "bi"} className={tab === "bi" ? "active" : ""} onClick={() => setTab("bi")}>Конструктор отчётов</button>
        <button role="tab" aria-selected={tab === "widgets"} className={tab === "widgets" ? "active" : ""} onClick={() => setTab("widgets")}>Аналитика</button>
        <button role="tab" aria-selected={tab === "plans"} className={tab === "plans" ? "active" : ""} onClick={() => setTab("plans")}>Тарифы</button>
      </div>
      {tab === "general" ? <><Orgs /><Users /></> : tab === "calc" ? <CalculationsTab /> : tab === "ai" ? <AiTab /> : tab === "backup" ? <BackupTab /> : tab === "plans" ? <PlansTab /> : tab === "bi" ? <BiTab /> : tab === "widgets" ? <WidgetsTab /> : <ReconciliationAdmin />}
    </>
  );
}
