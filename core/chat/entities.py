"""질문 문장에서 프로젝트 · 인력 · 월 · 페르소나를 찾는다 (규칙기반, LLM 없이 동작).

LLM 모드에서도 LLM이 고른 값을 검증·보정하는 데 쓴다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from core.models import HRData
from core.persona.loader import Persona

PROJECT_CODE_RE = re.compile(r"(?<![A-Za-z0-9])[Pp]\s?(\d{2})(?!\d)")
# 프로젝트명에서 식별력 없는 단어 (여러 프로젝트에 흔하거나 일반 질문에도 자주 나옴)
STOP_TOKENS = {"ai", "에이전트", "프로젝트", "고도화", "플랫폼", "시스템", "고객", "사내", "문서", "데이터",
               "어시스턴트", "개발"}
MONTH_RE = re.compile(r"(?:(\d{4})\s*[년.\-/]\s*)?(\d{1,2})\s*월")
ISO_MONTH_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})(?!\d)")
PERSONA_HINT_RE = re.compile(r"관점|입장|시각|페르소나|인사이트|액션\s*플랜|에서\s*보면|담당자로서")
PERSONA_ALIASES = {"HR": ["HR", "인사"], "PM": ["PM", "PMO", "프로젝트 관리"], "BU": ["BU", "영업", "사업"]}


@dataclass
class Entities:
    projects: list[str] = field(default_factory=list)      # 프로젝트 코드
    people: list[str] = field(default_factory=list)        # 이름
    month: str | None = None                                # YYYY-MM
    persona: str | None = None                              # 페르소나 id

    def empty(self) -> bool:
        return not (self.projects or self.people or self.month or self.persona)


def _nospace(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def find_projects(text: str, hr: HRData) -> list[str]:
    codes = {p.code for p in hr.projects}
    found = [f"P{m.group(1)}" for m in PROJECT_CODE_RE.finditer(text) if f"P{m.group(1)}" in codes]
    if found:
        return list(dict.fromkeys(found))
    q = _nospace(text)
    scored = []
    for p in hr.projects:
        tokens = [t for t in re.split(r"[\s·/()]+", p.name) if len(t) >= 2 and t.lower() not in STOP_TOKENS]
        hits = sum(_nospace(t) in q for t in tokens)
        if hits:
            scored.append((hits, q.find(_nospace(next(t for t in tokens if _nospace(t) in q))), p.code))
    if not scored:
        return []
    best = max(h for h, _, _ in scored)
    return [c for h, pos, c in sorted(scored, key=lambda x: x[1]) if h == best]


def find_people(text: str, hr: HRData) -> list[str]:
    found = [(text.find(e.name), e.name) for e in hr.employees if e.name in text]
    return [n for _, n in sorted(found)]


def find_month(text: str, base: date, months: list[str]) -> str | None:
    if re.search(r"이번\s*달|금월|당월|이달", text):
        return f"{base:%Y-%m}"
    if re.search(r"다음\s*달|익월|차월", text):
        y, m = (base.year + 1, 1) if base.month == 12 else (base.year, base.month + 1)
        return f"{y}-{m:02d}"
    if re.search(r"지난\s*달|전월", text):
        y, m = (base.year - 1, 12) if base.month == 1 else (base.year, base.month - 1)
        return f"{y}-{m:02d}"
    m = ISO_MONTH_RE.search(text)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = MONTH_RE.search(text)
    if not m:
        return None
    mon = int(m.group(2))
    if not 1 <= mon <= 12:
        return None
    if m.group(1):
        return f"{m.group(1)}-{mon:02d}"
    cands = [x for x in months if x.endswith(f"-{mon:02d}")]      # 데이터 기간 안의 해당 월 (기준일에 가까운 쪽)
    if cands:
        return min(cands, key=lambda x: abs((int(x[:4]) - base.year) * 12 + mon - base.month))
    return f"{base.year}-{mon:02d}"


def find_persona(text: str, personas: list[Persona]) -> str | None:
    if not PERSONA_HINT_RE.search(text):
        return None
    for p in personas:
        keys = PERSONA_ALIASES.get(p.id, []) + [p.id, p.name, p.name.split()[0]]
        if any(k and k in text for k in keys):
            return p.id
    return None


def extract(text: str, hr: HRData, base: date, months: list[str], personas: list[Persona]) -> Entities:
    return Entities(projects=find_projects(text, hr), people=find_people(text, hr),
                    month=find_month(text, base, months), persona=find_persona(text, personas))
