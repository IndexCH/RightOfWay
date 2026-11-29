"""意图层的防守（layers/intent.py + code/session.py）：人不用交还；人改过的行，AI 读过之后的修改由意图判断决定。
判断函数在这里是假的（按测试的需要回答）；真的模型没有在测试里跑。"""
import json
import os
import subprocess
import sys

from rightofway.code.hooks import handle
from rightofway.code.session import TextSession
from rightofway.layers import intent as I
from tests.test_code import APP, ROOT, Harness


class H(Harness):
    def __init__(self, tmp_path, answer=I.ALLOW, **kw):
        self.answer, self.asked = answer, []
        super().__init__(tmp_path, **kw)

    def judge(self, req):
        self.asked.append(req)
        if callable(self.answer):
            return self.answer(req)
        return I.Verdict(self.answer, "测试给的理由", "价格系数改成 1.3")

    def hook(self, event, session="sess-a-0001", **kw):
        payload = {"hook_event_name": event, "session_id": session, "cwd": self.repo, **kw}
        self.last = handle(payload, home=self.home, session=TextSession(self.repo, self.home, judge=self.judge))
        if event == "PreToolUse":
            self.pre = self.last
        return self.last

    def log(self):
        return I.IntentLog(self.ledger().dir).entries()


def human_raises_price(h):
    h.human_replace("app.py", "x * 1.1", "x * 1.3")


def test_unseen_human_change_is_refused_without_asking(tmp_path):
    h = H(tmp_path)
    human_raises_price(h)
    ok, why, _ = h.edit("app.py", "    return x * 1.3\n", "    return round(x * 1.3, 2)\n")
    assert not ok and "还没读过" in why and "交还" not in why
    assert h.asked == [] and "x * 1.3" in h.text("app.py")


def test_seen_and_consistent_edit_is_allowed_without_the_human_doing_anything(tmp_path):
    h = H(tmp_path, I.ALLOW)
    human_raises_price(h)
    h.read("app.py")
    ok, _, _ = h.edit("app.py", "    return x * 1.3\n", "    return round(x * 1.3, 2)\n")
    assert ok and "round(x * 1.3, 2)" in h.text("app.py") and h.consistent() == []
    assert len(h.asked) == 1
    req = h.asked[0]
    assert "-    return x * 1.1" in req["human_diffs"] and "+    return x * 1.3" in req["human_diffs"]
    assert "round(x * 1.3, 2)" in req["edit"] and "第 2 行" in req["touched"]
    alert = h.pre.out["systemMessage"]                         # 告诉人一声，带上人的版本存在哪
    assert "判断和你的意图一致" in alert and "app.py 第 2 行" in alert
    backup = alert.split("你原来的版本在 ")[1].rstrip("。")
    assert "x * 1.3\n" in open(backup, encoding="utf-8").read() and "round" not in open(backup, encoding="utf-8").read()
    kinds = [e["source"] for e in h.log()]
    assert kinds == ["edit", "inferred", "decision"]
    assert h.ledger().protected_regions() == {}                # 这一行现在是 AI 改的，不再归人


def test_an_edit_against_the_humans_intent_is_refused_with_the_reason(tmp_path):
    h = H(tmp_path, I.REFUSE)
    human_raises_price(h)
    h.read("app.py")
    ok, why, _ = h.edit("app.py", "    return x * 1.3\n", "    return x * 1.1\n")
    assert not ok and "和人的意图不一致" in why and "测试给的理由" in why and "价格系数改成 1.3" in why
    assert "交还" not in why and "x * 1.3" in h.text("app.py")
    assert h.ledger().protected_regions() != {}


def test_unsure_and_a_broken_judge_both_refuse(tmp_path):
    h = H(tmp_path, I.UNSURE)
    human_raises_price(h)
    h.read("app.py")
    ok, why, _ = h.edit("app.py", "    return x * 1.3\n", "    return x * 1.2\n")
    assert not ok and "拿不准的一律不放行" in why

    def boom(req):
        raise RuntimeError("no model")
    h.answer = boom
    ok, why, _ = h.edit("app.py", "    return x * 1.3\n", "    return x * 1.2\n")
    assert not ok and "判断出错" in why and "x * 1.3" in h.text("app.py")


