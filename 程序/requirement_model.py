"""把一句求职要求交给已配置的模型。预览采用模型给出的字段。"""

from __future__ import annotations

from pathlib import Path

from analyzer import chat_completions_url, parse_model_json
from config_store import ModelSettings, redact
from job_requirements import LEVEL_FIELDS, Requirements
from requirement_options import chat_reply


ROOT = Path(__file__).resolve().parent.parent
SKILL_PATH = ROOT / "skills" / "requirement-parse" / "SKILL.md"
LEVELS = {"必须满足", "优先考虑", "不限"}


def load_skill() -> str:
    return SKILL_PATH.read_text(encoding="utf-8")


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
        if key not in LEVEL_FIELDS or not value:
            continue
        if level not in LEVELS:
            level = "优先考虑"
        updates[key] = (value, level)
    question = str(data.get("question") or "").strip().replace("\n", " ")
    if len(question) > 120:
        question = question[:120]
    return updates, question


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
        note = "模型这次没有解析成，预览不改。" + redact(str(exc), settings.api_key)
        return note, {}, ""
    if not updates and not question:
        return "模型没有给出字段，预览不改。", {}, ""
    if not updates:
        return question, {}, question
    parts = [f"{key}是「{value}」" for key, (value, _level) in updates.items()]
    reply = "模型按这句整理，还没改已保存的要求：" + "，".join(parts) + "。"
    if question:
        reply += question
    return reply, updates, question
