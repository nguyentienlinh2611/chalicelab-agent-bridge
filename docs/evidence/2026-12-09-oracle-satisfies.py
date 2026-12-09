"""Đối chứng độc lập cho satisfies() của run wf-20261209-071957-df3b (chạy trong sandbox đọc, repo ở /w hoặc argv[1]).
Bản tham chiếu dưới đây viết thẳng từ 10 tiêu chí ChatGPT đặt, không đọc mã của agent.
So trên bộ ca sinh ngẫu nhiên (hạt giống cố định) + ca lỗi + số nghìn chữ số."""
import random
import sys

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else "/w")
from textutil.semver import compare, parse, satisfies  # noqa: E402

OPS = ("^", "~", ">=", "<=", ">", "<", "=")


def ref(version, expression):
    if not isinstance(version, str) or not isinstance(expression, str):
        raise TypeError("str only")
    cand = parse(version)
    branches = []
    for br in expression.split("||"):
        toks = br.split()
        if not toks:
            raise ValueError("empty branch")
        comps = []
        for tok in toks:
            for op in OPS:
                if tok.startswith(op):
                    rest = tok[len(op):]
                    break
            else:
                op, rest = "=", tok
            comps.append((op, rest, parse(rest)))
        branches.append(comps)

    def holds(op, rest, v):
        c = compare(version, rest)
        if op == "=":
            return c == 0
        if op == ">":
            return c > 0
        if op == ">=":
            return c >= 0
        if op == "<":
            return c < 0
        if op == "<=":
            return c <= 0
        M, m, p = v[0], v[1], v[2]
        if op == "^":
            up = (M + 1, 0, 0) if M > 0 else (0, m + 1, 0) if m > 0 else (0, 0, p + 1)
        else:
            up = (M, m + 1, 0)
        ct = tuple(cand[:3])
        below = ct < up or (ct == up and bool(cand[3]))  # bản tiền phát hành của đúng cận trên vẫn nhỏ hơn cận trên
        return c >= 0 and below

    for comps in branches:
        if cand[3] and not any(v[3] and tuple(v[:3]) == tuple(cand[:3]) for _, _, v in comps):
            continue
        if all(holds(*c) for c in comps):
            return True
    return False


def outcome(fn, *a):
    try:
        return fn(*a)
    except (TypeError, ValueError) as e:
        return type(e).__name__
    except BaseException as e:  # mọi lỗi khác là lỗi của bản đang thử
        return "KHÁC:" + type(e).__name__


rnd = random.Random(20261209)
NUMS = ["0", "1", "2", "3", "10"]
PRES = ["", "", "", "-alpha", "-alpha.1", "-rc.1", "-0", "-beta.2"]


def ver(build=True):
    v = ".".join(rnd.choice(NUMS) for _ in range(3)) + rnd.choice(PRES)
    return v + (rnd.choice(["", "", "+b1"]) if build else "")


def expr():
    brs = []
    for _ in range(rnd.choice([1, 1, 2, 3])):
        comps = [rnd.choice(["", *OPS]) + ver(build=rnd.random() < 0.1) for _ in range(rnd.choice([1, 1, 2, 3]))]
        brs.append(rnd.choice(["", " "]) + rnd.choice([" ", "  ", "\t"]).join(comps) + rnd.choice(["", " "]))
    return "||".join(brs)


bad = 0
n = 0
true_n = 0
for _ in range(40000):
    v, e = ver(), expr()
    a, b = outcome(ref, v, e), outcome(satisfies, v, e)
    n += 1
    true_n += a is True
    if a != b or (isinstance(b, bool) is False and b not in ("TypeError", "ValueError")):
        bad += 1
        if bad <= 12:
            print(f"  LỆCH: satisfies({v!r}, {e!r}) tham chiếu={a} agent={b}")
print(f"ngẫu nhiên: {n} cặp, {true_n} cặp đúng theo tham chiếu, lệch {bad}")

ERR = [("1.0.0", ""), ("1.0.0", " "), ("1.0.0", "||"), ("1.0.0", "1.0.0||"), ("1.0.0", "||1.0.0"), ("1.0.0", "1.0.0 || || 2.0.0"),
       ("1.0.0", ">= 1.0.0"), ("1.0.0", ">="), ("1.0.0", "!=1.0.0"), ("1.0.0", "==1.0.0"), ("1.0.0", "~>1.0.0"), ("1.0.0", "1.x"),
       ("1.0.0", "*"), ("1.0.0", "1.2"), ("1.0.0", "^1"), ("1.0.0", "~1.2"), ("1.0.0", "1.0.0 - 2.0.0"), ("1.0.0", "v1.0.0"),
       ("1.0.0", ">=01.0.0"), ("1.0.0", "1.0.0,2.0.0"), ("1.0.0", "1.0.0 || >=2.0"), ("5.0.0", "5.0.0 || bogus"),
       ("1.0", "1.0.0"), ("", "1.0.0"), ("1.0.0", "1.0.0|2.0.0"), ("1.0.0", "<1.0.0 ||| >2.0.0"), ("1.0.0", "^^1.0.0"),
       ("1.0.0", "=>1.0.0"), ("1.0.0", "1.0.0\x00"), ("1.0.0", "١.0.0"),
       (None, "1.0.0"), ("1.0.0", None), (1, "1.0.0"), ("1.0.0", 1), (b"1.0.0", "1.0.0"), ("1.0.0", b"1.0.0"), (None, None)]
ebad = 0
for v, e in ERR:
    a, b = outcome(ref, v, e), outcome(satisfies, v, e)
    if a != b:
        ebad += 1
        print(f"  LỆCH (ca lỗi): satisfies({v!r}, {e!r}) tham chiếu={a} agent={b}")
print(f"ca lỗi: {len(ERR)} ca, lệch {ebad}")

big9, one = "9" * 2000, "1" + "0" * 2000
HUGE = [(f"{big9}.5.0", f"^{big9}.0.0", True), (f"{one}.0.0", f"^{big9}.0.0", False), (f"{one}.0.0-a", f"^{big9}.0.0", False),
        (f"0.{big9}.7", f"^0.{big9}.3", True), (f"0.{one}.0", f"^0.{big9}.3", False),
        (f"0.0.{big9}", f"^0.0.{big9}", True), (f"0.0.{one}", f"^0.0.{big9}", False),
        (f"1.{big9}.9", f"~1.{big9}.0", True), (f"1.{one}.0", f"~1.{big9}.0", False),
        (f"{big9}.0.0", f">={big9}.0.0 <{one}.0.0", True), (f"{one}.0.0", f">{big9}.0.0 || <1.0.0", True)]
hbad = 0
for v, e, want in HUGE:
    a, b = outcome(ref, v, e), outcome(satisfies, v, e)
    if not (a == b == want):
        hbad += 1
        print(f"  LỆCH (số lớn): mong {want}, tham chiếu={a}, agent={b}, biểu thức {e[:12]}…")
print(f"số 2000 chữ số: {len(HUGE)} ca, lệch {hbad} | giới hạn int hiện tại: {sys.get_int_max_str_digits()}")
sys.exit(1 if bad or ebad or hbad else 0)
