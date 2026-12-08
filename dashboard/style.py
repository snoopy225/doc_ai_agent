"""대시보드 색·아이콘·공통 Plotly 레이아웃.

색 규칙 (dataviz 기준 팔레트)
- 프로젝트 = 정체성(categorical): 프로젝트 코드 정렬 순서로 슬롯 고정 → 필터해도 색이 바뀌지 않음
- 태스크/프로젝트 상태 = status 팔레트 (항상 아이콘 + 라벨과 함께 표시)
- 포화도 = 여유/적정(파랑 계열 명도 차) + 과부하(critical 빨강)
"""
from __future__ import annotations

CATEGORICAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
# 카테고리 색 위 라벨: 노랑 계열만 어두운 글씨
LABEL_ON = {"#f2a600": "#0b0b0b"}

INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
TRACK = "#efefef"          # 진행 막대 배경(트랙)
SURFACE = "#ffffff"

# 상태: (색, 아이콘)
STATUS = {
    "완료": ("#9c9c9c", "✓"),
    "정상": ("#0aac23", "●"),
    "주의": ("#fbb315", "▲"),
    "지연": ("#dc3c3d", "▼"),
    "보류": ("#f18a59", "‖"),
    "예정": ("#d9d9d9", "○"),
    "착수전": ("#d9d9d9", "○"),
}

SATURATION = {             # 등급: (셀 색, 글자색)
    "미투입": ("#f3f3f3", "#9c9c9c"),
    "여유": ("#b6d5f8", "#0e3d7e"),
    "적정": ("#2370cd", "#ffffff"),
    "과부하": ("#dc3c3d", "#ffffff"),
}
SAT_ICON = {"과부하": "🔴", "여유": "🔵", "적정": "", "미투입": ""}

FONT = 'system-ui, -apple-system, "Segoe UI", "Malgun Gothic", sans-serif'


def project_colors(codes: list[str]) -> dict[str, str]:
    """프로젝트 코드 → 고정 색 (전체 코드 목록 기준이라 필터와 무관)."""
    return {c: CATEGORICAL[i % len(CATEGORICAL)] for i, c in enumerate(sorted(codes))}


def status_label(flag: str) -> str:
    color, icon = STATUS.get(flag, ("#9c9c9c", ""))
    return f"{icon} {flag}"


def base_layout(height: int, **kw) -> dict:
    layout = dict(
        height=height, template="plotly_white", font=dict(family=FONT, size=12, color=INK),
        paper_bgcolor=SURFACE, plot_bgcolor=SURFACE, margin=dict(l=10, r=20, t=30, b=40),
        hoverlabel=dict(bgcolor="#ffffff", bordercolor=AXIS, font=dict(family=FONT, size=12, color=INK)),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0,
                    font=dict(color=INK_2), bgcolor="rgba(0,0,0,0)"),
    )
    layout.update(kw)
    return layout


def axis_style(**kw) -> dict:
    base = dict(gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=INK_2),
                title_font=dict(color=INK_2))
    base.update(kw)
    return base
