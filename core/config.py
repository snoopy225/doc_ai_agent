"""config.yaml + .env 로딩.

사용 예:
    from core.config import load_config
    cfg = load_config()
    cfg.llm.role_available("parsing")   # 키가 있고 LLM이 켜져 있으면 True
"""
from __future__ import annotations

import os
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]          # doc_ai_agent_v1/
DEFAULT_CONFIG = ROOT / "config.yaml"

Role = Literal["parsing", "reasoning"]


class PathsConfig(BaseModel):
    hr_excel: Path
    reports: Path
    personas: Path
    processed: Path

    def resolved(self) -> "PathsConfig":
        """상대경로를 프로젝트 루트(doc_ai_agent_v1/) 기준 절대경로로 변환."""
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


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    """기본 config.yaml을 한 번만 읽어 재사용."""
    return load_config()
