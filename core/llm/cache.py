"""LLM 응답 캐시 — 입력(모델·프롬프트·스키마) 해시가 같으면 API를 다시 부르지 않는다.

파일: data/processed/llm_cache/{sha256}.json
무료 등급의 일일 한도(예: 판단 모델 20회)를 아끼는 핵심 장치.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from core.config import ModelSpec


def cache_key(spec: ModelSpec, system: str, prompt: str, schema: dict | None) -> str:
    payload = json.dumps({"provider": spec.provider, "model": spec.name, "temperature": spec.temperature,
                          "system": system, "prompt": prompt, "schema": schema},
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class LLMCache:
    def __init__(self, folder: Path, enabled: bool = True):
        self.folder = folder
        self.enabled = enabled

    def get(self, key: str) -> dict | None:
        if not self.enabled:
            return None
        path = self.folder / f"{key}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def put(self, key: str, entry: dict) -> None:
        if not self.enabled:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        entry = {**entry, "saved_at": datetime.now().isoformat(timespec="seconds")}
        (self.folder / f"{key}.json").write_text(json.dumps(entry, ensure_ascii=False, indent=1),
                                                 encoding="utf-8")

    def invalidate(self, key: str) -> None:
        (self.folder / f"{key}.json").unlink(missing_ok=True)
