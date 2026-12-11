"""把一句求职要求交给已配置的模型。程序只收下原句里出现过的字段。"""

from __future__ import annotations

import re
from pathlib import Path

from analyzer import chat_completions_url, parse_model_json
from config_store import ModelSettings, redact
from job_requirements import LEVEL_FIELDS, Requirements
from requirement_options import chat_reply


ROOT = Path(__file__).resolve().parent.parent
SKILL_PATH = ROOT / "skills" / "requirement-parse" / "SKILL.md"
LEVELS = {"必须满足", "优先考虑", "不限"}
TRIGGERS = {
    ("其他", "一线城市优先"): ("一线",),
    ("城市", "不限"): ("不限",),
    ("最早到岗", "尽快"): ("尽快", "随时"),
    ("用工类型", "实习"): ("实习",),
    ("用工类型", "校招"): ("校招",),
    ("用工类型", "全职"): ("全职", "社招"),
    ("公司规模", "人数不限"): ("人数不限", "规模不限", "公司大小不限"),
}


def load_skill() -> str:
    return SKILL_PATH.read_text(encoding="utf-8")


def grounded(utterance: str, key: str, value: str) -> bool:
    value = (value or "").strip()
    if not value or key not in LEVEL_FIELDS:
        return False
    triggers = TRIGGERS.get((key, value))
    if triggers is not None:
        return any(word in utterance for word in triggers)
    if key in ("人数下限", "人数上限", "每周天数"):
        return value.isdigit() and value in utterance
    if key == "城市":
        parts = [part for part in re.split(r"[、，,\s]+", value) if part]
        return bool(parts) and all(part in utterance for part in parts)
    compact = re.sub(r"\s+", "", value)
    return bool(compact) and compact in re.sub(r"\s+", "", utterance)


def parse_with_model(
    utterance: str,
    settings: ModelSettings,
    *,
    client=None,
) -> tuple[dict[str, tuple[str, str]], str]:
    skill = load_skill()
    url = chat_completions_url(settings.api_base_url)
    payload = {
        "model": settings.model.strip(),
        "temperature": 0,
        "messages": [
            {"role": "system", "content": skill},
            {"role": "user", "content": utterance.strip()},
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.api_key.strip()}",
        "Content-Type": "application/json",
    }
    own_client = client is None
    if own_client:
        import httpx

        client = httpx.Client(timeout=45.0)
    try:
        response = client.post(url, json=payload, headers=headers)
    except Exception as exc:
        raise RuntimeError("连接模型失败：" + redact(str(exc), settings.api_key)) from None
    finally:
        if own_client:
            client.close()
    if response.status_code >= 400:
        body = redact(response.text[:500], settings.api_key)
        raise RuntimeError(f"模型接口返回 {response.status_code}：{body}")
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except Exception as exc:
        raise RuntimeError("模型返回的格式无法读取。") from exc
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("模型没有返回文字。")
    data = parse_model_json(content)
    updates: dict[str, tuple[str, str]] = {}
    raw_updates = data.get("updates") if isinstance(data.get("updates"), list) else []
    for item in raw_updates:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        value = str(item.get("value") or "").strip()
        level = str(item.get("level") or "").strip()
        if level not in LEVELS:
            level = "优先考虑"
        if not grounded(utterance, key, value):
            continue
        updates[key] = (value, level)
    question = str(data.get("question") or "").strip().replace("\n", " ")
    if len(question) > 120:
        question = question[:120]
    return updates, question


def _fill_gaps(utterance: str, doc: Requirements, updates: dict[str, tuple[str, str]]) -> None:
    _reply, local = chat_reply(utterance, doc)
    for key, pair in local.items():
        if key not in updates:
            updates[key] = pair


def resolve_utterance(
    text: str,
    doc: Requirements,
    settings: ModelSettings | None = None,
    *,
    client=None,
) -> tuple[str, dict[str, tuple[str, str]], str]:
    utterance = text.strip()
    if settings is None or not settings.enabled():
        reply, updates = chat_reply(utterance, doc)
        return reply, updates, ""
    try:
        updates, question = parse_with_model(utterance, settings, client=client)
    except Exception as exc:
        reply, updates = chat_reply(utterance, doc)
        note = "模型这次没有解析成，先按本机规则。" + redact(str(exc), settings.api_key)
        return note + reply, updates, ""
    if not updates and not question:
        reply, updates = chat_reply(utterance, doc)
        return "模型没有给出对得上原句的字段，先按本机规则。" + reply, updates, ""
    _fill_gaps(utterance, doc, updates)
    if not updates:
        return question, {}, question
    parts = [f"{key}是「{value}」" for key, (value, _level) in updates.items()]
    reply = "模型按这句整理，还没改已保存的要求：" + "，".join(parts) + "。"
    if question:
        reply += question
    return reply, updates, question
