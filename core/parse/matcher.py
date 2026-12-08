"""보고서 표현 ↔ HR 엑셀 엔티티(인력·프로젝트·태스크) 매칭.

보고서에는 '[P01]' 같은 코드 대신 '상담 플랫폼', '툴 연동'처럼 축약·변형된 표현이 섞여 있으므로
코드 정규식 → 퍼지 매칭(rapidfuzz) → 문맥 가산점(작성자 담당 태스크, 보고 기간 내 활성) 순으로 판단한다.
규칙 파서와 LLM 파서(결과 검증용)가 함께 사용한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from rapidfuzz import fuzz

from core.models import Employee, HRData, Task

PROJECT_CODE_RE = re.compile(r"\bP\d{2}\b")
TASK_ID_RE = re.compile(r"\bP\d{2}-T\d{2}\b")
_PUNCT_RE = re.compile(r"[·/,()\[\]\-:_]+")

PROJECT_THRESHOLD = 0.60
TASK_THRESHOLD = 0.55


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", s)).strip().lower()


def similarity(a: str, b: str) -> float:
    """짧은 축약 표현도 잡도록 token_set과 partial 비율 중 큰 값(0~1)."""
    a, b = _clean(a), _clean(b)
    if not a or not b:
        return 0.0
    return max(fuzz.token_set_ratio(a, b), fuzz.partial_ratio(a, b)) / 100


@dataclass
class Match:
    id: str | None
    score: float


class Matcher:
    def __init__(self, hr: HRData):
        self.hr = hr
        self.employees = {e.emp_id: e for e in hr.employees}
        self.by_name = {e.name: e for e in hr.employees}
        self.projects = {p.code: p for p in hr.projects}
        self.tasks = {t.task_id: t for t in hr.tasks}

    # --- 인력 ------------------------------------------------------------------
    def employee_by_name(self, name: str | None) -> Employee | None:
        return self.by_name.get(name.strip()) if name else None

    def employees_in(self, text: str) -> list[Employee]:
        """텍스트에 등장하는 직원 이름 (등장 순서)."""
        found = [(text.find(n), e) for n, e in self.by_name.items() if n in text]
        return [e for _, e in sorted(found, key=lambda x: x[0])]

    # --- 프로젝트 --------------------------------------------------------------
    def project(self, ref: str | None) -> Match:
        if not ref:
            return Match(None, 0.0)
        m = PROJECT_CODE_RE.search(ref)
        if m and m.group(0) in self.projects:
            return Match(m.group(0), 1.0)
        scored = sorted(((similarity(ref, p.name), c) for c, p in self.projects.items()), reverse=True)
        best, code = scored[0]
        if best < PROJECT_THRESHOLD:
            return Match(None, best)
        margin = best - scored[1][0] if len(scored) > 1 else best
        return Match(code, best if margin >= 0.1 else best * 0.8)

    # --- 태스크 ----------------------------------------------------------------
    def task(self, text: str, project: str | None = None, author_id: str | None = None,
             period: tuple[date, date] | None = None) -> Match:
        m = TASK_ID_RE.search(text)
        if m and m.group(0) in self.tasks:
            return Match(m.group(0), 1.0)

        candidates = [t for t in self.hr.tasks if project is None or t.project_code == project]
        if not candidates:
            return Match(None, 0.0)
        scored = sorted(((self._task_score(t, text, author_id, period), t.task_id) for t in candidates),
                        reverse=True)
        best, tid = scored[0]
        if best < TASK_THRESHOLD:
            return Match(None, best)
        margin = best - scored[1][0] if len(scored) > 1 else 1.0
        return Match(tid, min(1.0, best) if margin >= 0.05 else best * 0.75)

    @staticmethod
    def _task_score(t: Task, text: str, author_id: str | None, period: tuple[date, date] | None) -> float:
        score = similarity(text, t.name)
        if author_id and t.assignee_id == author_id:
            score += 0.15                                     # 본인 담당 태스크 우선
        if period:
            start, end = period
            if t.start > end:
                score -= 0.20                                 # 아직 시작 전 태스크는 감점
            elif t.end >= start - timedelta(days=30):
                score += 0.05                                 # 보고 기간에 활성인 태스크 가점
        return score
