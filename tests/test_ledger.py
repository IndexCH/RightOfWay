"""最简核心的账本（core/ledger.py）：按编号的容器、总闸、收紧层、存盘。按位置的容器见 test_core.py、test_code.py。"""
import pytest

from rightofway.core import rules as R
from rightofway.core.ledger import Ledger

C = "scene"


def fresh(**kw):
    led = Ledger(**kw)
    led.baseline(C, keyed=True)
    for a in ("a1", "a2"):
        led.agent(a)
        led.see(a, C)
    return led


@pytest.mark.parametrize("before, raw, final, required, expect", [
    ("x", "x", "x", True, None),                 # 没动过
    ("x", "y", "x", True, R.KEPT),               # 动了要保持的，放回去了
    ("x", "y", "y", True, R.BREACH),             # 动了要保持的，没放回去
    ("x", None, None, True, R.BREACH),           # 删了要保持的
    ("x", "y", "y", False, R.APPLIED),
    (None, "y", "y", False, R.CREATED),
    ("x", None, None, False, R.APPLIED),         # 删除生效
    ("x", "y", "x", False, R.REVERTED),          # 不用保持，却被放回了
    ("x", "x", "z", False, R.SIDE_EFFECT),       # AI 没动，最终却变了
    ("x", "y", "z", False, R.SIDE_EFFECT),
])
def test_classify(before, raw, final, required, expect):
    assert R.classify(before, raw, final, required=required) == expect


def test_a_unit_nobody_changed_is_free():
    led = fresh()
    assert led.keep(C, "a1") == {}


def test_what_the_human_changed_is_kept_until_handed_back():
    led = fresh()
    led.record_units(C, ["leaf#loc"], [], R.HUMAN)
    led.see("a1", C)                                              # 看过也不行：归人
    assert led.keep(C, "a1") == {"leaf#loc": {"reason": R.KEEP_HUMAN}}
    out = led.settle_units(C, "a1", led.keep(C, "a1"), {"leaf#loc": 1, "leaf#col": 1},
                           {"leaf#loc": 2, "leaf#col": 2}, {"leaf#loc": 1, "leaf#col": 2})
    assert out == {R.KEPT: ["leaf#loc"], R.APPLIED: ["leaf#col"]}
    assert led.hand_back(C, units=["leaf#loc"]) == [{"container": C, "units": ["leaf#loc"], "points": 0}]
    assert led.keep(C, "a1") == {}


def test_another_agents_change_must_be_seen_first():
    led = fresh()
    led.settle_units(C, "a1", {}, {"t#s": 1}, {"t#s": 2}, {"t#s": 2})
    assert led.keep(C, "a2") == {"t#s": {"reason": R.KEEP_OTHER_AGENT, "by": "a1"}}
    assert led.unseen_units("a2", C) == {"t#s": "a1"}
    assert led.keep(C, "a1") == {}                                # 它自己的
    led.see("a2", C)
    assert led.keep(C, "a2") == {}


def test_what_the_human_deleted_cannot_be_recreated_until_handed_back():
    led = fresh()
    led.record_units(C, [], ["rock#*"], R.HUMAN)
    keep = led.keep(C, "a1")
    assert keep == {"rock#*": {"reason": R.KEEP_HUMAN, "tomb": True}}
    # AI 建了回来，适配侧又删掉了：保持住了
    assert led.settle_units(C, "a1", keep, {}, {"rock#*": 9}, {}) == {R.KEPT: ["rock#*"]}
    led.hand_back(C)
    assert led.keep(C, "a1") == {}


def test_a_breach_is_recorded_as_the_agents_but_stays_the_humans_and_suspends():
    led = fresh()
    led.record_units(C, ["leaf#loc"], [], R.HUMAN)
    keep = led.keep(C, "a1")
    out = led.settle_units(C, "a1", keep, {"leaf#loc": 1}, {"leaf#loc": 2}, {"leaf#loc": 2})   # 没放回去
    assert out == {R.BREACH: ["leaf#loc"]}
    mark = led.marks[led.containers[C]["units"]["leaf#loc"]]
    assert mark["author"] == "a1" and mark["breach"] and mark["held"] == R.HUMAN
    assert led.keep(C, "a1") == {"leaf#loc": {"reason": R.KEEP_HUMAN}}             # 它自己改的，但仍然归人
    assert led.gate("a1")["reason"] == "suspended" and led.gate("a2") is None
    led.resume("a1")
    assert led.gate("a1") is None
    led.hand_back(C)
    assert led.keep(C, "a1") == {}


def test_an_agent_deleting_the_humans_unit_does_not_make_the_tombstone_the_humans():
    led = fresh()
    led.record_units(C, ["leaf#loc"], [], R.HUMAN)
    led.settle_units(C, "a1", led.keep(C, "a1"), {"leaf#loc": 1}, {}, {})                      # 违规删掉
    assert led.keep(C, "a1") == {}                                # 删的是它自己：可以建回来


def test_the_gate():
    led = fresh()
    led.pause()
    assert led.gate("a1") == {"reason": "paused"}
    led.pause(False)
    led.open_permit("p1", "a2")
    led.doubt_permit("p1")
    assert led.gate("a1")["reason"] == "in_doubt"                 # 查清之前谁都不放行
    led.end_permit("p1")
    assert led.gate("a1") is None


def test_the_tightening_layer_can_only_add():
    def layer(agent, keep):
        return {"extra#x": {"reason": "intent"}, "leaf#loc": {"reason": "weaker"}}
    led = fresh(tighten=layer)
    led.record_units(C, ["leaf#loc"], [], R.HUMAN)
    assert led.keep(C, "a1") == {"leaf#loc": {"reason": R.KEEP_HUMAN}, "extra#x": {"reason": "intent"}}


def test_the_ledger_survives_a_restart_through_deltas():
    led = fresh()
    snap = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
            for k, v in led.snapshot().items()}
    import copy
    snap = copy.deepcopy(snap)
    led.record_units(C, ["leaf#loc"], ["rock#*"], R.HUMAN)
    led.suspend("a2", why="test")
    d1 = copy.deepcopy(led.delta())
    again = Ledger(snap)
    again.apply_delta(d1)
    assert again.keep(C, "a1") == led.keep(C, "a1") != {}
    assert again.gate("a2")["reason"] == "suspended"


def test_forgetting_keeps_marks_that_units_still_point_to():
    led = fresh()
    led.record_units(C, ["leaf#loc"], [], R.HUMAN)
    led.settle_units(C, "a1", led.keep(C, "a1"), {"t#s": 1}, {"t#s": 2}, {"t#s": 2})
    led.forget()
    assert led.keep(C, "a2") == {"leaf#loc": {"reason": R.KEEP_HUMAN}, "t#s": {"reason": R.KEEP_OTHER_AGENT, "by": "a1"}}
    led.see("a2", C)
    led.forget()                                                  # 所有 AI 都看过了：a1 的标记变回基线
    assert "t#s" not in led.containers[C]["units"] and "leaf#loc" in led.containers[C]["units"]