def test_only_the_lines_the_edit_touches_are_released(tmp_path):
    h = H(tmp_path, I.ALLOW)
    h.human_write("app.py", APP.replace("x * 1.1", "x * 1.3").replace("x * 0.2", "x * 0.25"))   # 人一次改了两处
    h.read("app.py")
    assert h.edit("app.py", "    return x * 1.3\n", "    return round(x * 1.3, 2)\n")[0]
    regions = h.ledger().protected_regions()["app.py"]
    assert [g["units"] for g in regions] == [[(6, 6)]]         # tax 那一行没被碰到：照旧归人
    h.answer = I.REFUSE
    assert not h.edit("app.py", "    return x * 0.25\n", "    return x * 0.2\n")[0]


def test_the_human_changing_it_again_needs_a_fresh_read(tmp_path):
    h = H(tmp_path, I.ALLOW)
    human_raises_price(h)
    h.read("app.py")
    h.human_replace("app.py", "x * 1.3", "x * 1.5")           # 人又改了：AI 读过的是旧的那一版
    ok, why, _ = h.edit("app.py", "    return x * 1.5\n", "    return round(x * 1.5, 2)\n")
    assert not ok and "还没读过" in why and h.asked == []


def test_restoring_what_the_human_deleted_goes_through_the_judge(tmp_path):
    h = H(tmp_path, I.REFUSE)
    h.human_write("app.py", APP.replace("def tax(x):\n    return x * 0.2\n\n\n", ""))
    h.read("app.py")
    ok, why, _ = h.edit("app.py", "def total(x):", "def tax(x):\n    return x * 0.2\n\n\ndef total(x):")
    assert not ok and len(h.asked) == 1 and "删掉了" in h.asked[0]["touched"]
    h.answer = I.ALLOW
    assert h.edit("app.py", "def total(x):", "def tax(x):\n    return x * 0.2\n\n\ndef total(x):")[0]
    assert h.consistent() == []


def test_what_the_human_says_is_recorded_and_shown_to_the_judge(tmp_path):
    h = H(tmp_path, I.ALLOW)
    h.prompt("把价格相关的计算都保留两位小数")
    human_raises_price(h)
    h.read("app.py")
    h.edit("app.py", "    return x * 1.3\n", "    return round(x * 1.3, 2)\n")
    assert "把价格相关的计算都保留两位小数" in h.asked[0]["intent"] and "人说的" in h.asked[0]["intent"]
    assert h.log()[0]["source"] == "stated"


def test_a_change_of_direction_supersedes_the_earlier_inference(tmp_path):
    log = I.IntentLog(str(tmp_path))
    a = log.infer("价格系数改成 1.3", ["m1"], "app.py")
    assert log.infer("价格系数改成 1.3", ["m1"], "app.py") is None          # 一样的不重复记
    b = log.infer("价格改成按档位算", ["m1", "m2"], "app.py")
    assert b["supersedes"] == [a["id"]] and len(log.entries()) == 2          # 旧的留着
    md = open(log.md_path, encoding="utf-8").read()
    assert "已被后面的取代" in md and f"取代 {a['id']}" in md


def test_parse_reply_and_the_command_judge(tmp_path):
    assert I.parse_reply('好的。\n```json\n{"decision": "allow", "reason": "r", "human_intent": "h"}\n```').allowed
    assert I.parse_reply("我觉得可以").decision == I.UNSURE
    assert I.parse_reply('{"decision": "maybe"}').decision == I.UNSURE
    script = tmp_path / "judge.py"
    script.write_text("import sys, os, json\nsys.stdin.read()\n"
                      "print(json.dumps({'decision': 'refuse', 'reason': os.environ.get('RIGHTOFWAY_INSIDE_JUDGE')}))\n")
    v = I.command_judge(f'"{sys.executable}" "{script}"')({"path": "a.py"})
    assert v.decision == I.REFUSE and v.reason == "1"
    assert I.command_judge("definitely-not-a-command-xyz")({}).decision == I.UNSURE
    # Windows 上带引号、带反斜杠的路径：引号去掉，反斜杠不动
    assert I.split_command(r'"C:\Program Files\py\python.exe" "C:\tmp\j.py" -x', windows=True) == [
        r"C:\Program Files\py\python.exe", r"C:\tmp\j.py", "-x"]


