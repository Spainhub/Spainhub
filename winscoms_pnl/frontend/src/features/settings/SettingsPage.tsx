import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { OrgMember, OrgSettings, Role } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { PageHeader } from "../../components/PageHeader";
import { Badge, Button, Card, ErrorState, Field, Notice, Spinner } from "../../components/ui";
import { useAsync } from "../../hooks";
import SubscriptionCard from "../../components/SubscriptionCard";
import { POSITIONS, SECTIONS } from "../../utils/access";
import { ROLE_HINT, ROLE_LABEL } from "../../utils/roles";
import type { Position, Section } from "../../api/types";

const DEFAULTS: OrgSettings = { tax_regime: "usn_income", usn_rate: "6", profit_tax_rate: "20", vat_sales_rate: "22", vat_services_rate: "22" };

/** Участники организации. Владелец (администратор личного кабинета) сам добавляет коллег в свой аккаунт: логин, пароль и права —
 *  «Участник» (вносит расходы и себестоимость) или «Только просмотр». Администратора личного кабинета назначает суперадминистратор. */
function Members({ org, selfId }: { org: string; selfId: string }) {
  const list = useAsync(() => api.get<OrgMember[]>(`/orgs/${org}/members`), [org]);
  const [f, setF] = useState({ email: "", password: "", full_name: "", role: "viewer" as Role, position: "" as Position | "", sections: [] as Section[] });
  const pickPosition = (id: Position | "") => setF({ ...f, position: id, sections: id ? POSITIONS.find((p) => p.id === id)!.sections : f.sections });     // должность подсказывает набор разделов, его можно менять
  const toggle = (arr: Section[], s: Section) => SECTIONS.map((x) => x.id).filter((id) => (id === s ? !arr.includes(id) : arr.includes(id)));      // в порядке меню
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>, ok?: string) => { setMsg(null); try { await fn(); if (ok) setMsg({ kind: "ok", text: ok }); list.reload(); } catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось выполнить" }); } };
  async function add(e: FormEvent) {
    e.preventDefault(); setBusy(true);
    await run(async () => { await api.post(`/orgs/${org}/members`, { ...f, full_name: f.full_name || null, position: f.position || null }); setF({ email: "", password: "", full_name: "", role: f.role, position: "", sections: [] }); }, "Коллега добавлен. Передайте ему логин и пароль — войти можно сразу.");
    setBusy(false);
  }
  return (
    <Card title="Участники личного кабинета">
      <p className="muted small">Добавьте коллег, укажите должность (бухгалтер, директор, финансист, менеджер) и отметьте разделы, которые они увидят. «Участник» ещё вносит расходы и себестоимость; «Только просмотр» ничего не меняет.</p>
      {list.loading && !list.data && <Spinner />}{list.error && <ErrorState message={list.error} onRetry={list.reload} />}
      <div className="members">
        {list.data?.map((m) => (
          <div className="member-row" key={m.user_id}>
            <div className="member-who"><b>{m.email}</b>{m.user_id === selfId && <> <Badge tone="accent">это вы</Badge></>}{m.full_name && <div className="muted small">{m.full_name}</div>}</div>
            {m.role === "admin" ? <span className="muted small member-fixed">{ROLE_LABEL.admin}</span> : (<>
              <select aria-label={`Должность ${m.email}`} value={m.position ?? ""} onChange={(e) => run(() => api.patch(`/orgs/${org}/members/${m.user_id}`, { position: e.target.value || null }))}>
                <option value="">Должность не указана</option>{POSITIONS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
              </select>
              <select aria-label={`Права ${m.email}`} value={m.role} onChange={(e) => run(() => api.patch(`/orgs/${org}/members/${m.user_id}`, { role: e.target.value }))}>
                <option value="member">{ROLE_LABEL.member}</option><option value="viewer">{ROLE_LABEL.viewer}</option>
              </select></>
            )}
            {m.role === "admin" ? <span /> : <Button variant="ghost" className="sm danger-text" aria-label={`Удалить ${m.email}`} onClick={() => { if (window.confirm(`Убрать ${m.email} из организации? Доступ будет закрыт.`)) run(() => api.del(`/orgs/${org}/members/${m.user_id}`)); }}>Убрать</Button>}
            {m.role !== "admin" && (
              <fieldset className="access-sections" aria-label={`Доступ ${m.email}`}>
                {SECTIONS.map((s) => (
                  <label key={s.id} className="check"><input type="checkbox" checked={!m.sections || m.sections.includes(s.id)}
                    onChange={() => run(() => api.patch(`/orgs/${org}/members/${m.user_id}`, { sections: toggle(m.sections ?? SECTIONS.map((x) => x.id), s.id) }))} /> {s.label}</label>
                ))}
              </fieldset>
            )}
          </div>
        ))}
      </div>
      <h3>Добавить коллегу</h3>
      <form className="form-grid cols members-form" onSubmit={add} aria-label="Новый участник">
        <Field label="Логин (email)"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required /></Field>
        <Field label="Пароль (от 12 символов)"><input type="password" autoComplete="new-password" minLength={12} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} required /></Field>
        <Field label="Имя"><input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} maxLength={200} /></Field>
        <Field label="Права" hint={ROLE_HINT[f.role]}><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Role })}><option value="viewer">{ROLE_LABEL.viewer}</option><option value="member">{ROLE_LABEL.member}</option></select></Field>
        <Field label="Должность"><select value={f.position} onChange={(e) => pickPosition(e.target.value as Position | "")}><option value="">Не указана</option>{POSITIONS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}</select></Field>
        <fieldset className="access-sections" aria-label="Доступные разделы">
          <legend className="muted small">Какие отчёты и разделы видит</legend>
          {SECTIONS.map((s) => <label key={s.id} className="check"><input type="checkbox" checked={f.sections.includes(s.id)} onChange={() => setF({ ...f, sections: toggle(f.sections, s.id) })} /> {s.label}</label>)}
        </fieldset>
        <Button type="submit" variant="primary" disabled={busy}>Добавить</Button>
      </form>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
    </Card>
  );
}

