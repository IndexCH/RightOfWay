"""文本文件这一侧 + 核心，对 AI 侧的那一层（core/interfaces.py 的 Session）。

AI 侧（例如 Claude Code 的 hooks）只说"AI 想做什么、做完了"，这里：读账本、看见人的修改（ledger.observe）、
事先能算出结果的修改先算出来（按字符串替换的编辑、整份写入）、问核心能不能改、照做（开许可单、放回文件）、
写说明（messages.py）、存盘。每个方法是一次完整的来回（加锁、读账本、做完存回去）。"""
from __future__ import annotations

import os
from typing import Optional

from ..core import loops as LOOPS
from ..core import rules as R
from ..layers import intent as I
from ..layers.interfaces import Decision, Intent, Outcome
from . import messages as M
from .ledger import LOCKED, CodeLedger, sha256, text_diff
from .messages import changes_text, human_revert_text, human_unsure_text, loop_text, refusal_text, revert_text, \
    unsure_text

EDIT_TOOLS = ("Edit", "MultiEdit", "Write", "NotebookEdit")
REPEAT = 3                                                             # 同一处被拒到第几次时提醒人
# 这一侧的能力（不是 3D 那样连接时自测，而是固定的：文件就是字节）
CAPABILITIES = {"predict": True, "atomic": False, "around": False, "restore": True, "restore_deleted": True,
                "identity": True, "journal": False, "editing": False}


def simulate(tool: str, ti: dict, cur: Optional[bytes]) -> Optional[bytes]:
    """按编辑的参数算出执行之后文件的内容（字符串替换，和 Claude Code 的 Edit 一样）。算不出来返回 None。"""
    if tool == "Write":
        c = ti.get("content")
        return c.encode("utf-8", "surrogateescape") if isinstance(c, str) else None
    if tool == "Edit":
        return _edit(cur, ti.get("old_string"), ti.get("new_string"), bool(ti.get("replace_all")))
    if tool == "MultiEdit":
        data = cur
        for e in ti.get("edits") or []:
            data = _edit(data, e.get("old_string"), e.get("new_string"), bool(e.get("replace_all")))
            if data is None:
                return None
        return data
    return None


def _edit(cur: Optional[bytes], old, new, replace_all: bool) -> Optional[bytes]:
    if cur is None or not isinstance(old, str) or not isinstance(new, str) or old == "":
        return None
    text = cur.decode("utf-8", "surrogateescape")
    if text.count(old) == 0 and "\r\n" in text and "\r\n" not in old:      # 文件是 CRLF、编辑里写的是 LF
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    n = text.count(old)
    if n == 0 or (n > 1 and not replace_all):
        return None
    out = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    return out.encode("utf-8", "surrogateescape")


def _text(data: Optional[bytes]) -> Optional[str]:
    return None if data is None else data.decode("utf-8", "replace")


