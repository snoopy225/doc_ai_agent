"""config.yaml + .env 로딩.

사용 예:
    from core.config import load_config
    cfg = load_config()
    cfg.llm.role_available("parsing")   # 키가 있고 LLM이 켜져 있으면 True
"""
from __future__ import annotations

import os
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]          # doc_ai_agent/
DEFAULT_CONFIG = ROOT / "config.yaml"

Role = Literal["parsing", "reasoning", "chat"]
ROLE_LABEL = {"parsing": "파싱", "reasoning": "판단", "chat": "챗봇"}


class PathsConfig(BaseModel):
    hr_excel: Path
    reports: Path
    personas: Path
    processed: Path

    def resolved(self) -> "PathsConfig":
        """상대경로를 프로젝트 루트(doc_ai_agent/) 기준 절대경로로 변환."""
        return PathsConfig(**{k: (v if v.is_absolute() else ROOT / v) for k, v in self})


class ProviderSpec(BaseModel):
    api_key_env: str
    base_url: str | None = None


class ModelSpec(BaseModel):
    provider: str
    name: str
    rpm: int | None = None
    rpd: int | None = None
    temperature: float = 0.0
    max_output_tokens: int = 4096


class LLMConfig(BaseModel):
    enabled: bool = True
    mode: Literal["rule_only", "llm_only", "hybrid"] = "hybrid"
    hybrid_confidence_threshold: float = 0.7
    cache: bool = True
    persona_insights: bool = True
    providers: dict[str, ProviderSpec] = Field(default_factory=dict)
    models: dict[str, ModelSpec] = Field(default_factory=dict)
    fallback_chain: list[ModelSpec] = Field(default_factory=list)
    on_quota_exceeded: Literal["fallback_rule", "wait"] = "fallback_rule"
    max_retries: int = 3

    def api_key(self, provider: str) -> str | None:
        spec = self.providers.get(provider)
        if spec is None:
            return None
        return os.getenv(spec.api_key_env) or None

    def role_available(self, role: Role) -> bool:
        """해당 역할에 LLM을 실제로 쓸 수 있는지 (on + rule_only 아님 + 키 존재)."""
        if not self.enabled or self.mode == "rule_only":
            return False
        spec = self.models.get(role)
        return spec is not None and self.api_key(spec.provider) is not None


class SaturationConfig(BaseModel):
    low: float = 0.75
    high: float = 1.0


class ProgressConfig(BaseModel):
    warn_gap: float = 0.10
    delay_gap: float = 0.20
    report_priority: Literal["personal", "pm", "latest"] = "personal"


class AppConfig(BaseModel):
    base_date: date
    paths: PathsConfig
    llm: LLMConfig
    saturation: SaturationConfig = SaturationConfig()
    progress: ProgressConfig = ProgressConfig()


def load_config(path: str | Path | None = None) -> AppConfig:
    load_dotenv(ROOT / ".env", override=False)
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    with open(cfg_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    cfg = AppConfig.model_validate(raw)
    cfg.paths = cfg.paths.resolved()
    return cfg


_LLM_SWITCH_RE = re.compile(r"^(  (enabled|mode):\s*)(\S+)(\s*)(#.*)?$")
LLM_MODES = ("rule_only", "llm_only", "hybrid")


def save_llm_switch(enabled: bool, mode: str, path: str | Path | None = None) -> None:
    """config.yaml의 llm.enabled / llm.mode 값만 바꾼다 (주석·정렬은 그대로 둠)."""
    if mode not in LLM_MODES:
        raise ValueError(f"mode는 {LLM_MODES} 중 하나여야 합니다: {mode}")
    path = Path(path) if path else DEFAULT_CONFIG
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    values = {"enabled": "true" if enabled else "false", "mode": mode}
    in_llm, done = False, set()
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if body and not body[0].isspace():
            in_llm = body.startswith("llm:")
            continue
        m = _LLM_SWITCH_RE.match(body) if in_llm else None
        if not m or m.group(2) in done:
            continue
        key = m.group(2)
        old = m.group(3) + m.group(4)
        new = values[key]
        pad = " " * max(1, len(old) - len(new)) if m.group(5) else ""
        lines[i] = m.group(1) + new + pad + (m.group(5) or "") + line[len(body):]
        done.add(key)
    if done != set(values):
        raise ValueError(f"config.yaml의 llm 블록에서 {set(values) - done} 항목을 찾지 못했습니다")
    text = "".join(lines)
    AppConfig.model_validate(yaml.safe_load(text))           # 깨진 설정은 저장하지 않음
    path.write_text(text, encoding="utf-8")


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    """기본 config.yaml을 한 번만 읽어 재사용."""
    return load_config()