def test_hooks_do_nothing_inside_the_judges_own_process(tmp_path):
    h = Harness(tmp_path)
    payload = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": h.repo, "tool_name": "Write",
               "tool_use_id": "t", "tool_input": {"file_path": h.path("RIGHTOFWAY.md"), "content": "x\n"}}
    out = subprocess.run([sys.executable, "-m", "rightofway.code", "hook"], input=json.dumps(payload).encode(),
                         capture_output=True, cwd=ROOT, timeout=60,
                         env={**os.environ, "RIGHTOFWAY_HOME": h.home, "PYTHONPATH": ROOT, I.INSIDE: "1"})
    assert out.returncode == 0 and out.stdout.strip() == b""


def test_without_a_judge_the_old_rule_still_holds(tmp_path):
    h = Harness(tmp_path)                                      # 没有意图判断：人改过的行只有人交还才能改
    human_raises_price(h)
    h.read("app.py")
    ok, why, _ = h.edit("app.py", "    return x * 1.3\n", "    return round(x * 1.3, 2)\n")
    assert not ok and "交还" in why


def test_a_bom_coming_or_going_is_not_a_change_to_line_one(tmp_path):
    h = H(tmp_path, I.ALLOW)
    h.read("app.py")
    with open(h.path("app.py"), "wb") as fh:                   # 人的编辑器存盘时加了 BOM，内容没变
        fh.write(b"\xef\xbb\xbf" + APP.encode())
    h.read("app.py")
    assert h.ledger().protected_regions() == {}
    assert h.write("app.py", APP.replace("x * 0.2", "x * 0.3"))[0] and h.asked == []   # AI 写回去时没带 BOM


# ---------------------------------------------------------------------------
# 锚点：放行之后，人定下的东西仍然受保护
# ---------------------------------------------------------------------------
FEE8 = {"text": "运费定在 8", "anchors": [{"kind": "value", "name": "total", "value": "8"}]}


def test_anchors():
    v = {"kind": "value", "name": "HANDLING_FEE", "value": "8"}
    assert I.anchor_holds(v, "HANDLING_FEE = 8  # fee\n")
    assert not I.anchor_holds(v, "HANDLING_FEE = 18\n") and not I.anchor_holds(v, "HANDLING_FEE = 8.5\n")
    assert not I.anchor_holds(v, "OTHER = 8\n") and not I.anchor_holds(v, None)
    near = {"kind": "value", "name": "price", "value": "1.3"}
    assert I.anchor_holds(near, "def price(x):\n    return x * 1.3\n")           # 名字在上面几行以内
    assert not I.anchor_holds(near, "MARKUP = 1.3\n" + "\n" * 20 + "def price(x):\n    return x * MARKUP\n")
    s = {"kind": "symbol", "name": "price"}
    assert I.anchor_holds(s, "def price(x): pass") and not I.anchor_holds(s, "def prices(x): pass")
    assert I.clean_anchor({"kind": "value", "value": "8"}) and I.clean_anchor({"kind": "regex", "name": "x"}) is None


def fee_scene(tmp_path):
    """人把运费改成 8，AI 读过之后重写了那一行（放行，判断交回"运费定在 8"）。之后这一行记在 AI 名下。"""
    h = H(tmp_path, lambda req: I.Verdict(I.ALLOW, "保留了 8", "运费 8", (FEE8,)))
    h.human_replace("app.py", "price(x) + tax(x)", "price(x) + tax(x) + 8")
    h.read("app.py")
    assert h.edit("app.py", "    return price(x) + tax(x) + 8\n", "    return price(x) + tax(x) + 8  # fee\n")[0]
    assert h.ledger().protected_regions() == {}                # 账本已经不保护这一行了
    assert [e["text"] for e in I.IntentLog(h.ledger().dir).active("app.py")] == ["运费定在 8"]
    h.asked.clear()
    return h


