"""Plotly 그림 생성 (Streamlit과 무관한 순수 함수 → 테스트·이미지 내보내기 가능)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

import plotly.graph_objects as go

from core.metrics.progress import ProgressPoint, ProjectMetric, TaskMetric
from core.metrics.saturation import MonthlyLoad
from core.models import Allocation, Employee
from dashboard.style import (AXIS, GRID, INK, INK_2, LABEL_ON, SATURATION, STATUS, TRACK, axis_style,
                             base_layout)

DAY_MS = 86_400_000


def _ms(start: date, end: date) -> int:
    """막대 길이: 종료일 포함."""
    return ((end - start).days + 1) * DAY_MS


def _dt(d: date) -> datetime:
    return datetime(d.year, d.month, d.day)


def _short(name: str, n: int = 16) -> str:
    return name if len(name) <= n else name[: n - 1] + "…"


def _base_line(fig: go.Figure, base: date, label: str = "기준일") -> None:
    fig.add_shape(type="line", x0=_dt(base), x1=_dt(base), y0=0, y1=1, yref="paper",
                  line=dict(color=INK, width=1.5))
    # 상단 월 눈금·막대와 겹치지 않도록 플롯 영역 바로 아래(하단 여백)에 표기
    fig.add_annotation(x=_dt(base), y=0, yref="paper", text=f"▲ {label} {base:%m/%d}", showarrow=False,
                       yanchor="top", yshift=-2, font=dict(size=11, color=INK))


def _legend_below(fig: go.Figure, gap_px: int = 24) -> None:
    """범례를 플롯 아래 gap_px 지점에 고정 (기준일 라벨과 겹치지 않도록 픽셀 단위로 계산)."""
    m = fig.layout.margin
    plot_h = fig.layout.height - (m.t or 0) - (m.b or 0)
    fig.update_layout(legend=dict(y=-gap_px / plot_h, yanchor="top"))


# ---------------------------------------------------------------------------
# 1. 개요: 프로젝트 진행도 (bullet — 실적 막대 + 계획 눈금)
# ---------------------------------------------------------------------------
def progress_bullet(projects: list[ProjectMetric]) -> go.Figure:
    labels = [f"{p.code} {_short(p.name, 18)}" for p in projects]
    colors = [STATUS[p.flag][0] for p in projects]
    hover = [f"<b>{p.code} {p.name}</b><br>상태: {STATUS[p.flag][1]} {p.flag}<br>"
             f"실적 {p.actual:.1%} · 계획 {p.planned:.1%} (차이 {p.gap * 100:+.1f}%p)<br>"
             f"일정 편차: {_slip(p.slip_days)} · SPI {p.spi if p.spi is not None else '-'}<br>"
             f"지연·보류 태스크 {p.n_delayed}/{p.n_tasks}" for p in projects]
    fig = go.Figure()
    fig.add_bar(y=labels, x=[1] * len(projects), orientation="h", marker_color=TRACK, width=0.55,
                hoverinfo="skip", showlegend=False)
    # 막대 색은 상태마다 다르므로 범례 대신 페이지 캡션 + 오른쪽 상태 라벨로 설명
    fig.add_bar(y=labels, x=[p.actual for p in projects], orientation="h", width=0.55, showlegend=False,
                marker=dict(color=colors, cornerradius=4), customdata=hover,
                hovertemplate="%{customdata}<extra></extra>")
    fig.add_scatter(y=labels, x=[p.planned for p in projects], mode="markers", showlegend=False,
                    marker=dict(symbol="line-ns", size=26, line=dict(width=3, color=INK)),
                    customdata=hover, hovertemplate="%{customdata}<extra></extra>")
    # 오른쪽 상태 라벨 (아이콘 + 글자 → 색에만 의존하지 않음)
    fig.add_scatter(y=labels, x=[1.03] * len(projects), mode="text", showlegend=False, hoverinfo="skip",
                    text=[f"{STATUS[p.flag][1]} {p.flag} {p.actual:.0%}"
                          + (f" · {_slip(p.slip_days)}" if p.slip_days and abs(p.slip_days) >= 7 else "")
                          for p in projects],
                    textposition="middle right", textfont=dict(color=INK, size=12))
    fig.update_layout(**base_layout(40 + 46 * len(projects), barmode="overlay", bargap=0.35,
                                    margin=dict(l=10, r=10, t=10, b=30)))
    fig.update_xaxes(**axis_style(range=[0, 1.62], tickvals=[0, 0.25, 0.5, 0.75, 1],
                                  tickformat=".0%", showgrid=True))
    fig.update_yaxes(**axis_style(autorange="reversed", showgrid=False))
    return fig


def _slip(days: int | None) -> str:
    if days is None:
        return "-"
    if days == 0:
        return "일정 일치"
    return f"{days}일 늦음" if days > 0 else f"{-days}일 앞섬"


# ---------------------------------------------------------------------------
# 2. 프로젝트·태스크 간트
# ---------------------------------------------------------------------------
def project_gantt(projects: list[ProjectMetric], tasks: list[TaskMetric], colors: dict[str, str],
                  base: date, show_tasks: bool = True) -> go.Figure:
    rows = []      # (label, start, end, actual, track_color, fill_color, hover, end_label)
    for p in projects:
        c = colors[p.code]
        rows.append((f"<b>{p.code} {_short(p.name, 20)}</b>", p.start, p.end, p.actual, _tint(c, 0.25), c,
                     f"<b>{p.code} {p.name}</b> (PM {p.pm})<br>{p.start} ~ {p.end}<br>"
                     f"실적 {p.actual:.1%} · 계획 {p.planned:.1%}<br>상태 {STATUS[p.flag][1]} {p.flag} · "
                     f"일정 편차 {_slip(p.slip_days)}",
                     f"{p.actual:.0%}"))
        if not show_tasks:
            continue
        for t in (t for t in tasks if t.project_code == p.code):
            icon = STATUS[t.flag][1] if t.flag in ("주의", "지연", "보류") else ""
            rows.append((f"{t.task_id} {_short(t.name, 18)} {icon}".rstrip(), t.start, t.end, t.actual,
                         GRID, STATUS[t.flag][0],
                         f"<b>{t.task_id} {t.name}</b><br>담당 {t.assignee} · {t.start} ~ {t.end}<br>"
                         f"실적 {t.actual:.0%} · 계획 {t.planned:.0%} · 상태 {STATUS[t.flag][1]} {t.flag}<br>"
                         f"일정 편차 {_slip(t.slip_days)}<br>출처: {t.source_file or '엑셀 기준값'}"
                         + (f"<br>⚠ 보고 충돌 {t.conflicts}건" if t.conflicts else ""),
                         f"{t.actual:.0%}" if t.flag in ("지연", "보류", "주의") else ""))
    labels = [r[0] for r in rows]
    fig = go.Figure()
    fig.add_bar(y=labels, base=[_dt(r[1]) for r in rows], x=[_ms(r[1], r[2]) for r in rows], orientation="h",
                marker=dict(color=[r[4] for r in rows], cornerradius=3), width=0.62, name="계획 기간",
                customdata=[r[6] for r in rows], hovertemplate="%{customdata}<extra></extra>",
                showlegend=False)
    fig.add_bar(y=labels, base=[_dt(r[1]) for r in rows], x=[_ms(r[1], r[2]) * r[3] for r in rows],
                orientation="h", marker=dict(color=[r[5] for r in rows], cornerradius=3), width=0.62,
                customdata=[r[6] for r in rows], hovertemplate="%{customdata}<extra></extra>",
                showlegend=False)
    # 선택적 직접 라벨: 프로젝트 행 + 주의/지연/보류 태스크만
    fig.add_scatter(y=labels, x=[_dt(r[2] + timedelta(days=3)) for r in rows], mode="text",
                    text=[r[7] for r in rows], textposition="middle right", hoverinfo="skip",
                    textfont=dict(size=11, color=INK_2), showlegend=False)
    for flag in ("완료", "정상", "주의", "지연", "보류", "예정"):        # 상태 범례
        fig.add_scatter(x=[None], y=[None], mode="markers", name=f"{STATUS[flag][1]} {flag}",
                        marker=dict(symbol="square", size=11, color=STATUS[flag][0]))
    _base_line(fig, base)
    fig.update_layout(**base_layout(110 + 26 * len(rows), barmode="overlay", bargap=0.3,
                                    margin=dict(l=10, r=20, t=30, b=70)))
    fig.update_xaxes(**axis_style(type="date", dtick="M1", tickformat="%y.%m", showgrid=True,
                                  side="top", ticklabelstandoff=4))
    fig.update_yaxes(**axis_style(range=[len(labels) - 0.5, -0.5], showgrid=False, categoryorder="array",
                                  categoryarray=labels))
    _legend_below(fig)
    return fig


def _tint(hex_color: str, alpha: float) -> str:
    """표면(흰색)과 섞은 옅은 색 — 계획 기간 트랙용."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    mix = lambda c: round(255 - (255 - c) * alpha)  # noqa: E731
    return f"#{mix(r):02x}{mix(g):02x}{mix(b):02x}"


