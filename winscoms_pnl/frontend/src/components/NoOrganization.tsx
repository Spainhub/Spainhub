import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Organization } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useAsync } from "../hooks";
import { Button, Card, EmptyState } from "./ui";

/** Нет личного кабинета. Обычному пользователю — подсказка; суперадминистратору — список кабинетов для просмотра (без изменений). */
export default function NoOrganization() {
  const { me, startView } = useAuth();
  const nav = useNavigate();
  const isPlatform = !!me?.user.is_platform_admin;
  const orgs = useAsync(() => api.get<Organization[]>("/admin/organizations"), [], isPlatform);

  if (!isPlatform) {
    return <EmptyState title="Вы пока не состоите ни в одном личном кабинете" hint="Попросите администратора добавить вас в личный кабинет." />;
  }
  return (
    <div className="narrow">
      <h1>Добро пожаловать в WINSCOMS</h1>
      <p className="muted">Вы вошли как суперадминистратор. Кабинеты клиентов создаются и настраиваются в разделе <Link to="/admin">«Администрирование»</Link>; здесь можно открыть любой кабинет в режиме просмотра.</p>
      <Card title="Личные кабинеты">
        {orgs.data && orgs.data.length === 0 && <p className="muted small">Кабинетов пока нет — создайте первый в «Администрировании».</p>}
        <ul className="plain-list">
          {orgs.data?.map((o) => (
            <li key={o.id} className="org-row"><b>{o.name}</b>
              <span className="row-actions"><Button className="sm" aria-label={`Открыть кабинет ${o.name}`} onClick={() => { startView({ id: o.id, name: o.name }); nav("/"); }}>Открыть кабинет</Button></span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
