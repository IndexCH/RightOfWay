"""持续监视和主动提议（code/watch.py、layers/propose.py）。提议、批准、执行在这里都是假的；真的模型没有在测试里跑。"""
import json
import sys

from rightofway.code.watch import Watcher, command_executor, syntax_ok
from rightofway.layers import intent as I
from rightofway.layers import propose as P
from tests.test_code import Harness


class W:
    def __init__(self, tmp_path, proposal=None, answer=0):
        self.h = Harness(tmp_path)
        self.now, self.asked, self.ran, self.said = 1000.0, [], [], []
        self.proposal = proposal or P.Proposal(True, "把剩下 2 处 price 改成 unit_price", "rename price -> unit_price", "人改了名")
        self.answer = answer
        self.w = Watcher(self.h.repo, self.h.home, idle=10.0, proposer=self.propose, executor=self.execute,
                         ask=lambda p: self.answer, out=self.said.append, clock=lambda: self.now)

    def propose(self, req):
        self.asked.append(req)
        return self.proposal(req) if callable(self.proposal) else self.proposal

    def execute(self, task):
        self.ran.append(task)
        return 0

    def tick(self, dt=0.0):
        self.now += dt
        return self.w.tick()

    def log(self):
        return [(e["source"], e["text"]) for e in I.IntentLog(self.h.ledger().dir).entries()]


def rename(w):
    w.h.human_replace("app.py", "def price(x):", "def unit_price(x):")


def test_nothing_happens_while_the_human_is_away(tmp_path):
    w = W(tmp_path)
    assert [w.tick(30) for _ in range(3)] == [None, None, None] and w.asked == []


def test_it_waits_until_the_human_stops(tmp_path):
    w = W(tmp_path)
    rename(w)
    assert w.tick(1) == "changed" and w.tick(5) is None
    w.h.human_replace("app.py", "x * 0.2", "x * 0.25")          # 还在改：重新计时
    assert w.tick(4) == "changed" and w.tick(9) is None and w.asked == []
    assert w.tick(2) == "executed"
    assert len(w.asked) == 1 and "unit_price" in w.asked[0]["changes"] and "0.25" in w.asked[0]["changes"]
    assert w.ran == ["rename price -> unit_price"]
    assert [s for s, _ in w.log()][-2:] == ["proposal", "approved"]
    assert w.tick(60) is None and len(w.asked) == 1              # 没有新修改：不再判断


def test_an_unfinished_file_is_skipped_until_it_parses(tmp_path):
    w = W(tmp_path)
    w.h.human_replace("app.py", "def price(x):", "def unit_price(x:")   # 写到一半
    assert w.tick(1) == "changed" and w.tick(11) == "unfinished" and w.asked == []
    assert w.tick(11) == "unfinished"
    w.h.human_replace("app.py", "def unit_price(x:", "def unit_price(x):")
    assert w.tick(1) == "changed" and w.tick(11) == "executed" and len(w.asked) == 1


def test_not_enough_intent_means_no_offer(tmp_path):
    w = W(tmp_path, P.Proposal(False, reason="看不出要做什么"))
    rename(w)
    w.tick(1)
    assert w.tick(11) == "skipped" and w.ran == [] and "看不出要做什么" in "".join(w.said)
    assert "proposal" not in [s for s, _ in w.log()]


def test_a_rejection_is_recorded_and_shown_to_the_next_round(tmp_path):
    w = W(tmp_path, answer=None)
    rename(w)
    w.tick(1)
    assert w.tick(11) == "rejected" and w.ran == []
    assert [s for s, _ in w.log()][-2:] == ["proposal", "rejected"]
    w.h.human_replace("app.py", "x * 0.2", "x * 0.3")
    w.tick(1)
    w.tick(11)
    assert "拒绝" in w.asked[1]["intent"] and "把剩下 2 处 price 改成 unit_price" in w.asked[1]["intent"]


def test_changes_first_seen_by_a_hook_still_count(tmp_path):
    w = W(tmp_path)
    rename(w)
    w.h.read("app.py")                                           # Claude Code 的 hook 先看到了人的修改
    assert w.tick(1) == "changed" and w.tick(11) == "executed"


