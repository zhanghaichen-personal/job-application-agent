"""本机配置与界面记忆。密钥只写入配置文件，不写进源码。"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ModelSettings:
    api_base_url: str = "https://api.openai.com/v1"
    model: str = ""
    api_key: str = ""

    def enabled(self) -> bool:
        return bool(self.api_key.strip() and self.model.strip() and self.api_base_url.strip())


def redact(text: str, secret: str = "") -> str:
    if not text:
        return ""
    out = text
    if secret:
        out = out.replace(secret, "***")
    out = re.sub(r"sk-[A-Za-z0-9_\-]{6,}", "sk-***", out)
    out = re.sub(r"(?i)bearer\s+[A-Za-z0-9._\-]{6,}", "Bearer ***", out)
    return out


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        return {}
    except OSError:
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def load_model_settings(path: Path) -> ModelSettings:
    raw = _read_json(path)
    base = raw.get("api_base_url") if isinstance(raw.get("api_base_url"), str) else ""
    model = raw.get("model") if isinstance(raw.get("model"), str) else ""
    key = raw.get("api_key") if isinstance(raw.get("api_key"), str) else ""
    return ModelSettings(
        api_base_url=base.strip() or "https://api.openai.com/v1",
        model=model.strip(),
        api_key=key.strip(),
    )


def save_model_settings(path: Path, settings: ModelSettings) -> None:
    raw = _read_json(path)
    raw.update(
        {
            "api_base_url": settings.api_base_url.strip(),
            "model": settings.model.strip(),
            "api_key": settings.api_key.strip(),
        }
    )
    _write_json(path, raw)


def load_ui_state(path: Path) -> dict:
    raw = _read_json(path)
    experience = raw.get("experience_path") if isinstance(raw.get("experience_path"), str) else ""
    rules = raw.get("rules_path") if isinstance(raw.get("rules_path"), str) else ""
    requirements = raw.get("requirements_path") if isinstance(raw.get("requirements_path"), str) else ""
    return {
        "experience_path": experience,
        "rules_path": rules,
        "requirements_path": requirements,
    }


def save_ui_state(
    path: Path,
    experience_path: str,
    rules_path: str,
    requirements_path: str = "",
) -> None:
    raw = _read_json(path)
    raw["experience_path"] = experience_path
    raw["rules_path"] = rules_path
    raw["requirements_path"] = requirements_path
    _write_json(path, raw)