# ---------------------------------------------------------------------------
# 3. 프로젝트 진행 추이 (계획 vs 실적, 2개 선 → 끝점 직접 라벨, 범례 생략)
# ---------------------------------------------------------------------------
def progress_trend(history: list[ProgressPoint], code: str, color: str) -> go.Figure:
    pts = sorted((h for h in history if h.project_code == code), key=lambda h: h.as_of)
    xs = [_dt(h.as_of) for h in pts]
    fig = go.Figure()
    series = (("계획", [h.planned for h in pts], "#9c9c9c"), ("실적", [h.actual for h in pts], color))
    # 끝점 라벨이 겹치면(차이 6%p 미만) 위·아래로 벌림
    close = bool(xs) and abs(series[0][1][-1] - series[1][1][-1]) < 0.06
    for name, ys, c in series:
        fig.add_scatter(x=xs, y=ys, mode="lines+markers", name=name, line=dict(width=2, color=c),
                        marker=dict(size=8, color=c, line=dict(width=2, color="#ffffff")),
                        hovertemplate=f"{name} %{{y:.1%}}<extra></extra>", showlegend=False)
        if xs:
            other = series[1][1][-1] if name == "계획" else series[0][1][-1]
            shift = (9 if ys[-1] >= other else -9) if close else 0
            fig.add_annotation(x=xs[-1], y=ys[-1], text=f"{name} {ys[-1]:.0%}", showarrow=False, xanchor="left",
                               xshift=10, yshift=shift, font=dict(color=INK, size=12))
    fig.update_layout(**base_layout(300, hovermode="x unified", margin=dict(l=10, r=80, t=20, b=30)))
    fig.update_xaxes(**axis_style(tickformat="%m/%d", showgrid=False, showspikes=True, spikecolor=AXIS,
                                  spikethickness=1, spikedash="solid", spikemode="across"))
    fig.update_yaxes(**axis_style(tickformat=".0%", rangemode="tozero"))
    return fig


