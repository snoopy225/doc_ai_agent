"""규칙기반 보고서 파서 (정규식 + 키워드 사전 + 퍼지 매칭).

LLM 없이 동작하는 기본 파서. 항목마다 confidence를 매겨 hybrid 모드에서
LLM 재처리 여부를 판단하는 근거로 쓴다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean

from core.ingest.report_loader import RawReport
from core.models import ParsedReport, Period, ReportItem, ReportType, TaskStatus
from core.parse.matcher import TASK_ID_RE, Matcher

# ---------------------------------------------------------------------------
# 키워드 사전 — 현장 표현이 늘어나면 여기만 보강
# ---------------------------------------------------------------------------
# (패턴, 진척률, 신뢰도) — 위에서부터 먼저 매칭
PROGRESS_KEYWORDS: list[tuple[str, float, float]] = [
    (r"미착수|착수\s*준비|착수\s*전", 0.0, 0.8),
    (r"(개발|작업|마무리)?\s*완료(?!\s*후)|종료|100\s*%", 1.0, 0.85),
    (r"거의\s*(다|마무리|완료)|마무리\s*(작업|단계)|막바지", 0.9, 0.6),
    (r"절반|반\s*정도|50\s*%\s*내외", 0.5, 0.6),
    (r"초기\s*단계|이번\s*주\s*착수|착수", 0.05, 0.5),
]
STATUS_KEYWORDS: list[tuple[str, TaskStatus]] = [
    (r"보류|홀드|hold", TaskStatus.ON_HOLD),
    (r"지연|순연|밀림|밀리|늦어|늦춰|더딤|더디|차질|지체", TaskStatus.DELAYED),
]
NO_CONTENT = re.compile(r"^(없음|특이사항\s*없음|해당\s*없음|-)$")

# 섹션 제목 → 섹션 종류
SECTION_PATTERNS: list[tuple[str, str]] = [
    (r"금주\s*실적|이번\s*주\s*실적|오늘\s*한\s*일|금일\s*실적|태스크\s*현황|진행\s*현황", "done"),
    (r"차주\s*계획|다음\s*주\s*계획|내일\s*할\s*일|익일\s*계획", "plan"),
    (r"이슈|요청|리스크", "issue"),
    (r"총평|요약|종합", "summary"),
]

DATE_RANGE_RE = re.compile(
    r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s*(?:\([월화수목금토일]\))?\s*[~\-–]\s*"
    r"(?:(\d{4})[.\-/])?(\d{1,2})[.\-/](\d{1,2})")
DATE_RE = re.compile(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})")
FILE_DATE_RE = re.compile(r"(20\d{2})(\d{2})(\d{2})")
PCT_ARROW_RE = re.compile(r"(\d{1,3})\s*%\s*(?:→|->|에서)\s*(\d{1,3})\s*%")
PCT_RE = re.compile(r"(\d{1,3})\s*%")
# PM 표 한 줄: 태스크ID … 진척률% 상태 (txt는 '|' 구분, pdf는 공백 구분)
PM_ROW_RE = re.compile(r"(P\d{2}-T\d{2})\s*\|?\s*(.+?)\s*\|?\s*(\d{1,3})\s*%\s*\|?\s*(진행|완료|지연|보류|미착수)")
# 개인 보고 한 줄: [프로젝트] 태스크 : 진척 표현   /   프로젝트별칭 - 태스크 : 진척 표현
ITEM_RE = re.compile(r"^(?:(?P<ref1>\[[^\]]+\])|(?P<ref2>[^:\[\]]+?)\s+-\s+)?\s*(?P<task>[^:]+?)\s*:\s*(?P<rest>.+)$")


@dataclass
class _Sections:
    header: list[str] = field(default_factory=list)
    done: list[str] = field(default_factory=list)
    plan: list[str] = field(default_factory=list)
    issue: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 공개 함수
# ---------------------------------------------------------------------------
def parse_report(raw: RawReport, matcher: Matcher) -> ParsedReport:
    text = raw.text
    rtype = detect_type(raw.filename, text)
    sections = split_sections(text)
    author = detect_author(text, raw.filename, matcher, rtype)
    author_emp = matcher.employee_by_name(author)
    period, period_conf = detect_period(text, raw.filename, rtype)
    project = None
    if rtype == ReportType.PM_WEEKLY:
        project = matcher.project(" ".join(sections.header[:2]) or raw.filename).id

    if rtype == ReportType.PM_WEEKLY:
        items = _parse_pm_rows(sections.done or text.splitlines())
    else:
        items = _parse_personal_items(sections.done, matcher, author_emp.emp_id if author_emp else None,
                                      (period.start, period.end))
        _attach_next_plans(items, sections.plan, matcher, author_emp.emp_id if author_emp else None, period)

    # 이슈는 글머리 기호 줄만 (메일 맺음말 '감사합니다.' 등 제외)
    issues = [_strip_bullet(l) for l in sections.issue if BULLET_RE.match(l)]
    issues = [i for i in issues if i and not NO_CONTENT.match(i)]
    summary = " ".join(_strip_bullet(l) for l in sections.summary).strip() or None

    # 실적 섹션에 내용이 있는데 항목으로 못 읽은 줄이 있으면 신뢰도 하락 → hybrid에서 LLM 재처리 대상
    done_content = [l for l in sections.done if not NO_CONTENT.match(_strip_bullet(l))]
    if items:
        item_conf = mean(i.confidence for i in items)
        if rtype != ReportType.PM_WEEKLY and len(done_content) > len(items):
            item_conf *= 0.8
    else:
        # 읽지 못한 자유서술 vs 정말로 실적 없음.
        # 섹션 제목을 하나도 못 찾았는데 본문이 있으면(줄글·RE: 메일 등) '실적 없음'으로 단정하지 않는다
        # 섹션 제목 앞에 글머리 항목이 남아 있어도(인식 못 한 '금주' 같은 제목) 마찬가지
        no_sections = not (sections.done or sections.plan or sections.issue or sections.summary)
        body = _body_lines(sections.header)
        unread_body = (no_sections and len(body) >= 2) or any(BULLET_RE.match(l) for l in body)
        item_conf = 0.4 if (done_content or unread_body) else 0.9
    doc_conf = round(min(item_conf, period_conf, 1.0 if author_emp else 0.5), 3)
    return ParsedReport(source_file=raw.filename, report_type=rtype, author=author, project=project,
                        period=period, items=items, issues=issues,
                        requests=[i for i in issues if "요청" in i], summary=summary,
                        parser="rule", confidence=doc_conf)


# ---------------------------------------------------------------------------
# 문서 수준 판별
# ---------------------------------------------------------------------------
def detect_type(filename: str, text: str) -> ReportType:
    head = filename + "\n" + "\n".join(text.splitlines()[:6])
    if re.search(r"PM\s*주간|프로젝트\s*주간|태스크\s*현황", head + text[:500]):
        return ReportType.PM_WEEKLY
    if re.search(r"일일\s*보고|일일보고|daily", head, re.I):
        return ReportType.PERSONAL_DAILY
    return ReportType.PERSONAL_WEEKLY


def detect_author(text: str, filename: str, matcher: Matcher, rtype: ReportType) -> str | None:
    patterns = [r"작성자\s*[:：]\s*([가-힣]{2,4})", r"From\s*:\s*([가-힣]{2,4})", r"/\s*([가-힣]{2,4})\s*(?:\(|$)"]
    for pat in patterns:
        m = re.search(pat, text, re.M)
        if m and matcher.employee_by_name(m.group(1)):
            return m.group(1)
    # 헤더 → 파일명 순으로 직원 이름 탐색
    for src in ("\n".join(text.splitlines()[:6]), filename):
        found = matcher.employees_in(src)
        if found:
            return found[0].name
    return None


def detect_period(text: str, filename: str, rtype: ReportType) -> tuple[Period, float]:
    head = "\n".join(text.splitlines()[:8])
    m = DATE_RANGE_RE.search(head)
    if m:
        y1, m1, d1, y2, m2, d2 = m.groups()
        start = date(int(y1), int(m1), int(d1))
        end = date(int(y2 or y1), int(m2), int(d2))
        if end < start:                                   # 12.28 ~ 01.03 처럼 해를 넘김
            end = end.replace(year=end.year + 1)
        return Period(start=start, end=end), 1.0
    m = DATE_RE.search(head)
    if m:
        d = date(*map(int, m.groups()))
        return _period_from_day(d, rtype), 0.9
    m = FILE_DATE_RE.search(filename)
    if m:
        return _period_from_day(date(*map(int, m.groups())), rtype), 0.7
    today = date.today()
    return _period_from_day(today, rtype), 0.3


def _period_from_day(d: date, rtype: ReportType) -> Period:
    if rtype == ReportType.PERSONAL_DAILY:
        return Period(start=d, end=d)
    monday = d - timedelta(days=d.weekday())
    return Period(start=monday, end=monday + timedelta(days=4))


def split_sections(text: str) -> _Sections:
    s = _Sections()
    current = "header"
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        heading = _section_of(stripped)
        if heading:
            current = heading
            continue
        getattr(s, current).append(stripped)
    return s


HEADING_PREFIX_RE = re.compile(r"^[■□●◆▶#\[(]*\s*(?:\d+\s*[.)])?\s*")
BULLET_RE = re.compile(r"^\s*(?:[-•*·▶]|\d+[.)])\s*")


def _section_of(line: str) -> str | None:
    # 제목 줄: '1. 금주 실적', '■ 오늘 한 일', '[이슈]' 등 — 키워드가 줄 맨 앞(기호 제외)에 와야 함
    if line.startswith("-") or len(line) > 25:
        return None
    core = HEADING_PREFIX_RE.sub("", line)
    for pat, name in SECTION_PATTERNS:
        if re.match(pat, core):
            return name
    return None


# ---------------------------------------------------------------------------
# 항목 파싱
# ---------------------------------------------------------------------------
def _strip_bullet(line: str) -> str:
    return BULLET_RE.sub("", line).strip()


# 메일 헤더·인사말 등 본문이 아닌 줄
META_LINE_RE = re.compile(r"^(?:From|To|Cc|Date|Subject|제목|작성자?|보고기간|프로젝트\s*기간)\s*[:：]|"
                          r"^-+\s*Original Message|^(?:감사합니다|.{2,4}\s*드림|팀장님)\W*$", re.I)


def _body_lines(lines: list[str]) -> list[str]:
    return [l for l in lines if not META_LINE_RE.search(l) and not NO_CONTENT.match(_strip_bullet(l))]


def parse_progress(text: str) -> tuple[float | None, float]:
    """진척 표현 → (진척률, 신뢰도). 숫자 표현을 키워드보다 우선한다."""
    m = PCT_ARROW_RE.search(text)
    if m:
        return min(int(m.group(2)), 100) / 100, 0.95
    m = PCT_RE.search(text)
    if m:
        return min(int(m.group(1)), 100) / 100, 0.9
    for pat, value, conf in PROGRESS_KEYWORDS:
        if re.search(pat, text):
            return value, conf
    return None, 0.0


def parse_status(text: str, progress: float | None) -> TaskStatus:
    for pat, status in STATUS_KEYWORDS:
        if re.search(pat, text, re.I):
            return status
    if progress is None:
        return TaskStatus.IN_PROGRESS
    if progress >= 1.0:
        return TaskStatus.DONE
    if progress == 0:
        return TaskStatus.NOT_STARTED
    return TaskStatus.IN_PROGRESS


def _parse_pm_rows(lines: list[str]) -> list[ReportItem]:
    items = []
    for line in lines:
        m = PM_ROW_RE.search(line)
        if not m:
            continue
        tid, name, pct, status = m.groups()
        items.append(ReportItem(project=tid[:3], task=tid, task_text=name.strip(" |"),
                                progress=int(pct) / 100, status=TaskStatus(status), confidence=0.95))
    return items


def _parse_personal_items(lines: list[str], matcher: Matcher, author_id: str | None,
                          period: tuple[date, date]) -> list[ReportItem]:
    items = []
    for raw in lines:
        line = _strip_bullet(raw)
        m = ITEM_RE.match(line)
        if not m:
            continue
        ref = (m.group("ref1") or m.group("ref2") or "").strip("[] ")
        task_text, rest = m.group("task").strip(), m.group("rest").strip()

        proj = matcher.project(ref) if ref else None
        project_code = proj.id if proj else None
        task = matcher.task(task_text, project_code, author_id, period)
        if task.id is None and project_code is None:          # 프로젝트 표기가 없으면 작성자 태스크 전체에서 탐색
            task = matcher.task(line, None, author_id, period)
        if task.id and project_code is None:
            project_code = task.id[:3]

        first_clause = rest.split(",")[0]                     # 진척 표현은 보통 첫 구절
        progress, p_conf = parse_progress(first_clause)
        if progress is None:
            progress, p_conf = parse_progress(rest)
        status = parse_status(rest, progress)

        conf = min(task.score if task.id else 0.2, p_conf if progress is not None else 0.3)
        if ref and proj and proj.id is None:
            conf *= 0.8                                       # 프로젝트 표기를 해석하지 못함
        items.append(ReportItem(project=project_code, task=task.id, task_text=task_text,
                                progress=progress, status=status, confidence=round(conf, 3)))
    return items


def _attach_next_plans(items: list[ReportItem], plan_lines: list[str], matcher: Matcher,
                       author_id: str | None, period: Period) -> None:
    by_task = {i.task: i for i in items if i.task}
    next_period = (period.end + timedelta(days=1), period.end + timedelta(days=7))
    for raw in plan_lines:
        line = _strip_bullet(raw)
        if not line or NO_CONTENT.match(line):
            continue
        tid = TASK_ID_RE.search(line)
        ref = re.match(r"^\[([^\]]+)\]|^([^:\[\]]+?)\s+-\s+", line)
        proj = matcher.project(ref.group(1) or ref.group(2)).id if ref else None
        body = line[ref.end():] if ref else line
        match = matcher.task(tid.group(0) if tid else body, proj, author_id, next_period)
        if match.id in by_task:
            item = by_task[match.id]
            item.next_plan = f"{item.next_plan}; {body}" if item.next_plan else body
