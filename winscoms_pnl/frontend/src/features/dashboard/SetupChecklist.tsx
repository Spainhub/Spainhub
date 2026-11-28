import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { SellerAccount } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { useAsync } from "../../hooks";

export interface Step { id: string; title: string; to: string; done: boolean }

export function useSetupSteps(org: string, hasFormulas: boolean, isPlatformAdmin: boolean) {
  return useAsync(async (): Promise<Step[]> => {
    const accounts = await api.get<SellerAccount[]>(`/orgs/${org}/seller-accounts`).catch(() => [] as SellerAccount[]);
    const steps: Step[] = [
      { id: "connect", title: "Подключить магазин", to: "/connections", done: accounts.length > 0 },
      { id: "sync", title: "Загрузить данные", to: "/connections", done: accounts.some((a) => !!a.last_sync_at) },
    ];
    if (isPlatformAdmin) steps.push({ id: "formulas", title: "Настроить расчёты", to: "/admin", done: hasFormulas });
    return steps;
  }, [org, hasFormulas, isPlatformAdmin]);
}

/** Компактная подсказка «Начало работы» внизу дашборда: одна строка, исчезает, когда всё сделано. */
export default function SetupChecklist({ org, hasFormulas }: { org: string; hasFormulas: boolean }) {
  const { canWrite, me } = useAuth();
  const q = useSetupSteps(org, hasFormulas, !!me?.user.is_platform_admin);
  const steps = q.data;
  if (!steps || steps.every((s) => s.done)) return null;
  const done = steps.filter((s) => s.done).length;
  return (
    <section className="setup-compact" aria-label="Начало работы">
      <b>Начало работы</b><span className="muted small">{done} из {steps.length}</span>
      <ol>
        {steps.map((s) => (
          <li key={s.id} className={s.done ? "done" : ""}>
            {s.done ? <span><span aria-hidden>✓</span> {s.title}</span> : canWrite || s.id === "formulas" ? <Link to={s.to}>{s.title}</Link> : <span>{s.title}</span>}
          </li>
        ))}
      </ol>
    </section>
  );
}
