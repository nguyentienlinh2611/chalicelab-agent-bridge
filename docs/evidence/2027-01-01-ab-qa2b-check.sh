#!/usr/bin/env bash
# Lượt đo của AB-QA2B: các nhóm test liên quan, chạy cùng lúc, scratch riêng. Chạy từ gốc repo; $PY là python có pytest.
set -u
T=$(mktemp -d /var/tmp/ab-qa2b-XXXXXX); trap 'rm -rf "$T"' EXIT
export TMPDIR=$T PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$PWD/src
S=$(date +%s.%N); since() { printf %.1f "$(echo "$(date +%s.%N) - $1" | bc)"; }
run() {
  local n=$1 s; shift; s=$(date +%s.%N)
  timeout -k 5 60 "$PY" -m pytest -q -p no:cacheprovider --basetemp="$T/$n" "$@" > "$T/$n.log" 2>&1
  local rc=$?
  { printf '$ timeout -k 5 60 $PY -m pytest -q -p no:cacheprovider --basetemp=$T/%s' "$n"; printf ' %q' "$@"
    printf '\n'; cat "$T/$n.log"; echo "exit=$rc wall=$(since "$s")s"; echo; } > "$T/$n.out"
  return $rc
}
echo "commit $(git rev-parse HEAD)"; echo "status: $(git status --porcelain --untracked-files=no | wc -l) tệp đã theo dõi bị đổi"
echo "\$ git diff --check 0e4d0d6cb3be729cdf6c204f8f26e83684e108e5 HEAD"
git diff --check 0e4d0d6cb3be729cdf6c204f8f26e83684e108e5 HEAD; echo "exit=$?"; echo
R=tests/test_advice_recovery.py; pids=()
run r1 $R -k "stored_advice or unanswered" & pids+=($!)
run r2 $R -k "dies or final_review or nothing_runs or read_again or unknown_origin or exact_authorization" & pids+=($!)
run r3 $R -k "unproven or every_reason or two_ledgers" & pids+=($!)
run r4 $R -k "not (stored_advice or unanswered or dies or final_review or nothing_runs or read_again or unknown_origin or exact_authorization or unproven or every_reason or two_ledgers)" & pids+=($!)
run qa2a tests/test_advisory.py -k "technical_question_is_answered or never_replaces or without_advice" & pids+=($!)
run script tests/test_review_loop.py tests/test_question_router.py -k "gate or host_inputs or wrong or authorization" & pids+=($!)
run gw tests/test_gateway.py -k "tools_are_fifteen or tool_surface or approve_ref or one_approval or host_continuation or advice or docstrings" & pids+=($!)
bad=0; for p in "${pids[@]}"; do wait "$p" || bad=1; done
cat "$T"/*.out; echo "total exit=$bad wall=$(since "$S")s"; exit $bad
