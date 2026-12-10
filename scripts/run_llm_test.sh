#!/usr/bin/env bash
# Claude LLM 모드 점검 — 예산 안에서 단계별로 실행 (Git Bash / macOS / Linux)
#
#   bash scripts/run_llm_test.sh            # 기본 예산 5달러 (4달러 넘으면 다음 단계 중단)
#   BUDGET=3 bash scripts/run_llm_test.sh   # 예산 변경
#
# 단계 (괄호는 대략적인 LLM 호출 수)
#   0. 사전 점검: 키·SDK 버전·config·샘플 폴더          (0)
#   1. 연결 테스트: 아주 짧은 요청 1건                   (1)
#   2. 형식 이탈 샘플 8개: 규칙 vs 하이브리드 비교        (규칙 0 / 하이브리드 최대 8)
#   3. 전체 파이프라인 (하이브리드 파싱 + 페르소나 인사이트) (파싱 약 4 + 페르소나 3)
# 같은 입력은 캐시를 쓰므로 다시 실행해도 이미 끝난 호출은 비용이 들지 않는다.
#
# 결과 파일 (data/processed/llm_test_logs/)
#   <시각>_llm_test.log   화면 출력 전체
#   <시각>_summary.md     규칙 vs 하이브리드 비교 + 비용 요약 (발표 자료용)
set -uo pipefail
cd "$(dirname "$0")/.."

export PYTHONUTF8=1
BUDGET="${BUDGET:-5}"
STOP_AT=$(python -c "print(round($BUDGET * 0.8, 2))")      # 예산의 80%를 넘으면 다음 단계를 시작하지 않음
LOG_DIR="data/processed/llm_test_logs"
mkdir -p "$LOG_DIR"
STAMP=$(date +%Y%m%d_%H%M%S)

LOG="$LOG_DIR/${STAMP}_llm_test.log"
SUMMARY="$LOG_DIR/${STAMP}_summary.md"
# 이후 모든 출력을 화면과 로그 파일에 동시에 기록 (파일에는 색상 코드 제거)
exec > >(tee >(sed -u 's/\x1b\[[0-9;]*m//g' >> "$LOG")) 2>&1

if [ -f .venv/Scripts/activate ]; then source .venv/Scripts/activate      # Windows
elif [ -f .venv/bin/activate ]; then source .venv/bin/activate; fi         # macOS / Linux

