# Đo 09/12/2026: Claude Code trong hộp có vẽ trên màn hình chính không, và tmux có giữ đủ một câu trả lời dài hơn một
# màn hình không (CAO đọc câu trả lời từ lịch sử cuộn đó). Chạy trong một hộp thử, không đụng CAO đang chạy:
#   python3 deploy/box.py run -- sh -c "$(cat docs/evidence/2026-12-09-claude-main-screen-probe.sh)" </dev/null > probe.out
#   <STATE>/venv/bin/python docs/evidence/2026-12-09-claude-main-screen-check.py probe.out
# Chế độ quyền `default`, câu hỏi không cần công cụ: Claude không ghi gì vào workspace. Tốn một lượt hỏi của gói Claude.
# Kết quả 09/12 (Claude Code 2.1.332): ALT=0, HIST=117; CAO tách đủ 151 dòng, trạng thái COMPLETED.
cd /workspace/poc1 || exit 1
T="tmux -L probe -f /dev/null"
$T new-session -d -s p -x 200 -y 50 || exit 2
$T send-keys -t p 'claude --permission-mode default' Enter
i=0; while [ $i -lt 40 ]; do $T capture-pane -t p -p | grep -q 'Claude Code v' && break; sleep 1; i=$((i+1)); done
sleep 3
$T send-keys -t p -l 'Viet cac so tu 1 den 150, moi so tren mot dong rieng, roi dong cuoi cung ghi dung chu XONGPROBE. Khong dung cong cu nao.'
sleep 1
$T send-keys -t p Enter
w=0; while [ $w -lt 150 ]; do $T capture-pane -t p -p -S - | grep -Eq '^[^a-zA-Z]*XONGPROBE[[:space:]]*$' && break; sleep 2; w=$((w+2)); done
sleep 5
echo "START_WAIT=$i ANSWER_WAIT=$w ALT=$($T display -p -t p '#{alternate_on}') HIST=$($T display -p -t p '#{history_size}')"
echo ---FULL---; $T capture-pane -t p -e -J -p -S - | base64 -w0; echo
echo ---END---
$T send-keys -t p '/exit' Enter; sleep 2; $T kill-server 2>/dev/null
