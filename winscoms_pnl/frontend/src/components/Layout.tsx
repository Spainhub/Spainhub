import { SECTION_BY_PATH } from "../utils/access";
import { useEffect, useRef, useState } from "react";
import { attachTableSort } from "./tableSort";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import PeriodBar from "../period/PeriodBar";
import { PeriodProvider } from "../period/PeriodContext";
import { SubscriptionBanner } from "./SubscriptionCard";
import { Button } from "./ui";

const I = (d: string) => <svg className="nav-ico" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>;
const ICON = {
  home: I("M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10"),
  chart: I("M4 20V10M10 20V4M16 20v-7M22 20H2"),
  pnl: I("M4 19h16M6 15l4-4 3 3 5-6M18 8h2v2"),                                   // P&L: линия роста
  analytics: I("M12 3a9 9 0 1 0 9 9h-9V3zM15 3.5A9 9 0 0 1 20.5 9H15V3.5z"),        // Аналитика: круговая диаграмма
  recon: I("M7 7h11l-3-3M17 17H6l3 3M4 12h16"),                                     // Сверка: сопоставление туда-обратно
  plug: I("M9 2v6M15 2v6M7 8h10v4a5 5 0 0 1-10 0V8zM12 17v5"),
  wallet: I("M3 7h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7zM3 7l3-3h11M16 14h2"),
  tag: I("M3 12V4h8l10 10-8 8L3 12zM7.5 8.5h.01"),
  gear: I("M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12a7 7 0 0 0-.1-1l2-1.5-2-3.4-2.3 1a7 7 0 0 0-1.7-1L14.5 3h-4l-.4 3a7 7 0 0 0-1.7 1l-2.3-1-2 3.4 2 1.5a7 7 0 0 0 0 2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 1.7 1l.4 3h4l.4-3a7 7 0 0 0 1.7-1l2.3 1 2-3.4-2-1.5c.1-.3.1-.7.1-1z"),
  logs: I("M4 6h16M4 12h16M4 18h10"),
  shield: I("M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3z"),
};
const GROUPS = [
  { title: "Отчёты", items: [{ to: "/", label: "Дашборд", end: true, icon: ICON.home }, { to: "/pnl", label: "P&L отчёт", icon: ICON.pnl }, { to: "/analytics", label: "Аналитика", icon: ICON.analytics }] },
  { title: "Данные", items: [{ to: "/connections", label: "Подключения", icon: ICON.plug }, { to: "/costs", label: "Себестоимость", icon: ICON.tag }, { to: "/expenses", label: "OPEX", icon: ICON.wallet }, { to: "/reconciliation", label: "Сверка", icon: ICON.recon }] },
  { title: "Управление", items: [{ to: "/settings", label: "Настройки", icon: ICON.gear }] },
];

export default function Layout() {
  const mainRef = useRef<HTMLElement>(null);
  useEffect(() => (mainRef.current ? attachTableSort(mainRef.current) : undefined), []);
  const { me, membership, setOrgId, logout, viewOrg, stopView, can } = useAuth();
  const nav = useNavigate();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<boolean>(() => { try { return localStorage.getItem("nav-collapsed") === "1"; } catch { return false; } });
  const toggleCollapsed = () => setCollapsed((c) => { const n = !c; try { localStorage.setItem("nav-collapsed", n ? "1" : "0"); } catch { /* хранилище недоступно — состояние только на время сессии */ } return n; });
  if (!me) return null;
  const groups = me.user.is_platform_admin
    ? [...GROUPS.slice(0, 2), { title: "Управление", items: [...GROUPS[2].items, { to: "/admin", label: "Администрирование", icon: ICON.shield }, { to: "/logs", label: "Логи", icon: ICON.logs }] }]
    : GROUPS;
  const visible = groups.map((g) => ({ ...g, items: g.items.filter((i) => { const s = SECTION_BY_PATH[i.to]; return !s || can(s); }) })).filter((g) => g.items.length > 0);   // разделы, не выданные владельцем, в меню не показываем
  return (
    <div className={`shell ${collapsed ? "nav-collapsed" : ""}`}>
      <header className="topbar">
        <button className="icon-btn menu-btn" aria-label="Меню" aria-expanded={open} onClick={() => setOpen(!open)}>☰</button>
        <button className="icon-btn collapse-btn" aria-label={collapsed ? "Развернуть меню" : "Свернуть меню"} aria-expanded={!collapsed} title={collapsed ? "Развернуть меню" : "Свернуть меню"} onClick={toggleCollapsed}>{collapsed ? "»" : "«"}</button>
        <div className="brand">WINS<span>COMS</span></div>
        {open && <button className="nav-scrim" aria-label="Закрыть меню" onClick={() => setOpen(false)} />}
        <div className="topbar-right">
          {!viewOrg && me.memberships.length > 1 && (
            <select aria-label="Организация" value={membership?.organization_id ?? ""} onChange={(e) => setOrgId(e.target.value)}>
              {me.memberships.map((m) => <option key={m.organization_id} value={m.organization_id}>{m.organization_name}</option>)}
            </select>
          )}
          {(viewOrg || me.memberships.length === 1) && <span className="org-name">{membership?.organization_name}</span>}
          <span className="user-email" title={me.user.email}>{me.user.email}</span>
          <Button variant="ghost" onClick={async () => { await logout(); nav("/login"); }}>Выйти</Button>
        </div>
      </header>
      <nav className={`sidenav ${open ? "open" : ""}`} aria-label="Основная навигация">
        {visible.map((g) => (
          <div key={g.title} className="nav-group">
            <div className="nav-title">{g.title}</div>
            {g.items.map((i) => (
              <NavLink key={i.to} to={i.to} end={"end" in i ? i.end : undefined} onClick={() => setOpen(false)} title={collapsed ? i.label : undefined} aria-label={i.label} className={({ isActive }) => (isActive ? "active" : "")}>{i.icon}<span>{i.label}</span></NavLink>
            ))}
          </div>
        ))}
        {viewOrg && (
          <div className="view-banner" role="status" onClick={collapsed ? () => { stopView(); nav("/admin"); } : undefined} title={`Просмотр кабинета «${viewOrg.name}». Изменения недоступны`}>
            <svg className="vb-ico" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></svg>
            <span className="vb-text">Просмотр: «{viewOrg.name}»</span>
            <button type="button" className="link-btn vb-exit" aria-label="Выйти из просмотра" title="Выйти из просмотра" onClick={() => { stopView(); nav("/admin"); }}>Выйти</button>
          </div>
        )}
      </nav>
      <PeriodProvider>
        <main className="content" ref={mainRef}>
          {!viewOrg && <SubscriptionBanner />}
          {(pathname === "/" || pathname === "/pnl" || pathname === "/analytics") && <PeriodBar mode={pathname === "/pnl" ? "pnl" : "dashboard"} />}
          <Outlet />
        </main>
      </PeriodProvider>
    </div>
  );
}