say()  { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
fail() { printf '\033[31m✗ %s\033[0m\n' "$*"; exit 1; }
ok()   { printf '\033[32m✓\033[0m %s\n' "$*"; }
spent(){ python scripts/llm_cost.py --total; }
guard() {
  local s; s=$(spent)
  if python -c "import sys; sys.exit(0 if $s < $STOP_AT else 1)"; then
    ok "누적 추정 비용 \$$s (중단 기준 \$$STOP_AT)"
  else
    python scripts/llm_cost.py
    fail "누적 추정 비용 \$$s 가 중단 기준 \$$STOP_AT 이상이라 '$1' 단계를 건너뜁니다."
  fi
}

# --- 0. 사전 점검 --------------------------------------------------------------------
say "0. 사전 점검 (예산 \$$BUDGET)"
[ -f .env ] || fail ".env 파일이 없습니다. cp .env.example .env 후 ANTHROPIC_API_KEY를 넣으세요."
grep -Eq '^ANTHROPIC_API_KEY=.+' .env || fail ".env의 ANTHROPIC_API_KEY가 비어 있습니다."
ok ".env에 ANTHROPIC_API_KEY 있음 (값은 출력하지 않음)"

python - <<'PY' || exit 1
import sys
try:
    import anthropic
except ImportError:
    sys.exit("\033[31m✗ anthropic 미설치: pip install -U anthropic\033[0m")
major = int(anthropic.__version__.split(".")[0])
if major < 1:
    sys.exit(f"\033[31m✗ anthropic {anthropic.__version__}은 너무 오래됨 (output_config 미지원): pip install -U anthropic\033[0m")
print(f"\033[32m✓\033[0m anthropic SDK {anthropic.__version__}")
sys.path.insert(0, ".")
from core.config import load_config
cfg = load_config()
bad = [r for r, m in cfg.llm.models.items() if r in ("parsing", "reasoning") and m.provider != "anthropic"]
if bad:
    sys.exit(f"\033[31m✗ config.yaml의 {', '.join(bad)} 모델이 anthropic이 아닙니다\033[0m")
for r, m in cfg.llm.models.items():
    print(f"\033[32m✓\033[0m {r:9s} → {m.provider}/{m.name} (max_output_tokens {m.max_output_tokens})")
if not cfg.llm.role_available("parsing"):
    sys.exit("\033[31m✗ 파싱 역할 LLM을 쓸 수 없음 (llm.enabled 또는 키 확인)\033[0m")
PY

python -m compileall -q core scripts views dashboard app.py > /dev/null \
  || fail "문법 오류가 있는 파이썬 파일이 있습니다 (위 메시지 확인). Python $(python -c 'import platform;print(platform.python_version())')"
ok "파이썬 문법 검사 통과 (Python $(python -c 'import platform;print(platform.python_version())'))"

[ -d data/eval_messy/reports ] || fail "data/eval_messy/ 가 없습니다. eval-messy-reports.patch를 git am으로 먼저 적용하세요."
ok "형식 이탈 샘플 $(ls data/eval_messy/reports | wc -l | tr -d ' ')개"
guard "연결 테스트"

# --- 1. 연결 테스트 -------------------------------------------------------------------
say "1. 연결 테스트 (실제 파싱·인사이트 스키마로 짧은 요청 2건)"
python - <<'PY'
import sys
sys.path.insert(0, ".")
from core.config import load_config
from core.llm.client import get_client
from core.parse.llm_parser import RESPONSE_SCHEMA as PARSE_SCHEMA
from core.persona.engine import RESPONSE_SCHEMA as PERSONA_SCHEMA
cfg = load_config()
checks = [("parsing", PARSE_SCHEMA, "다음 보고서를 스키마에 맞게 추출하라. 항목이 없으면 빈 배열.\n\n[일일보고] 2026.12.03 / 홍길동\n오늘 한 일: 없음"),
          ("reasoning", PERSONA_SCHEMA, "데이터가 없는 상황이다. 각 목록은 1개 이하로 아주 짧게 채워라.")]
for role, schema, prompt in checks:
    client = get_client(cfg, role)
    if client is None:
        sys.exit(f"\033[31m✗ {role} 클라이언트를 만들 수 없음 (.env 키 또는 config 확인)\033[0m")
    try:
        resp = client.generate_json("스키마에 맞는 JSON으로만 답한다. 아주 짧게.", prompt, schema)
    except Exception as e:
        sys.exit(f"\033[31m✗ {role} 호출 실패: {e}\n  {getattr(client, 'last_errors', [])}\033[0m")
    print(f"\033[32m✓\033[0m {role:9s} 스키마 통과 · {resp.model} · 입력 {resp.input_tokens} / 출력 {resp.output_tokens} 토큰"
          + (" (캐시)" if resp.cached else ""))
PY
[ $? -eq 0 ] || fail "연결 테스트 실패 — 위 오류(키·크레딧·모델명)를 확인하세요. 이후 단계는 실행하지 않습니다."
guard "형식 이탈 샘플 비교"

# --- 2. 형식 이탈 샘플: 규칙 vs 하이브리드 ---------------------------------------------
say "2-1. 형식 이탈 샘플 — 규칙 모드 (비용 0)"
python scripts/eval_parser.py --mode rule_only --reports data/eval_messy/reports \
  --truth data/eval_messy/truth.json --show-errors 2>&1 | tee "$LOG_DIR/${STAMP}_2_rule.part"

say "2-2. 형식 이탈 샘플 — 하이브리드 모드 (LLM 최대 8건)"
python scripts/eval_parser.py --mode hybrid --reports data/eval_messy/reports \
  --truth data/eval_messy/truth.json --show-errors 2>&1 | tee "$LOG_DIR/${STAMP}_2_hybrid.part"
grep -q "llm:" "$LOG_DIR/${STAMP}_2_hybrid.part" \
  || fail "하이브리드 결과에 LLM 처리 문서가 없습니다 — 위 'LLM 실패' 로그를 확인하세요. 파이프라인은 실행하지 않습니다."
guard "전체 파이프라인"

# --- 3. 전체 파이프라인 ---------------------------------------------------------------
say "3. 전체 파이프라인 (하이브리드 파싱 + 페르소나 인사이트)"
python -m core.pipeline --mode hybrid || printf '\033[31m✗ 파이프라인 오류 (위 메시지 확인)\033[0m\n'

# --- 요약 -----------------------------------------------------------------------------
say "비용 요약"
python scripts/llm_cost.py

# --- 발표용 요약 파일 -------------------------------------------------------------------
metric() { grep -E "^\s+$2" "$1" | head -1 | sed -E "s/^\s+$2\s+//"; }
{
  echo "# 형식 이탈 보고서 8개 — 규칙 vs 하이브리드 ($(date '+%Y-%m-%d %H:%M'))"
  echo
  echo "| 지표 | 규칙 모드 | 하이브리드 (Claude) |"
  echo "|---|---|---|"
  for m in "태스크 재현율" "태스크 정밀도" "진척률 MAE" "진척률 ±10%p 이내" "상태 일치율" "보고기간 정확도"; do
    echo "| $m | $(metric "$LOG_DIR/${STAMP}_2_rule.part" "$m") | $(metric "$LOG_DIR/${STAMP}_2_hybrid.part" "$m") |"
  done
  echo
  echo "하이브리드 $(grep -E '사용 파서' "$LOG_DIR/${STAMP}_2_hybrid.part" | sed -E 's/^\s+//')"
  echo
  echo '```'
  python scripts/llm_cost.py
  echo '```'
} > "$SUMMARY"
rm -f "$LOG_DIR/${STAMP}"_*.part
echo
echo "전체 로그: $LOG"
echo "요약 파일: $SUMMARY"
echo "대시보드 확인: streamlit run app.py  (챗봇은 질문당 최대 2회 호출되니 예산 주의)"