def test_after_an_allowed_rewrite_the_humans_value_is_still_protected(tmp_path):
    h = fee_scene(tmp_path)
    h.answer = I.REFUSE
    ok, why, _ = h.edit("app.py", "tax(x) + 8  # fee", "tax(x) + 5  # fee", session="sess-b-0002")   # 另一个 AI
    assert not ok and "运费定在 8" in why and "人定下的东西" in why
    assert len(h.asked) == 1 and "运费定在 8" in h.asked[0]["touched"] and h.asked[0]["marks"] == []
    assert "+ 8  # fee" in h.text("app.py")


def test_edits_that_leave_the_anchors_alone_are_not_judged(tmp_path):
    h = fee_scene(tmp_path)
    assert h.edit("app.py", "x * 0.2", "x * 0.25")[0] and h.asked == []
    assert h.edit("app.py", "+ 8  # fee", "+ 8  # flat fee")[0] and h.asked == []


def test_a_restructure_that_keeps_the_value_moves_the_anchor(tmp_path):
    h = fee_scene(tmp_path)
    moved = {"text": "运费定在 8", "anchors": [{"kind": "value", "name": "FEE", "value": "8"}]}
    h.answer = lambda req: I.Verdict(I.ALLOW, "值没变，只是提成常量", "运费 8", (moved,))
    new = "FEE = 8\n" + "\n" * 14 + h.text("app.py").replace("+ 8  # fee", "+ FEE")
    assert h.write("app.py", new)[0] and len(h.asked) == 1
    log = I.IntentLog(h.ledger().dir)
    live = log.active("app.py")
    assert len(live) == 1 and live[0]["evidence"]["anchors"][0]["name"] == "FEE" and live[0]["supersedes"]
    assert "判断和你的意图一致" in h.pre.out["systemMessage"] and "你定下的东西" in h.pre.out["systemMessage"]
    h.answer = I.REFUSE
    assert not h.edit("app.py", "FEE = 8", "FEE = 5")[0]


def test_anchors_the_model_made_up_are_dropped(tmp_path):
    h = H(tmp_path, lambda req: I.Verdict(I.ALLOW, "", "", ({"text": "x", "anchors": [
        {"kind": "value", "name": "total", "value": "99"}, {"kind": "symbol", "name": "nowhere"}]},)))
    human_raises_price(h)
    h.read("app.py")
    assert h.edit("app.py", "    return x * 1.3\n", "    return round(x * 1.3, 2)\n")[0]
    assert I.IntentLog(h.ledger().dir).active() == []          # 改完的文件里不成立的锚点不算


def test_the_human_asking_for_the_opposite_retires_the_intent(tmp_path):
    h = fee_scene(tmp_path)
    h.answer = lambda req: I.Verdict(I.ALLOW, "人明确要求改回 5", "运费 5", ())
    h.prompt("把运费改回 5")
    assert h.edit("app.py", "tax(x) + 8  # fee", "tax(x) + 5  # fee")[0]
    log = I.IntentLog(h.ledger().dir)
    assert log.active() == [] and log.entries()[-1]["source"] == "retired"
    h.asked.clear()
    assert h.edit("app.py", "+ 5  # fee", "+ 6  # fee")[0] and h.asked == []


def test_the_human_changing_it_again_retires_the_old_intent(tmp_path):
    h = fee_scene(tmp_path)
    h.human_replace("app.py", "+ 8  # fee", "+ 9  # fee")
    h.read("app.py")
    log = I.IntentLog(h.ledger().dir)
    assert log.active() == [] and "人自己又改了这里" in open(log.md_path, encoding="utf-8").read()
    assert h.ledger().protected_regions() != {}                # 新的值在人名下的行里，由账本保护
