"""Устойчивость к изменению структуры отчётов: поле читается по точному имени, затем по псевдониму, заданному администратором
(маркетплейс переименовал колонку), затем по «нормализованному» имени (регистр, подчёркивания и пробелы не важны:
retail_amount = retailAmount = RetailAmount)."""
import re

_ALIASES: dict[str, dict[str, list[str]]] = {}       # маркетплейс → {каноническое имя → [псевдонимы]}


def set_aliases(rows: list[tuple[str, str, str]]) -> None:
    """rows: (marketplace, canonical, alias). Вызывается сервисом нормализации перед пакетом."""
    out: dict[str, dict[str, list[str]]] = {}
    for mp, canonical, alias in rows:
        out.setdefault(mp, {}).setdefault(canonical, []).append(alias)
    _ALIASES.clear()
    _ALIASES.update(out)


def norm_key(k: object) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", str(k).lower())


class Lookup:
    """Чтение значений из строки отчёта с учётом псевдонимов и нормализованных имён."""

    def __init__(self, payload: dict, marketplace: str) -> None:
        self.p, self.mp = payload, marketplace
        self._n: dict[str, object] | None = None

    def get(self, key: str):
        p = self.p
        if key in p:
            return p[key]
        for a in _ALIASES.get(self.mp, {}).get(key, ()):
            if a in p:
                return p[a]
        if self._n is None:
            self._n = {}
            for k, v in p.items():
                self._n.setdefault(norm_key(k), v)
        return self._n.get(norm_key(key))