/** Название личного кабинета — оно показано в шапке слева от логина. */
function OrgName({ org, current }: { org: string; current: string }) {
  const { refresh } = useAuth();
  const [name, setName] = useState(current);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  useEffect(() => setName(current), [current]);
  async function save(e: FormEvent) {
    e.preventDefault(); setMsg(null);
    try { await api.patch(`/orgs/${org}`, { name: name.trim() }); await refresh(); setMsg({ kind: "ok", text: "Название сохранено" }); }
    catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось сохранить" }); }
  }
  return (
    <Card title="Название личного кабинета">
      <form className="form-grid cols org-form" onSubmit={save} aria-label="Название личного кабинета">
        <Field label="Название" hint="Показывается в шапке слева от вашего логина"><input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} /></Field>
        <Button type="submit" variant="primary" disabled={!name.trim() || name.trim() === current}>Сохранить название</Button>
      </form>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
    </Card>
  );
}

export default function SettingsPage() {
  const { orgId, isOrgAdmin, membership, me } = useAuth();
  const org = orgId!;
  const q = useAsync(() => api.get<OrgSettings | null>(`/orgs/${org}/settings`), [org]);
  const [form, setForm] = useState<OrgSettings>(DEFAULTS);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (q.data) setForm({ ...DEFAULTS, ...q.data }); }, [q.data]);

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setMsg(null);
    try { await api.put(`/orgs/${org}/settings`, form); setMsg({ kind: "ok", text: "Сохранено" }); q.reload(); }
    catch (x) { setMsg({ kind: "error", text: x instanceof ApiError ? x.message : "Не удалось сохранить" }); } finally { setBusy(false); }
  }
  const set = (k: keyof OrgSettings) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value } as OrgSettings);
  const osno = form.tax_regime === "osno";

  return (
    <>
      <PageHeader title="Настройки" subtitle={`Личный кабинет: ${membership?.organization_name}`} />
      <SubscriptionCard />
      {isOrgAdmin && <OrgName org={org} current={membership?.organization_name ?? ""} />}
      {q.loading && <Spinner />}
      {q.error && <ErrorState message={q.error} onRetry={q.reload} />}
      {!q.loading && !q.error && (
        <Card title="Учётная политика">
          {q.data === null && <Notice kind="warn">Налоговый режим не выбран — P&L отчёт не будет рассчитан, пока вы его не сохраните.</Notice>}
          <form onSubmit={save} className="stack" aria-label="Учётная политика">
            <fieldset disabled={!isOrgAdmin}>
              <legend>Налоговый режим</legend>
              <label className="radio"><input type="radio" name="regime" checked={form.tax_regime === "usn_income"} onChange={() => setForm({ ...form, tax_regime: "usn_income" })} /> УСН «доходы» — налог = ставка × продажи, НДС не выделяется</label>
              <label className="radio"><input type="radio" name="regime" checked={osno} onChange={() => setForm({ ...form, tax_regime: "osno" })} /> ОСНО — налог на прибыль и НДС отдельной строкой</label>
              <div className="form-grid cols">
                {!osno && <Field label="Ставка УСН, %"><input inputMode="decimal" value={form.usn_rate} onChange={set("usn_rate")} /></Field>}
                {osno && <>
                  <Field label="Налог на прибыль, %"><input inputMode="decimal" value={form.profit_tax_rate} onChange={set("profit_tax_rate")} /></Field>
                  <Field label="НДС в цене продажи, %"><input inputMode="decimal" value={form.vat_sales_rate} onChange={set("vat_sales_rate")} /></Field>
                  <Field label="НДС в услугах маркетплейса, %"><input inputMode="decimal" value={form.vat_services_rate} onChange={set("vat_services_rate")} /></Field>
                </>}
              </div>
            </fieldset>
            {osno && <p className="muted small">При ОСНО суммы услуг маркетплейса и ручные расходы считаются без НДС, себестоимость единицы вводите без НДС. Допущение: все услуги маркетплейса облагаются НДС по одной ставке.</p>}
            {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
            {isOrgAdmin ? <div className="form-actions"><Button type="submit" variant="primary" disabled={busy}>Сохранить</Button></div> : <p className="muted small">Менять учётную политику может администратор личного кабинета.</p>}
          </form>
        </Card>
      )}
      {isOrgAdmin && me && <Members org={org} selfId={me.user.id} />}
    </>
  );
}