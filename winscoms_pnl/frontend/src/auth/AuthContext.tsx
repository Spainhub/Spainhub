import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError, onUnauthorized, setCsrfToken } from "../api/client";
import type { Me, Membership, Role, Section } from "../api/types";

interface AuthValue {
  me: Me | null;
  ready: boolean;
  orgId: string | null;
  membership: Membership | null;
  role: Role | null;
  canWrite: boolean;
  isOrgAdmin: boolean;
  /** Доступен ли раздел: администратор кабинета и суперадмин в режиме просмотра видят всё; у коллеги — выданные владельцем. */
  can: (section: Section) => boolean;
  /** Суперадминистратор смотрит чужой личный кабинет (только чтение). */
  viewOrg: { id: string; name: string } | null;
  startView: (org: { id: string; name: string }) => void;
  stopView: () => void;
  setOrgId: (id: string) => void;
  refresh: () => Promise<void>;
  login: (email: string, password: string) => Promise<Me>;
  logout: () => Promise<void>;
}

const Ctx = createContext<AuthValue | null>(null);
const ORG_KEY = "winscoms.org";
const VIEW_KEY = "winscoms.view";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);
  const [orgId, setOrg] = useState<string | null>(() => { try { return localStorage.getItem(ORG_KEY); } catch { return null; } });

  const [view, setView] = useState<{ id: string; name: string } | null>(() => {
    try { const v = JSON.parse(sessionStorage.getItem(VIEW_KEY) ?? "null"); return v && typeof v.id === "string" ? v : null; } catch { return null; }
  });

  const apply = useCallback((m: Me | null) => {
    setMe(m);
    setCsrfToken(m?.csrf_token ?? "");
  }, []);

  useEffect(() => {
    api.get<Me>("/auth/me").then(apply, (e) => { if (!(e instanceof ApiError) || e.status !== 401) console.error(e); apply(null); }).finally(() => setReady(true));
  }, [apply]);

  useEffect(() => onUnauthorized(() => apply(null)), [apply]);

  const login = useCallback(async (email: string, password: string) => { const m = await api.post<Me>("/auth/login", { email, password }); apply(m); return m; }, [apply]);
  const refresh = useCallback(async () => { apply(await api.get<Me>("/auth/me")); }, [apply]);
  const logout = useCallback(async () => { try { await api.post("/auth/logout"); } finally { setView(null); try { sessionStorage.removeItem(VIEW_KEY); } catch { /* */ } apply(null); } }, [apply]);
  const setOrgId = useCallback((id: string) => { setOrg(id); try { localStorage.setItem(ORG_KEY, id); } catch { /* приватный режим */ } }, []);

  const startView = useCallback((o: { id: string; name: string }) => {
    setView(o); try { sessionStorage.setItem(VIEW_KEY, JSON.stringify(o)); } catch { /* приватный режим */ }
    api.post(`/admin/organizations/${o.id}/view`).catch(() => undefined);      // запись в журнале; на просмотр не влияет
  }, []);
  const stopView = useCallback(() => { setView(null); try { sessionStorage.removeItem(VIEW_KEY); } catch { /* приватный режим */ } }, []);

  const value = useMemo<AuthValue>(() => {
    const ms = me?.memberships ?? [];
    const viewing = me?.user.is_platform_admin && view ? view : null;
    const membership: Membership | null = viewing
      ? { organization_id: viewing.id, organization_name: viewing.name, role: "viewer" }
      : ms.find((m) => m.organization_id === orgId) ?? ms[0] ?? null;
    const role = membership?.role ?? null;
    return {
      me, ready, orgId: membership?.organization_id ?? null, membership, role,
      canWrite: role === "admin" || role === "member", isOrgAdmin: role === "admin",
      can: (s: Section) => viewing || role === "admin" || !membership?.sections || membership.sections.includes(s) ? true : false,
      viewOrg: viewing, startView, stopView,
      setOrgId, refresh, login, logout,
    };
  }, [me, ready, orgId, view, startView, stopView, setOrgId, refresh, login, logout]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth вне AuthProvider");
  return v;
}
