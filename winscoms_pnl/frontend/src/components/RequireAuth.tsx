import { Navigate, useLocation } from "react-router-dom";
import { ReactNode } from "react";
import { useAuth } from "../auth/AuthContext";
import type { Section } from "../api/types";
import { SECTIONS } from "../utils/access";
import NoOrganization from "./NoOrganization";
import { Spinner } from "./ui";

export function RequireAuth({ children }: { children: ReactNode }) {
  const { me, ready } = useAuth();
  const loc = useLocation();
  if (!ready) return <div className="center-screen"><Spinner /></div>;
  if (!me) return <Navigate to="/login" replace state={{ from: loc.pathname }} />;
  return <>{children}</>;
}

/** Страницы данных организации: нужна хотя бы одна организация. */
export function RequireOrg({ children, section }: { children: ReactNode; section?: Section }) {
  const { orgId, can } = useAuth();
  if (!orgId) return <NoOrganization />;
  if (section && !can(section)) {                                   // раздел не выдан владельцем — первый доступный или «Подключения»
    const first = SECTIONS.find((s) => can(s.id));
    return <Navigate to={first?.path ?? "/connections"} replace />;
  }
  return <>{children}</>;
}

export function RequirePlatformAdmin({ children }: { children: ReactNode }) {
  const { me } = useAuth();
  if (!me?.user.is_platform_admin) return <Navigate to="/connections" replace />;
  return <>{children}</>;
}
