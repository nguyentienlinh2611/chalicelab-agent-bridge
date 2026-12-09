# Đo 09/12/2026 cho spec "chọn model, mức suy luận, hạn giờ" (workspace#530): mỗi CLI trong hộp nhận cờ model và mức
# suy luận nào, và banner in ra gì. Không gửi câu nào tới model: không tốn hạn mức. Chạy trong một hộp thử, không đụng
# CAO đang chạy:
#   python3 deploy/box.py run -- sh -c "$(cat docs/evidence/2026-12-09-run-options-banner-probe.sh)" </dev/null \
#     > docs/evidence/2026-12-09-run-options-banner-probe.out
# Kết quả 09/12 (Claude Code 2.1.332, Codex CLI 0.155.1), xem tệp .out:
#   - Claude: có --effort hợp lệ thì banner in "with <mức> effort", kể cả mức mặc định; không có cờ thì không in mức.
#     Model lạ vẫn khởi động kèm dòng "isn't recognized"; mức lạ bị bỏ qua im lặng (banner không in mức).
#   - Codex: có -c model_reasoning_effort thì banner in "<model> <mức>"; không có cờ thì chỉ in model.
#     Codex KHÔNG từ chối model lạ hay mức mà model không hỗ trợ (gpt-6-luna ultra, khong-co-model high đều khởi động):
#     muốn biết cặp nào hợp lệ phải tra ~/.codex/models_cache.json.
cd /workspace/poc1 || exit 1
T="tmux -L bprobe2 -f /dev/null"
i=0
for args in "" "--model khong-co-model-nay" "--effort bogus" "--model sonnet" "--model sonnet --effort low" "--model sonnet --effort medium" "--model sonnet --effort high" "--model opus --effort medium" "--model opus --effort high" "--model fable" "--model fable --effort medium" "--model fable --effort high" "--model haiku --effort max"; do
  i=$((i+1)); s="c$i"
  $T new-session -d -s $s -x 160 -y 30
  $T send-keys -t $s "claude --permission-mode default $args" Enter
  n=0; while [ $n -lt 14 ]; do $T capture-pane -t $s -p | grep -q 'Claude Code v\|rror\|nvalid' && break; sleep 1; n=$((n+1)); done
  sleep 2
  echo "=== claude [$args]"
  $T capture-pane -t $s -p | grep -v '^[[:space:]]*$' | sed -n 2,3p | cut -c1-120
  $T capture-pane -t $s -p | grep -i "recognized\|warning\|not available\|unsupported" | head -2 | cut -c1-150
  $T send-keys -t $s '/exit' Enter; sleep 1; $T kill-session -t $s 2>/dev/null
done
for args in "" "-m gpt-6-astra -c model_reasoning_effort=high" "-m gpt-6-astra -c model_reasoning_effort=xhigh" "-m gpt-6-luna -c model_reasoning_effort=ultra" "-m khong-co-model -c model_reasoning_effort=high"; do
  i=$((i+1)); s="c$i"
  $T new-session -d -s $s -x 160 -y 40
  $T send-keys -t $s "codex --profile reviewer --no-alt-screen --disable shell_snapshot $args" Enter
  n=0; while [ $n -lt 20 ]; do $T capture-pane -t $s -p | grep -q 'model:\|rror\|nvalid' && break; sleep 1; n=$((n+1)); done
  sleep 3
  echo "=== codex [$args]"
  $T capture-pane -t $s -p | grep -v '^[[:space:]]*$' | grep -i "codex\|model\|effort\|reason\|rror\|nvalid\|unsupported\|directory" | head -8 | cut -c1-150
  $T send-keys -t $s C-c; sleep 0.5; $T send-keys -t $s C-c; sleep 1; $T kill-session -t $s 2>/dev/null
done
$T kill-server 2>/dev/null
