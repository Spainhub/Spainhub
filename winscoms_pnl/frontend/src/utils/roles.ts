import type { Role } from "../api/types";

/** Права в организации. admin назначает только администратор платформы; владелец организации выдаёт коллегам member или viewer. */
export const ROLE_LABEL: Record<Role, string> = { admin: "Администратор организации", member: "Участник", viewer: "Только просмотр" };
export const ROLE_HINT: Record<Role, string> = {
  admin: "Подключает магазины, управляет участниками, учётной политикой",
  member: "Просматривает отчёты, вносит расходы и себестоимость",
  viewer: "Только просмотр отчётов",
};
