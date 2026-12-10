"""LLM 사용 비용 집계 — data/processed/llm_usage.json의 토큰 기록으로 달러 비용을 추정한다.

실행:  python scripts/llm_cost.py            → 사람이 읽는 요약
       python scripts/llm_cost.py --total    → 누적 비용(달러) 숫자만 출력 (스크립트용)

- 캐시 적중은 기록에 토큰이 더해지지 않으므로 비용 0으로 계산된다.
- output_tokens에는 생각(thinking) 토큰도 포함된다 (청구 기준과 같음).
- 단가는 아래 PRICES 표 기준이며, 실제 청구액은 Claude Console의 Usage/Billing에서 확인한다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
USAGE = ROOT / "data/processed/llm_usage.json"

# 모델별 단가 (USD / 100만 토큰): (입력, 출력)
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def load() -> dict:
    if not USAGE.exists():
        return {}
    try:
        return json.loads(USAGE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def summarize() -> tuple[float, list[tuple[str, str, int, int, int, int, float | None]]]:
    rows, total = [], 0.0
    for day, models in sorted(load().items()):
        for key, e in models.items():
            name = key.split("/", 1)[-1]
            price = PRICES.get(name)
            cost = None
            if price:
                cost = e.get("input_tokens", 0) / 1e6 * price[0] + e.get("output_tokens", 0) / 1e6 * price[1]
                total += cost
            rows.append((day, key, e.get("requests", 0), e.get("cache_hits", 0),
                         e.get("input_tokens", 0), e.get("output_tokens", 0), cost))
    return total, rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--total", action="store_true", help="누적 비용 숫자만 출력")
    args = ap.parse_args()
    total, rows = summarize()
    if args.total:
        print(f"{total:.4f}")
        return
    if not rows:
        print("LLM 사용 기록 없음")
        return
    print("날짜        모델                                호출  캐시   입력토큰   출력토큰    비용")
    for day, key, req, hit, it, ot, cost in rows:
        c = f"${cost:.3f}" if cost is not None else "단가 미등록"
        print(f"{day}  {key:34s} {req:4d} {hit:5d} {it:10,d} {ot:10,d}  {c}")
    print(f"\n누적 추정 비용: ${total:.3f}  (실제 청구액은 Claude Console에서 확인)")


if __name__ == "__main__":
    main()