# ---------------------------------------------------------------------------
# 4. 인원 × 월 포화도 히트맵
# ---------------------------------------------------------------------------
SAT_ORDER = ["미투입", "여유", "적정", "과부하"]


def saturation_heatmap(loads: list[MonthlyLoad], employees: list[Employee], months: list[str],
                       base_month: str, project_names: dict[str, str]) -> go.Figure:
    grid = {(l.emp_id, l.month): l for l in loads}
    ylabels = [f"{e.name} · {_job_short(e.job)}" for e in employees]
    z, text, hover = [], [], []
    for e in employees:
        zr, tr, hr = [], [], []
        for m in months:
            l = grid.get((e.emp_id, m))
            level = "미투입" if l is None or l.total_mm == 0 else l.level
            zr.append(SAT_ORDER.index(level))
            tr.append(f"{l.total_mm:g}" if l and l.total_mm else "")
            detail = "<br>".join(f"  {k} {project_names.get(k, '')[:14]}: {v:g}"
                                 for k, v in sorted((l.by_project if l else {}).items()))
            hr.append(f"<b>{e.name}</b> ({e.job}) · {m}<br>합계 <b>{(l.total_mm if l else 0):g} M/M</b> → "
                      f"{SAT_ICON_TXT[level]}{level}<br>{detail}")
        z.append(zr), text.append(tr), hover.append(hr)
    n = len(SAT_ORDER)
    scale = []
    for i, lv in enumerate(SAT_ORDER):                      # 계단형 이산 색상표
        scale += [[i / n, SATURATION[lv][0]], [(i + 1) / n, SATURATION[lv][0]]]
    xlabels = [f"{m[2:4]}.{m[5:]}" for m in months]

    def only(levels: tuple[int, ...]) -> list[list[str]]:
        return [[t if zv in levels else "" for t, zv in zip(tr, zr)] for tr, zr in zip(text, z)]

    # 바탕 층: 전체 셀 색 + 밝은 셀(미투입·여유) 글자
    fig = go.Figure(go.Heatmap(z=z, x=xlabels, y=ylabels, text=only((0, 1)), customdata=hover, zmin=-0.5,
                               zmax=n - 0.5, colorscale=scale, showscale=False, xgap=2, ygap=2,
                               texttemplate="%{text}", textfont=dict(color=SATURATION["여유"][1]),
                               hovertemplate="%{customdata}<extra></extra>"))
    # Heatmap은 trace당 글자색이 하나 → 진한 셀(적정·과부하)은 흰 글씨 층을 등급별로 덧그림
    for lv in ("적정", "과부하"):
        idx = SAT_ORDER.index(lv)
        fig.add_trace(go.Heatmap(z=[[1 if v == idx else None for v in row] for row in z], x=xlabels, y=ylabels,
                                 text=only((idx,)), colorscale=[[0, SATURATION[lv][0]], [1, SATURATION[lv][0]]],
                                 showscale=False, xgap=2, ygap=2, texttemplate="%{text}", hoverongaps=False,
                                 textfont=dict(color=SATURATION[lv][1]), customdata=hover,
                                 hovertemplate="%{customdata}<extra></extra>"))
    if base_month in months:                                 # 기준월 강조 테두리
        i = months.index(base_month)
        fig.add_shape(type="rect", x0=i - 0.5, x1=i + 0.5, y0=-0.5, y1=len(employees) - 0.5,
                      line=dict(color=INK, width=2))
        fig.add_annotation(x=i, y=-0.5, yref="y", text="기준월", showarrow=False, yanchor="bottom",
                           yshift=2, font=dict(size=11, color=INK))
    for lv in SAT_ORDER:                                     # 범례
        fig.add_scatter(x=[None], y=[None], mode="markers", name=_sat_legend(lv),
                        marker=dict(symbol="square", size=12, color=SATURATION[lv][0], line=dict(width=1, color=AXIS)))
    fig.update_layout(**base_layout(110 + 24 * len(employees), margin=dict(l=10, r=10, t=50, b=20)))
    fig.update_xaxes(**axis_style(side="top", showgrid=False, type="category"))
    fig.update_yaxes(**axis_style(autorange="reversed", showgrid=False, type="category"))
    fig.update_layout(legend=dict(y=-0.01, yanchor="top"))
    return fig