class TextSession:
    def __init__(self, root: str, home: Optional[str] = None, judge: Optional[I.Judge] = None) -> None:
        """judge：意图判断（layers/intent.py）。有它，人改过的行不用人交还：AI 看过人的这一版之后，它的修改不违背
        人的意图就放行。没有它（None），人改过的行只有人交还（或提交）之后 AI 才能改。"""
        self.led = CodeLedger(root, home)
        self.judge = judge
        self.intent = I.IntentLog(self.led.dir)

    def capabilities(self) -> dict:
        return dict(CAPABILITIES)

    def _enter(self, agent: str, name: str) -> None:
        self.led.agent(agent, name)
        self._absorb()

    def _absorb(self) -> list[dict]:
        """看一眼磁盘：上一次之后的变化是人的。返回这次看到的人的修改 [{"path", "mark", "diff"}]。"""
        self.led.observe()
        seen = list(self.led.human_changes)
        for c in self.led.human_changes:                # 人的每次修改记进意图记录（改前改后）：推断意图的依据
            self.intent.add("edit", c["diff"], {"path": c["path"], "mark": c["mark"]})
            now = _text(self.led.content(c["path"])) if c["path"] in self.led.files else None
            stale = [e["id"] for e in self.intent.active(c["path"])     # 人自己又改了那里：旧的意图退出
                     if not all(I.anchor_holds(a, now) for a in e["evidence"]["anchors"])]
            self.intent.retire(stale, "人自己又改了这里", c["path"])
        self.led.human_changes.clear()
        return seen

    def observe_human(self) -> list[dict]:
        """没有 AI 在动手时也看一眼（持续监视用）：记下人的修改，交回这次新看到的。"""
        with self.led.open():
            return self._absorb()

    # ------------------------------------------------------------------
    def intro(self, agent: str, name: str) -> list[str]:
        with self.led.open():
            self._enter(agent, name)
            return M.session_start_lines(self.led.protected_regions(), intent=self.judge is not None)

    def prompt(self, agent: str, name: str, text: str, human: bool = True) -> tuple[bool, list[str]]:
        from .hooks import parse_release
        led = self.led
        with led.open():
            self._enter(agent, name)
            specs, only = parse_release(text, led) if human else ([], False)
            done = []
            for path, a, b in specs:
                done += led.release(path, a, b)
            if done:
                what = M.release_summary(done)
                for other in list(led.agents):
                    led.note(other, f"人把这些交还给了 AI，现在可以改了：{what}。")
            if only:
                return True, [("RightOfWay：已交还 " + "；".join(d["path"] for d in done) + "。") if done else
                              "RightOfWay：没有找到可以交还的（这些行没有受保护）。"]
            if human and text.strip():
                self.intent.add("stated", text.strip(), {"agent": agent})      # 人说的：意图记录里最硬的一类
            texts = led.take_notes(agent)
            fresh = led.unseen(agent, untold=True)
            if fresh:
                texts.append("你上次看之后，别人改了这些地方：\n" + changes_text(led, agent, fresh))
                led.tell(agent, fresh)
            return False, texts

    def begin(self, agent: str, name: str, intent: Intent) -> Decision:
        """AI 要做一件事：放行还是拒绝。碰到人改过的行、需要问意图判断时分两段做：先在锁里算出要问什么，
        放开锁去问（模型要几秒到几十秒，不能一直占着账本），再回到锁里按答案做；这期间情况变了就让 AI 重试。"""
        got = self._begin(agent, name, intent, None)
        if isinstance(got, Decision):
            return got
        request, key = got
        try:
            verdict = self.judge(request)
        except Exception as exc:                        # 判断出任何错：拿不准，按违背处理
            verdict = I.Verdict(I.UNSURE, f"判断出错（{type(exc).__name__}）")
        return self._begin(agent, name, intent, (verdict, key))

    def _begin(self, agent: str, name: str, intent: Intent, answer):
        led = self.led
        with led.open():
            self._enter(agent, name)
            tid = intent.ticket or f"t-{led.state['n']}"
            if intent.kind == "command":
                timeout = intent.payload.get("timeout")
                led.begin_bash(agent, tid, (float(timeout) / 1000.0) if isinstance(timeout, (int, float)) else 600.0)
                return Decision()
            if intent.kind != "edit" or intent.tool not in EDIT_TOOLS:
                return Decision()
            path = led.relpath(str(intent.target)) if intent.target else None
            if path is None:
                return Decision()                       # 不在这个项目里
            if path in LOCKED:
                return Decision(False, f"这次编辑没有执行：{path} 是 RightOfWay 的配置，只有人能改。")
            known = path in led.files
            if not known and (os.path.exists(led.abspath(path)) or self._ignored(path)):
                return Decision()                       # git 忽略的文件、太大的文件：不管
            cur = led.content(path) if known else None
            new = simulate(intent.tool, intent.payload, cur)
            if new is not None:
                hits = led.check(agent, path, new)      # 事先算出了结果：按结果核对
            elif intent.tool == "NotebookEdit":         # 算不出结果、执行了一定会改：文件里有对它受保护的部分，就整次拒绝
                hits = led.core.all_protected(path, agent)
            else:
                hits = {}                               # 例如 old_string 找不到：工具多半会自己报错；万一改了，事后核对
            alert = ""
            askable = bool(hits) and self._askable(agent, hits)
            # 这次修改会让哪些仍然有效的意图的锚点不再成立（那些行现在可能已经不在人名下了）
            broken = self.intent.broken(path, _text(cur), _text(new)) if self.judge is not None and new is not None \
                and (askable or not hits) else []
            if self.judge is not None and (askable or broken):
                # 碰到的都是人改过、AI 已经看过的，或者动到了有效的意图：问意图判断，不用人交还
                key = [sorted(hits), sorted(e["id"] for e in broken), sha256(cur), sha256(new)]
                if answer is None:
                    return self._request(agent, path, hits, broken, cur, new, intent.tool), key
                verdict, asked = answer
                if asked != key:
                    return Decision(False, f"这次 {intent.tool} 没有执行：判断期间 {path} 又变了。重新读一遍这个文件再试。")
                marks = sorted(hits)
                if not verdict.allowed or not verdict.intents:
                    self.intent.infer(verdict.human_intent, marks, path)
                self.intent.add("decision", f"{name} 的 {intent.tool}（{path}）：{verdict.decision}。{verdict.reason}",
                                {"path": path, "marks": marks, "agent": agent, "decision": verdict.decision})
                if not verdict.allowed:
                    loops = LOOPS.count(led.agent(agent)["refusals"], hits, REPEAT)
                    d = Decision(False, M.intent_refusal_text(led, path, hits, intent.tool, verdict, broken))
                    if loops:
                        d.alert = M.intent_loop_text(path, hits, loops, verdict)
                    led.log("refused", agent=agent, path=path, marks=marks, by="intent")
                    return d
                backup = led._backup(path, cur, tid, "human") if cur is not None else None   # 人的版本先另存一份
                done = led.core.hand_back_hits(path, hits, by="intent")
                self.intent.keep(path, verdict.intents, _text(new), [e["id"] for e in broken], marks)
                led.log("intent_allowed", agent=agent, path=path, marks=marks, backup=backup)
                alert = M.intent_allowed_text(path, done, verdict, backup, broken)
                hits = led.check(agent, path, new)      # 交还之后再核对一遍：应该什么都碰不到了
            if R.refuse_whole(hits, separable=False):   # 一次编辑里的几行互相关联（例如改名）：整次拒绝
                loops = LOOPS.count(led.agent(agent)["refusals"], hits, REPEAT)
                d = Decision(False, refusal_text(led, agent, path, hits, intent.tool, intent=self.judge is not None))
                if loops:
                    d.alert = loop_text(led, path, hits, loops)
                led.log("refused", agent=agent, path=path, marks=sorted(hits))
                return d
            led.begin_edit(agent, tid, path, new, intent.tool)
            return Decision(alert=alert)

    def _askable(self, agent: str, hits: dict[str, dict]) -> bool:
        """这次碰到的全是归人的（人改的、来源不明的），而且这个 AI 都看过了。有一处不是，就不问，直接按判断表拒绝。"""
        core = self.led.core
        return all(m != R.KEEP_LOCKED and core.held(m) and core.has_seen(agent, m) for m in hits)

    def _request(self, agent: str, path: str, hits: dict[str, dict], broken: list[dict], cur: Optional[bytes],
                 new: Optional[bytes], tool: str) -> dict:
        """交给意图判断的材料：意图记录、这次会动到的人定下的东西（人改过的行现在的内容、会被动到的有效意图）、
        人当时的修改、AI 想做的修改。"""
        led = self.led
        rows = [ln for m, d in sorted(hits.items()) for ln in M.region_lines(led, path, d)]
        rows += [f"- 有效的意图 [{e['id']}]：{e['text']}（这次修改之后不再成立的锚点："
                 + "；".join(I.anchor_text(a) for a in e["evidence"]["anchors"]
                            if I.anchor_holds(a, _text(cur)) and not I.anchor_holds(a, _text(new))) + "）"
                 for e in broken]
        touched = "\n".join(rows)
        diffs = "\n\n".join(f"[{e['id']}]\n{e['text']}" for e in self.intent.edits_of(hits))
        return {"intent": I.render(self.intent.entries()), "path": path, "touched": touched, "human_diffs": diffs,
                "tool": tool, "edit": text_diff(path, cur, new), "agent": agent, "marks": sorted(hits),
                "broken": [e["id"] for e in broken]}

    def end(self, agent: str, name: str, intent: Intent, failed: bool = False) -> Outcome:
        led = self.led
        with led.open():
            self._enter(agent, name)
            tid = self._match(agent, intent, intent.ticket or f"t-{led.state['n']}")
            out = Outcome(texts=led.take_notes(agent))
            if intent.kind == "edit" and intent.tool in EDIT_TOOLS and tid in led.pending:
                rep = led.settle_edit(tid)
                out.report = rep
                if rep["status"] == "reverted":
                    out.texts.append(revert_text(led, agent, [rep], intent.tool))
                    out.alerts.append(human_revert_text(led, [rep]))
                elif rep["status"] == "applied":
                    if rep.get("unattributed"):
                        out.texts.append(M.extra_text(rep["path"]))
                    fresh = led.unseen(agent, rep["path"], untold=True)
                    if fresh:
                        out.texts.append("你改的这个文件里，还有你没看过的变化：\n" + changes_text(led, agent, fresh))
                        led.tell(agent, fresh)
            elif intent.kind == "command" and tid in led.pending:
                rep = led.settle_bash(tid)
                out.report = rep
                if rep["reverted"]:
                    out.texts.append(revert_text(led, agent, rep["reverted"], intent.tool, files_changed=rep["files"]))
                    out.alerts.append(human_revert_text(led, rep["reverted"]))
                if rep["unsure"]:
                    out.texts.append(unsure_text(rep))
                    if any(u["hits"] for u in rep["unsure"]):
                        out.alerts.append(human_unsure_text(led, rep))
            return out

    def finish(self, agent: str, name: str, whole_session: bool = False) -> int:
        """这个 AI 这一轮结束了（或者会话结束了）：它名下还开着的执行不可能还在跑，按实际状态结算掉。
        例如一条命令过了执行前的 hook、随后被权限拦下没有执行：没有"执行后"的通知，不结算的话，
        账本会一直以为有命令在跑，这期间人的修改都看不到。whole_session：连同它的子 AI。返回结算了几个。"""
        led = self.led
        with led.open():
            mine = [t for t, op in sorted(led.pending.items())
                    if op.get("agent") == agent or (whole_session and str(op.get("agent", "")).startswith(agent + "/"))]
            for tid in mine:
                if led.pending[tid].get("kind") == "command":
                    led.settle_bash(tid)
                else:
                    led.settle_edit(tid)
            self._absorb()
            return len(mine)

    def look(self, agent: str, name: str, target: Optional[str]) -> list[str]:
        led = self.led
        with led.open():
            self._enter(agent, name)
            path = led.relpath(str(target)) if target else None
            texts: list[str] = []
            if path is not None and path in led.files:
                fresh = led.unseen(agent, path, untold=True)
                if fresh:
                    texts.append("这个文件在你上次看之后有这些变化：\n" + changes_text(led, agent, fresh))
                    led.tell(agent, fresh)
                led.see(agent, path)
            return texts

    # ------------------------------------------------------------------
    def _ignored(self, path: str) -> bool:
        if not self.led.git:
            return False
        return self.led._run_git("check-ignore", "-q", "--", path) is not None

    def _match(self, agent: str, intent: Intent, tid: str) -> str:
        """执行之后的事件对上执行之前记下的那一次：按编号；没有的话，找这个 AI 最近一次同类、同一个文件的。"""
        led = self.led
        if tid in led.pending:
            return tid
        path = led.relpath(str(intent.target)) if intent.target else None
        cands = [(op.get("time", 0), t) for t, op in led.pending.items() if op.get("agent") == agent and (
            (intent.kind == "command" and op.get("kind") == "command") or
            (intent.kind == "edit" and op.get("kind") == "edit" and op.get("path") == path))]
        return max(cands)[1] if cands else tid
