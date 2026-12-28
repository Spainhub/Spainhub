"""ИИ-помощник (DeepSeek). Правила:
 * только предлагает — ничего не применяет и не сохраняет; применяет человек (суперадминистратор) обычным путём;
 * в запрос уходят только агрегаты и названия (суммы, коды и названия статей, подписи показателей) — без токенов магазинов,
   логинов, названий магазинов и строк данных; на всякий случай текст проходит `scrub`;
 * каждое обращение пишется в журнал `ai_calls` (кто, зачем, сколько символов) — без самих текстов;
 * выключается настройкой `AI_ENABLED` (по умолчанию выключено) или отсутствием ключа."""
import json
import re
import uuid
from datetime import date

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import AccrualClass, AiCall

_TRANSPORT: httpx.AsyncBaseTransport | None = None            # подмена в тестах
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{24,}\b")                 # длинные «похожие на ключ» строки
SYSTEM = ("Ты помощник финансового аналитика маркетплейсов (Wildberries, Ozon). Отвечай по-русски, кратко и по делу. "
          "Ты только предлагаешь версии: не утверждай то, чего нет в данных, и прямо говори, чего не хватает для вывода.")


def scrub(s: str) -> str:
    return _TOKEN.sub("[…]", _EMAIL.sub("[email]", s))


def status_info() -> dict:
    cfg = get_settings()
    return {"enabled": bool(cfg.ai_enabled), "configured": bool(cfg.deepseek_api_key), "model": cfg.deepseek_model}


def ensure_enabled() -> None:
    cfg = get_settings()
    if not cfg.ai_enabled or not cfg.deepseek_api_key:
        raise HTTPException(503, "ИИ-помощник выключен: включите AI_ENABLED и задайте ключ DeepSeek на сервере")