SAT_ICON_TXT = {"과부하": "▲ ", "여유": "▽ ", "적정": "", "미투입": ""}


def _sat_legend(level: str) -> str:
    return {"미투입": "미투입", "여유": "▽ 여유 (<0.75)", "적정": "적정 (0.75~1.0)",
            "과부하": "▲ 과부하 (>1.0)"}[level]


def _job_short(job: str) -> str:
    return {"AI에이전트 개발": "AI", "백엔드 개발": "BE", "프론트엔드 개발": "FE"}.get(job, job)


# ---------------------------------------------------------------------------
# 5. 인력 단위 간트 (사람 × 프로젝트 행, 연속 투입 구간을 막대로, 라벨 = M/M)
# ---------------------------------------------------------------------------
def _month_start(m: str) -> date:
    return date(int(m[:4]), int(m[5:]), 1)


def _month_end(m: str) -> date:
    d = _month_start(m)
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def _blocks(allocs: list[Allocation]) -> list[tuple[str, str, float]]:
    """같은 M/M이 이어지는 달을 하나의 구간으로 병합 → (시작월, 종료월, mm)."""
    out: list[tuple[str, str, float]] = []
    for a in sorted(allocs, key=lambda a: a.month):
        if out:
            s, e, mm = out[-1]
            prev_end = _month_end(e) + timedelta(days=1)
            if mm == a.mm and f"{prev_end:%Y-%m}" == a.month:
                out[-1] = (s, a.month, mm)
                continue
        out.append((a.month, a.month, a.mm))
    return out