def test_the_agents_own_edits_are_not_the_humans(tmp_path):
    w = W(tmp_path)
    w.h.read("app.py")
    assert w.h.edit("app.py", "x * 0.2", "x * 0.3")[0]           # AI 改的
    assert w.tick(1) is None and w.tick(30) is None and w.asked == []


def test_parse_reply_and_syntax_check():
    p = P.parse_reply('ok {"propose": true, "title": "t", "task": "do", "reason": "r"}')
    assert p.propose and p.task == "do"
    assert not P.parse_reply('{"propose": true, "title": "t", "task": ""}').propose      # 没有任务：不提
    many = P.parse_reply(json.dumps({"propose": True, "title": "t", "reason": "r", "options": [
        {"label": "a", "task": "A"}, {"label": "b", "task": "B"}, {"label": "c", "task": "C"}, {"label": "d", "task": "D"}]}))
    assert many.propose and [o["task"] for o in many.options] == ["A", "B", "C"] and "(2) b：B" in many.text
    assert not P.parse_reply("nothing").propose
    assert syntax_ok("a.py", b"x = 1\n") and not syntax_ok("a.py", b"def f(:\n") and syntax_ok("a.js", b"function(")
    assert "Read,Glob,Grep" in P.DEFAULT_CMD and "{intent}" in P.PROMPT


def test_the_command_proposer_and_executor(tmp_path):
    script = tmp_path / "p.py"
    script.write_text("import sys, os, json\nsys.stdin.read()\n"
                      "print(json.dumps({'propose': True, 'title': os.environ.get('RIGHTOFWAY_INSIDE_JUDGE'), "
                      "'task': os.getcwd(), 'reason': ''}))\n")
    p = P.command_proposer(str(tmp_path), f'"{sys.executable}" "{script}"')({})
    assert p.propose and p.title == "1" and p.task == str(tmp_path)          # 在项目目录里运行
    out = tmp_path / "out.txt"
    script.write_text(f"import sys, os\nopen({str(out)!r}, 'w').write(sys.stdin.read() + os.environ['RIGHTOFWAY_TASK'])\n")
    assert command_executor(str(tmp_path), f'"{sys.executable}" "{script}"')("do it") == 0
    assert out.read_text() == "do it1"


def test_the_human_picks_one_of_several_directions(tmp_path):
    two = P.Proposal(True, "unit_price 返回了字符串，total 会报错", "", "看不出要哪种",
                     ({"label": "保持数字", "task": "KEEP NUMBER"}, {"label": "total 也返回字符串", "task": "MAKE STRING"}))
    w = W(tmp_path, two, answer=1)
    rename(w)
    w.tick(1)
    assert w.tick(11) == "executed" and w.ran == ["MAKE STRING"]
    said = "\n".join(w.said)
    assert "(1) 保持数字" in said and "(2) total 也返回字符串" in said
    assert w.log()[-1] == ("approved", "unit_price 返回了字符串，total 会报错（选了：total 也返回字符串）")


def test_a_command_that_passed_the_hook_but_never_ran_does_not_blind_the_watcher(tmp_path):
    w = W(tmp_path)
    h = w.h
    # 执行者想跑一条命令：过了执行前的 hook，随后被 Claude Code 的权限拦下，没有"执行后"的通知
    h.hook("PreToolUse", tool_name="Bash", tool_input={"command": "python app.py"}, tool_use_id="t-denied")
    rename(w)
    assert w.tick(1) is None and "有一条 AI 的命令正在执行" in "".join(w.said)     # 这时候看不到，但说了为什么
    h.hook("Stop")                                                # 它这一轮结束了：结算掉
    assert h.ledger().pending == {}
    h.human_replace("app.py", "x * 0.2", "x * 0.25")
    assert w.tick(1) == "changed" and w.tick(11) == "executed"


def test_install_registers_the_stop_events(tmp_path):
    from rightofway.code.__main__ import EVENTS
    assert {"Stop", "SubagentStop", "SessionEnd"} <= set(EVENTS)