async def chat(db: AsyncSession, *, user_id: uuid.UUID | None, org_id: uuid.UUID | None, feature: str, prompt: str, json_mode: bool = False) -> str:
    ensure_enabled()
    cfg = get_settings()
    prompt = scrub(prompt)[: cfg.ai_max_prompt_chars]
    body = {"model": cfg.deepseek_model, "temperature": 0.2, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    err, out = None, ""
    try:
        async with httpx.AsyncClient(base_url=cfg.deepseek_base_url, timeout=cfg.ai_timeout_seconds, transport=_TRANSPORT) as c:
            r = await c.post("/chat/completions", json=body, headers={"Authorization": f"Bearer {cfg.deepseek_api_key}"})
        if r.status_code != 200:
            err = f"HTTP {r.status_code}"
        else:
            out = (r.json().get("choices") or [{}])[0].get("message", {}).get("content") or ""
            if not out:
                err = "пустой ответ"
    except httpx.HTTPError as e:
        err = type(e).__name__
    db.add(AiCall(user_id=user_id, organization_id=org_id, feature=feature, model=cfg.deepseek_model, status="error" if err else "ok",
                  prompt_chars=len(prompt), response_chars=len(out), error=err))
    if err:
        await db.commit()                                      # ошибка — исключение, транзакция откатится; запись о сбое сохраняем заранее
        raise HTTPException(502, f"ИИ-помощник недоступен ({err}). Попробуйте позже")
    await db.flush()
    return out


async def usage(db: AsyncSession) -> dict:
    n24, last = (await db.execute(text("SELECT count(*), max(created_at) FROM ai_calls WHERE created_at > now() - interval '24 hours'"))).one()
    err = (await db.execute(select(AiCall.error).where(AiCall.status == "error").order_by(AiCall.id.desc()).limit(1))).scalar_one_or_none()
    return {"calls_24h": int(n24), "last_call": last.isoformat() if last else None, "last_error": err}


def _num(x) -> str:
    return f"{x:.2f}" if x is not None else "—"


def explain_prompt(report: dict, d1: date, d2: date) -> str:
    """Расхождения одной сводки: только подписи правил и суммы. Магазин, юрлицо и идентификаторы отчёта не передаются."""
    rows = []
    for i in report["items"]:
        rows.append(f"- {i['title']}: у маркетплейса {_num(i['marketplace'])}, у нас {_num(i['ours'])}, разница {_num(i['diff'])} ({'совпало' if i['status'] == 'ok' else 'РАСХОЖДЕНИЕ'})")
    return (f"Сверка итогов маркетплейса с нашими данными за период {d1.isoformat()} — {d2.isoformat()}.\n" + "\n".join(rows) +
            "\n\nОбъясни вероятные причины расхождений (учёт по датам, возвраты, комиссия, округление, неназначенные статьи, неполная загрузка), "
            "укажи, что проверить в первую очередь, и какие данные помогли бы уточнить вывод. Не более 8 пунктов.")


async def unmapped_lines(db: AsyncSession, org_id: uuid.UUID | None, limit: int = 60) -> list[dict]:
    org = "AND l.organization_id = :org" if org_id else ""
    rows = (await db.execute(text(f"""
        SELECT l.line_code, min(t.name), min(t.description), count(*), coalesce(sum(l.amount), 0)
        FROM accrual_lines l
        LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code
        LEFT JOIN accrual_types t ON t.marketplace = l.marketplace AND t.type_id = l.type_id
        WHERE l.marketplace = 'ozon' AND m.class_code IS NULL {org}
        GROUP BY l.line_code ORDER BY abs(coalesce(sum(l.amount), 0)) DESC LIMIT :lim"""), {"lim": limit, **({"org": org_id} if org_id else {})})).all()
    return [{"line_code": c, "name": n, "description": (d or "")[:300], "lines": int(k), "amount": str(a)} for c, n, d, k, a in rows]


def mapping_prompt(lines: list[dict], classes: list[dict]) -> str:
    cl = "\n".join(f"- {c['code']}: {c['title']}" + (f" ({c['note']})" if c.get("note") else "") for c in classes)
    ls = "\n".join(f"- {x['line_code']}: {x['name'] or 'без названия'}; {x['description']}; строк {x['lines']}, сумма {x['amount']}" for x in lines)
    return (f"Статьи управленческого учёта:\n{cl}\n\nСтроки начислений Ozon без статьи:\n{ls}\n\n"
            'Для каждой строки, в которой ты уверен, предложи одну статью из списка. Ответь JSON: {"suggestions":[{"line_code":"...","class_code":"...","reason":"кратко"}]}. '
            "Если не уверен — строку не включай. Используй только коды статей из списка.")


async def suggest_mapping(db: AsyncSession, *, user_id: uuid.UUID | None, org_id: uuid.UUID | None) -> dict:
    ensure_enabled()
    classes = [{"code": c.code, "title": c.title, "note": c.note} for c in (await db.execute(select(AccrualClass).order_by(AccrualClass.position, AccrualClass.code))).scalars()]
    if not classes:
        raise HTTPException(422, "Сначала создайте статьи начислений")
    lines = await unmapped_lines(db, org_id)
    if not lines:
        return {"suggestions": [], "unmapped": 0}
    raw = await chat(db, user_id=user_id, org_id=org_id, feature="accrual_mapping", prompt=mapping_prompt(lines, classes), json_mode=True)
    try:
        items = json.loads(raw).get("suggestions", [])
    except (ValueError, AttributeError):
        raise HTTPException(502, "ИИ вернул ответ не в том формате. Повторите запрос")
    known, by_code = {c["code"] for c in classes}, {x["line_code"]: x for x in lines}
    out = []
    for s in items if isinstance(items, list) else []:
        if isinstance(s, dict) and s.get("line_code") in by_code and s.get("class_code") in known:          # выдуманные строки и статьи отбрасываем
            out.append({"line_code": s["line_code"], "class_code": s["class_code"], "reason": str(s.get("reason") or "")[:300],
                        "name": by_code[s["line_code"]]["name"], "amount": by_code[s["line_code"]]["amount"], "lines": by_code[s["line_code"]]["lines"]})
    return {"suggestions": out, "unmapped": len(lines)}
