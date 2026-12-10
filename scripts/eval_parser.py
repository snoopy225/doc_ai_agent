"""파서 정확도 평가: 목업 정답(data/mock_truth) 대비 추출 결과 비교.

실행:  .venv\\Scripts\\python scripts\\eval_parser.py [--mode rule_only|hybrid|llm_only] [--show-errors]
       형식 이탈 샘플 평가: ... --reports data/eval_messy/reports --truth data/eval_messy/truth.json
결과 파싱 JSON은 data/processed/parsed_<mode>.json 에 저장된다.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.config import load_config                  # noqa: E402
from core.ingest.excel_loader import load_hr         # noqa: E402
from core.ingest.report_loader import load_reports   # noqa: E402
from core.normalize import normalize                 # noqa: E402
from core.parse.router import parse_reports          # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["rule_only", "hybrid", "llm_only"], default="rule_only")
    ap.add_argument("--show-errors", action="store_true")
    ap.add_argument("--reports", help="평가할 보고서 폴더 (기본: config의 paths.reports)")
    ap.add_argument("--truth", help="정답 JSON (기본: data/mock_truth/report_truth.json)")
    args = ap.parse_args()

    cfg = load_config()
    cfg.llm.mode = args.mode
    hr = load_hr(cfg.paths.hr_excel, cfg.base_date)
    custom = bool(args.reports or args.truth)
    reports_dir = ROOT / args.reports if args.reports else cfg.paths.reports
    truth_path = ROOT / (args.truth or "data/mock_truth/report_truth.json")
    parsed = parse_reports(load_reports(reports_dir), hr, cfg)
    truth = {r["file"]: r for r in json.loads(truth_path.read_text("utf-8"))}

    out = cfg.paths.processed / (f"parsed_{args.mode}_{Path(args.reports).name}.json" if args.reports
                                 else f"parsed_{args.mode}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([p.model_dump(mode="json") for p in parsed], ensure_ascii=False, indent=2),
                   encoding="utf-8")

    # --- 문서 단위 -------------------------------------------------------------
    doc = defaultdict(int)
    n_truth_items = n_found = n_parsed = n_extra = 0
    errors, abs_err, status_ok, within10 = [], [], 0, 0
    for p in parsed:
        t = truth.get(p.source_file)
        if t is None:
            continue
        doc["n"] += 1
        doc["type"] += p.report_type.value == t["report_type"]
        doc["author"] += p.author == t["author"]
        doc["period"] += (p.period.start.isoformat(), p.period.end.isoformat()) == \
                         (t["period"]["start"], t["period"]["end"])
        got = {i.task: i for i in p.items if i.task}
        n_parsed += len(p.items)
        n_extra += sum(1 for i in p.items if i.task not in {x["task"] for x in t["items"]})
        for ti in t["items"]:
            n_truth_items += 1
            gi = got.get(ti["task"])
            if gi is None:
                errors.append((p.source_file, ti["task"], "미검출/오매칭", ti["progress"], None))
                continue
            n_found += 1
            if gi.progress is not None:
                e = abs(gi.progress - ti["progress"])
                abs_err.append(e)
                within10 += e <= 0.10 + 1e-9
                if e > 0.10:
                    errors.append((p.source_file, ti["task"], f"진척률 오차 '{gi.task_text}'",
                                   ti["progress"], gi.progress))
            status_ok += gi.status is not None and gi.status.value == ti["status"]

    n = doc["n"]
    print(f"[{args.mode}] 평가 문서 {n}개\n")
    print(f"  보고서 유형 정확도   {doc['type'] / n:6.1%}")
    print(f"  작성자 정확도        {doc['author'] / n:6.1%}")
    print(f"  보고기간 정확도      {doc['period'] / n:6.1%}")
    print(f"  태스크 재현율        {n_found / n_truth_items:6.1%}  ({n_found}/{n_truth_items})")
    print(f"  태스크 정밀도        {1 - n_extra / max(n_parsed, 1):6.1%}  (오매칭/불필요 {n_extra}건)")
    print(f"  진척률 MAE           {sum(abs_err) / max(len(abs_err), 1) * 100:5.1f}%p")
    print(f"  진척률 ±10%p 이내    {within10 / max(len(abs_err), 1):6.1%}")
    print(f"  상태 일치율          {status_ok / max(n_found, 1):6.1%}")
    by_parser: dict[str, int] = {}
    for p in parsed:
        by_parser[p.parser] = by_parser.get(p.parser, 0) + 1
    print(f"\n  사용 파서: {', '.join(f'{k} {v}개' for k, v in by_parser.items())}")
    llm_docs = [p.source_file for p in parsed if p.parser != "rule"]
    for f in llm_docs:
        print(f"    LLM 처리  {f}")
    low = sorted((p.confidence, p.source_file) for p in parsed if p.confidence < cfg.llm.hybrid_confidence_threshold)
    print(f"  최종 저신뢰 문서(신뢰도 < {cfg.llm.hybrid_confidence_threshold}): {len(low)}개"
          + ("  ← hybrid 모드면 LLM 재처리 대상" if args.mode == "rule_only" and low else ""))
    for c, f in low:
        print(f"    {c:.2f}  {f}")

    if args.show_errors and errors:
        print("\n[오류 상세] 파일 | 태스크 | 유형 | 정답 | 추출")
        for e in errors:
            print("  ", " | ".join(str(x) for x in e))
    if custom:                       # 별도 샘플 세트는 문서 단위 평가만 (프로젝트 진행도 정답이 없음)
        print(f"\n파싱 결과 저장: {out.relative_to(ROOT)}")
        return

    # --- 정규화 후 프로젝트 진행도 vs 정답 -------------------------------------
    norm = normalize(parsed, hr, cfg.base_date, cfg.progress.report_priority)
    task_truth = json.loads((ROOT / "data/mock_truth/task_truth.json").read_text("utf-8"))
    print(f"\n[정규화 결과 @ {cfg.base_date}] 프로젝트 | 실적(추출) | 실적(정답) | 차이")
    for p in hr.projects:
        ts = [t for t in hr.tasks if t.project_code == p.code]
        est = sum(t.weight * norm.tasks[t.task_id].actual for t in ts)
        tru = sum(t.weight * task_truth[t.task_id]["actual"] for t in ts)
        print(f"  {p.code} {est:7.1%} {tru:9.1%} {est - tru:+7.1%}")
    conflicts = [(k, v) for k, v in norm.tasks.items() if v.conflicts]
    print(f"\n  개인/PM 보고 충돌 {len(conflicts)}건 (우선순위: {cfg.progress.report_priority})")
    for k, v in conflicts[:5]:
        print(f"    {k}: 채택 {v.actual:.0%} ({v.source_file}) ↔ "
              + ", ".join(f"{c.progress:.0%} ({c.source_file})" for c in v.conflicts))
    missing = [s for s in norm.submissions if s.source_file is None]
    print(f"  보고 미제출 {len(missing)}건: " + ", ".join(f"{s.who} {s.week_end:%m/%d}" for s in missing))
    print(f"  매칭 실패 항목 {len(norm.unmatched)}건")
    print(f"\n파싱 결과 저장: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
