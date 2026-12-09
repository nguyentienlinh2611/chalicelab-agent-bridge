import base64, re, sys
out = open(sys.argv[1], encoding="utf-8", errors="replace").read()
cap = base64.b64decode(out.split("---FULL---\n")[1].split("\n---END---")[0]).decode("utf-8", "replace")
plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", cap)
lines = plain.splitlines()
print("dòng trong bản chụp:", len(lines), "| ký tự:", len(cap))
for l in lines[:12]: print("  |", l[:110])
nums = [int(m) for m in re.findall(r"(?m)^[^0-9a-zA-Z]*(\d{1,3})\s*$", plain)]
print("số tìm thấy trong lịch sử:", len(nums), "| đủ 1..150:", set(range(1, 151)) <= set(nums))
from cli_agent_orchestrator.providers.claude_code import ClaudeCodeProvider
p = ClaudeCodeProvider("probe0001", "probe", "w")
msg = p.extract_last_message_from_script(cap)
ml = msg.splitlines()
got = [int(x) for x in re.findall(r"(?m)^\s*(\d{1,3})\s*$", msg)]
print("CAO tách được:", len(msg), "ký tự,", len(ml), "dòng | đủ 1..150:", got == list(range(1, 151)), "| dòng cuối:", repr(ml[-1][:40]) if ml else None)
print("trạng thái CAO đọc từ bản chụp:", p.get_status(cap))