def people_gantt(allocations: list[Allocation], employees: list[Employee], colors: dict[str, str],
                 project_names: dict[str, str], base: date) -> go.Figure:
    by = defaultdict(list)
    for a in allocations:
        by[(a.emp_id, a.project_code)].append(a)
    labels, starts, lens, mids, fills, texts, tcolors, hovers = [], [], [], [], [], [], [], []
    for e in employees:
        for code in sorted({p for (eid, p) in by if eid == e.emp_id}):
            label = f"{e.name} · {code}"
            for s, end, mm in _blocks(by[(e.emp_id, code)]):
                d0, d1 = _month_start(s), _month_end(end)
                labels.append(label)
                starts.append(_dt(d0))
                lens.append(_ms(d0, d1))
                mids.append(_dt(d0) + (_dt(d1) - _dt(d0)) / 2)
                fills.append(colors[code])
                texts.append(f"{mm:g}")
                tcolors.append(LABEL_ON.get(colors[code], "#ffffff"))
                hovers.append(f"<b>{e.name}</b> ({e.job})<br>{code} {project_names.get(code, '')}<br>"
                              f"{s} ~ {end} · <b>{mm:g} M/M</b>")
    fig = go.Figure(go.Bar(y=labels, base=starts, x=lens, orientation="h", width=0.7,
                           marker=dict(color=fills, cornerradius=3, line=dict(width=2, color="#ffffff")),
                           customdata=hovers, hovertemplate="%{customdata}<extra></extra>", showlegend=False))
    # M/M 라벨은 별도 텍스트 층 (막대 내부 텍스트는 Plotly가 자동 축소·회전시켜 읽기 어려움)
    fig.add_scatter(y=labels, x=mids, mode="text", text=texts, textfont=dict(color=tcolors, size=11),
                    hoverinfo="skip", showlegend=False)
    for code in sorted(colors):                              # 프로젝트 범례
        fig.add_scatter(x=[None], y=[None], mode="markers", name=f"{code} {_short(project_names.get(code, ''), 12)}",
                        marker=dict(symbol="square", size=11, color=colors[code]))
    _base_line(fig, base)
    order = list(dict.fromkeys(labels))
    fig.update_layout(**base_layout(120 + 26 * len(order), barmode="overlay", bargap=0.3,
                                    margin=dict(l=10, r=20, t=30, b=80)))
    fig.update_xaxes(**axis_style(type="date", dtick="M1", tickformat="%y.%m", side="top", showgrid=True))
    fig.update_yaxes(**axis_style(range=[len(order) - 0.5, -0.5], showgrid=False, categoryorder="array", categoryarray=order))
    _legend_below(fig)
    return fig
