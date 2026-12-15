"""페르소나 로더 — personas/ 폴더의 *.md만 활성 페르소나로 등록.

md 형식:
    ---
    name: HR 인사 담당자        # 화면 표시 이름
    id: HR                       # 생략 시 파일명
    icon: 🧑‍💼                    # (선택) 탭 아이콘
    order: 1                     # (선택) 탭 순서
    owner: HR팀                  # (선택) 규칙 모드 액션 플랜의 기본 담당자
    focus: [saturation, allocation, report_missing]   # 사용할 지표 묶음 (아래 FOCUS_KEYS)
    output: [인력 배분 인사이트, 차주 액션 플랜]       # (선택) 화면 부제용
    ---
    # 역할 … # 판단 기준 … # 출력 형식 …              ← LLM 모드의 시스템 프롬프트

파일을 추가/삭제하는 것만으로 페르소나가 늘거나 줄어든다 (코드 수정 없음).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

# focus 키 → 의미 (engine.py가 이 키로 지표 묶음을 고른다)
FOCUS_KEYS: dict[str, str] = {
    "saturation": "인원별 월 M/M 포화도(과부하·여유) 및 향후 3개월 예측",
    "allocation": "과부하 인원 ↔ 같은 직무 여유 인원 재배치 후보, 직무별 가용 M/M",
    "report_missing": "주간보고 미제출·원문 확인 권장 문서",
    "schedule": "프로젝트 계획 대비 실적, 지연·보류 태스크",
    "issues": "보고서에 적힌 이슈·요청 사항",
    "conflicts": "개인/PM 보고 진척률 불일치",
    "delivery": "외부 고객 프로젝트 납기 리스크",
    "capacity": "직무별 가용 M/M (추가 수주·투입 여력)",
}

_FRONT_RE = re.compile(r"^﻿?---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


class Persona(BaseModel):
    id: str
    name: str
    icon: str = "🧭"
    order: int = 100                            # 탭 순서 (작을수록 앞, 같으면 파일명 순)
    owner: str | None = None
    focus: list[str] = Field(default_factory=list)
    output: list[str] = Field(default_factory=list)
    body: str                                   # frontmatter를 뺀 md 본문 = LLM 시스템 프롬프트
    file: str

    @property
    def owner_label(self) -> str:
        return self.owner or self.name


class PersonaError(ValueError):
    pass


def parse_persona(text: str, filename: str) -> Persona:
    m = _FRONT_RE.match(text)
    if not m:
        raise PersonaError(f"{filename}: 파일 맨 위에 '---'로 감싼 frontmatter가 필요합니다")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise PersonaError(f"{filename}: frontmatter YAML 오류 — {e}") from e
    if not isinstance(meta, dict):
        raise PersonaError(f"{filename}: frontmatter는 key: value 형식이어야 합니다")
    body = m.group(2).strip()
    if not body:
        raise PersonaError(f"{filename}: 본문(역할·판단 기준·출력 형식)이 비어 있습니다")

    focus = meta.get("focus") or []
    if isinstance(focus, str):
        focus = [f.strip() for f in focus.split(",")]
    unknown = [f for f in focus if f not in FOCUS_KEYS]
    if unknown:
        log.warning("%s: 알 수 없는 focus %s 무시 (사용 가능: %s)", filename, unknown, ", ".join(FOCUS_KEYS))
    focus = [f for f in focus if f in FOCUS_KEYS]
    if not focus:
        raise PersonaError(f"{filename}: focus에 사용할 지표를 하나 이상 지정하세요 ({', '.join(FOCUS_KEYS)})")

    output = meta.get("output") or []
    try:
        order = int(meta.get("order", 100))
    except (TypeError, ValueError):
        order = 100
    return Persona(id=str(meta.get("id") or Path(filename).stem), name=str(meta.get("name") or Path(filename).stem),
                   icon=str(meta.get("icon") or "🧭"), order=order, owner=meta.get("owner"), focus=focus,
                   output=[output] if isinstance(output, str) else list(output), body=body, file=filename)


def load_personas(folder: Path) -> tuple[list[Persona], list[str]]:
    """(활성 페르소나 목록, 로드 실패 메시지 목록). 파일명 순으로 정렬."""
    personas, errors, seen = [], [], set()
    if not folder.exists():
        return personas, [f"페르소나 폴더 없음: {folder}"]
    for path in sorted(folder.glob("*.md")):
        try:
            p = parse_persona(path.read_text(encoding="utf-8"), path.name)
        except (PersonaError, OSError, UnicodeDecodeError) as e:
            errors.append(str(e))
            log.warning("페르소나 로드 실패: %s", e)
            continue
        if p.id in seen:
            errors.append(f"{path.name}: id '{p.id}' 중복 — 건너뜀")
            continue
        seen.add(p.id)
        personas.append(p)
    personas.sort(key=lambda p: p.order)       # 안정 정렬: order가 같으면 파일명 순 유지
    return personas, errors
