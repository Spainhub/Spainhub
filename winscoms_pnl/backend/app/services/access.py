"""Доступ к разделам личного кабинета: владелец (admin) выдаёт коллегам просмотр конкретных отчётов.

Раздел определяется по пути запроса /orgs/{id}/<путь>. Вспомогательные запросы (список магазинов, покрытие данных, настройки,
фильтры, участники) разделами не закрываются — на них строится интерфейс; закрыты отчёты и данные: dashboard, analytics, pnl,
reconciliation, costs, expenses. sections = NULL у участника — доступны все разделы; администратор кабинета видит всё."""
SECTIONS = ("dashboard", "analytics", "pnl", "reconciliation", "costs", "expenses")
POSITIONS = ("accountant", "director", "financier", "manager")           # бухгалтер, директор, финансист, менеджер — должность в компании
POSITION_TITLES = {"accountant": "Бухгалтер", "director": "Директор", "financier": "Финансист", "manager": "Менеджер"}

# префикс пути после /orgs/{id}/ → разделы, любой из которых даёт доступ (дашборд и аналитика читают один и тот же отчёт)
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reports/dashboard", ("dashboard", "analytics")),
    ("reports/overview", ("dashboard", "analytics")),
    ("bi", ("dashboard", "analytics")),
    ("reports/calculations", ("pnl",)),
    ("reports/pnl", ("pnl",)),
    ("reconciliation", ("reconciliation",)),
    ("costs", ("costs",)),
    ("manual-entries", ("expenses",)),
    ("manual-categories", ("expenses",)),
)


def sections_for(path: str) -> tuple[str, ...] | None:
    """Разделы, дающие доступ к пути; None — путь не закрыт разделами."""
    rest = path.split("/orgs/", 1)[-1].split("/", 1)[-1] if "/orgs/" in path else path
    for prefix, secs in _RULES:
        if rest == prefix or rest.startswith(prefix + "/"):
            return secs
    return None


def allowed(role: str, sections: list[str] | None, path: str) -> bool:
    need = sections_for(path)
    if need is None or role == "admin" or sections is None:
        return True
    return any(s in sections for s in need)
