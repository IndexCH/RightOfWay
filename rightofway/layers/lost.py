"""结果没收到的执行，按应用侧的执行日志查清（design_v0.5.md 14.2、14.8）。日志的状态名是接入代码的约定，所以不在核心里。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(frozen=True)
class LostDecision:
    action: str                  # settle | finish | not_executed | unattributed | wait
    executed: bool = False       # unattributed 时：确知执行了（开始了、没交回结果）
    why: str = ""


def resolve_lost(*, journal: int, status: Optional[str], same_boot: bool, seen: bool, has_token: bool,
                 app_restarted: bool) -> LostDecision:
    """一次发出去、结果没收到的执行，按应用侧记的日志查清。只有两种情况能说"没执行"：应用记了 not_executed；
    或者应用执行前就记"开始了"（journal ≥ 2），而这次启动以来根本没收到过这张许可单。开始了、没交回结果的，是
    "执行了，结果说不清"，不是"没执行"。查不回来的差异说不准是谁的，按人的修改保护。"""
    if not journal:
        return LostDecision("unattributed", why="接入代码不记执行结果")
    if status == "done":
        return LostDecision("settle")
    if status == "begun" and has_token and same_boot:
        return LostDecision("finish")
    never_arrived = status is None and same_boot and not seen and journal >= 2
    if status == "not_executed" or never_arrived:
        return LostDecision("not_executed")
    if status in ("started", "failed", "begun") or (same_boot and seen):
        why = {"started": "执行开始了，但没有交回结果", "failed": "执行了，但收尾出错，结果交不回来",
               "begun": "工具调用开始了，收尾的状态没了"}.get(status, "收到过这张许可单，结果已经不在日志里")
        return LostDecision("unattributed", executed=True, why=why)
    why = ("应用重新打开过，记的结果没了" if app_restarted
           else "接入代码执行前不记\"开始了\"，查不到结果不能说明没执行" if status is None else "执行状态说不清")
    return LostDecision("unattributed", why=why)


def resolve_failed_finish(status: Optional[str]) -> LostDecision:
    """补做工具调用的收尾时出错了：看应用侧的日志。收尾在应用里出错（记了 failed）→ 执行了，结果说不清；
    记了 done → 照常结算；还是 begun → 请求没到应用（传输的问题），继续等。"""
    if status == "failed":
        return LostDecision("unattributed", executed=True, why="工具调用之后的收尾出错，结果交不回来")
    if status == "done":
        return LostDecision("settle")
    return LostDecision("wait")


def suspects(plan: dict[str, list[str]], keep_alive: Iterable[str], before: dict, after: dict) -> list[str]:
    """确知执行了、结果却说不清时：许可单里要保持的（以及不许删的祖先），现在和发出前不一样的对象。
    可能是 AI 改了、没恢复成：和违规一样提醒人、暂停这个 AI，人看过再让它继续（14.8）。
    before / after：{对象编号: {"fp", "aspects": {面: 指纹}}}。"""
    out = set()
    for g, faces in (plan or {}).items():
        b, a = before.get(g), after.get(g)
        if b is None:
            continue
        if a is None:
            out.add(g)
        elif "*" in faces:
            if a.get("fp") != b.get("fp"):
                out.add(g)
        elif any((a.get("aspects") or {}).get(f) != (b.get("aspects") or {}).get(f) for f in faces):
            out.add(g)
    out |= {g for g in keep_alive or () if g in before and g not in after}
    return sorted(out)
