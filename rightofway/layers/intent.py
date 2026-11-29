"""意图层（不在核心里）：人的意图的记录，以及"AI 这次修改违不违背人的意图"的判断。

人不需要为 RightOfWay 做任何额外的事（不用说"交还"，不用提交）。人改过的单元，AI 能不能再改，分两步：
  1. AI 还没看过人的这一版 → 不能（确定的，核心的判断表；AI 重新读一遍就过了这一步）；
  2. 看过了 → 问这里：这次修改和人的意图一致，就由这一层替人交还这次碰到的单元，放行；
     违背、或者拿不准 → 不放行（拿不准一律按违背算）。
放行之前，人的版本另存一份；放行之后告诉人一声，不需要人回应。

防守只管一件事（窄）：AI 的修改有没有推翻人的修改。AI 多做了别的事，不归这里拦。

人改过的行一旦放行，就记到了 AI 名下，账本不再保护它。所以放行的同时，判断要交回"这次修改之后仍然有效的意图"，
每条带锚点（anchor）：代码里能确定地查到的东西。以后任何 AI 的修改让一个锚点不再成立，就再问一次判断，
不管那一行现在记在谁名下。锚点只是触发条件：断了不等于拒绝，只是要问。第一版只有两种：
  {"kind": "value", "name": "HANDLING_FEE", "value": "8"}   一个值：value 作为独立的词出现，同一行或上面 12 行以内有 name
  {"kind": "symbol", "name": "price"}                       一个名字还在（函数、类、常量）
有效的意图从清单里退出只按事件：被新的取代、人自己又改了那里、判断确认人要求了相反的修改。不按时间、不按数量。

意图记录（IntentLog）：只追加的 JSONL，一行一条；另外生成一份 Markdown 给模型和人看。每条：
  source      stated（人说的：发给 AI 的消息）| edit（看到的人的修改：改前改后的差异）|
              inferred（从人的修改推断的）| decision（一次判断的结果）| retired（一批意图退出）|
              proposal（主动提出的任务）| approved / rejected（人对提议的回答）
  text        一句话；evidence：证据（消息原文、账本里的标记、文件和行）；confidence：high | medium | low
  supersedes  它取代了哪几条（意图转向：旧的不删）
  有效的意图：带锚点（evidence.anchors）、没被取代的 inferred
说的和猜的分开：推断的（inferred）不能推翻人说的（stated）。

判断由一个可以替换的函数做（Judge）：收到一份请求（dict），交回 Verdict。默认的实现把请求写成一段话，
交给一条命令（默认 `claude -p`），从它的输出里读出 JSON。出任何错都算"拿不准"。"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Callable, Optional

ALLOW, REFUSE, UNSURE = "allow", "refuse", "unsure"
INSIDE = "RIGHTOFWAY_INSIDE_JUDGE"        # 判断用的模型进程带着这个环境变量：它触发的 hooks 什么都不做
MAX_TEXT = 4000


@dataclass
class Verdict:
    decision: str = UNSURE               # allow | refuse | unsure
    reason: str = ""                     # 为什么（告诉 AI 和人）
    human_intent: str = ""               # 判断时对人的意图的读法（记进意图记录，下次接着用）
    intents: tuple = ()                  # 放行时：这次修改之后仍然有效的意图 [{"text", "anchors": [...]}]

    @property
    def allowed(self) -> bool:
        return self.decision == ALLOW


Judge = Callable[[dict], Verdict]


# ---------------------------------------------------------------------------
# 锚点
# ---------------------------------------------------------------------------
NEAR = 12                                 # 值的锚点：name 要在同一行或上面这么多行以内


def _word(token: str, extra: str = "") -> "re.Pattern":
    return re.compile(r"(?<![\w" + extra + r"])" + re.escape(token) + r"(?![\w" + extra + r"])")


def clean_anchor(a) -> Optional[dict]:
    """模型交回的锚点：只留认识的两种、字段齐全的。"""
    if not isinstance(a, dict):
        return None
    name, value = str(a.get("name") or "").strip(), str(a.get("value") or "").strip()
    if a.get("kind") == "symbol" and name:
        return {"kind": "symbol", "name": name}
    if a.get("kind") == "value" and value:
        return {"kind": "value", "name": name, "value": value}
    return None


def anchor_holds(a: dict, text: Optional[str]) -> bool:
    """这个锚点在这份内容里成立吗。text 为 None：文件不存在。"""
    if text is None:
        return False
    if a["kind"] == "symbol":
        return bool(_word(a["name"]).search(text))
    lines = text.splitlines()
    value, name = _word(a["value"], "."), _word(a["name"]) if a.get("name") else None
    for k, line in enumerate(lines):
        if value.search(line) and (name is None or any(name.search(x) for x in lines[max(0, k - NEAR):k + 1])):
            return True
    return False


def anchor_text(a: dict) -> str:
    if a["kind"] == "symbol":
        return f"名字 {a['name']} 还在"
    return (f"{a['name']} 那里的值是 {a['value']}" if a.get("name") else f"值 {a['value']} 还在")


# ---------------------------------------------------------------------------
# 意图记录
# ---------------------------------------------------------------------------
class IntentLog:
    def __init__(self, folder: str) -> None:
        self.path = os.path.join(folder, "intent.jsonl")
        self.md_path = os.path.join(folder, "intent.md")

    def entries(self) -> list[dict]:
        out = []
        try:
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        break                      # 最后一行没写完：到这里为止
        except OSError:
            pass
        return out

    def add(self, source: str, text: str, evidence: Optional[dict] = None, confidence: str = "high",
            supersedes=None) -> dict:
        items = self.entries()
        supersedes = [supersedes] if isinstance(supersedes, str) else list(supersedes or ())
        e = {"id": f"i{len(items) + 1}", "time": round(time.time(), 3), "source": source, "text": text[:MAX_TEXT],
             "evidence": evidence or {}, "confidence": confidence, "supersedes": supersedes}
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        with open(self.md_path, "w", encoding="utf-8") as fh:
            fh.write(render(items + [e]))
        return e

    def infer(self, text: str, marks: list[str], path: str) -> Optional[dict]:
        """记下一条从人的修改推断出的意图。和上一条针对同一处的推断一样就不重复记；不一样，就是转向（取代上一条）。"""
        text = text.strip()
        if not text:
            return None
        prev = next((e for e in reversed(self.entries()) if e["source"] == "inferred"
                     and set(e["evidence"].get("marks") or ()) & set(marks)), None)
        if prev is not None and prev["text"] == text:
            return None
        return self.add("inferred", text, {"marks": sorted(marks), "path": path}, "medium",
                        supersedes=prev["id"] if prev and not prev["evidence"].get("anchors") else None)

    # ---- 有效的意图（带锚点、没被取代）
    def active(self, path: Optional[str] = None) -> list[dict]:
        items = self.entries()
        gone = superseded(items)
        return [e for e in items if e["source"] == "inferred" and e["evidence"].get("anchors") and e["id"] not in gone
                and (path is None or e["evidence"].get("path") == path)]

    def broken(self, path: str, old: Optional[str], new: Optional[str]) -> list[dict]:
        """把 path 的内容从 old 改成 new，会让哪些有效的意图的锚点不再成立（原来成立、改完不成立）。"""
        return [e for e in self.active(path)
                if any(anchor_holds(a, old) and not anchor_holds(a, new) for a in e["evidence"]["anchors"])]

    def retire(self, ids, why: str, path: str) -> None:
        if ids:
            self.add("retired", why, {"path": path}, supersedes=sorted(ids))

    def keep(self, path: str, intents, new: Optional[str], concerned, marks=()) -> list[dict]:
        """一次放行之后：记下判断交回的、仍然有效的意图（锚点要在改完的内容里确实成立；和已有的一样就不重复记），
        concerned 里的旧意图由它们取代；一条都没交回，旧的就退出（人要求了相反的修改）。"""
        have = {json.dumps(e["evidence"]["anchors"], sort_keys=True) for e in self.active(path)
                if e["id"] not in set(concerned)}
        out, concerned = [], sorted(concerned)
        for it in intents or ():
            if not isinstance(it, dict):
                continue
            anchors = [a for a in (clean_anchor(x) for x in it.get("anchors") or ()) if a and anchor_holds(a, new)]
            key = json.dumps(anchors, sort_keys=True)
            text = str(it.get("text") or "").strip()
            if not anchors or not text or key in have:
                continue
            have.add(key)
            out.append(self.add("inferred", text, {"path": path, "anchors": anchors, "marks": sorted(marks)}, "medium",
                                supersedes=concerned))
        if concerned and not out:
            self.retire(concerned, "判断放行了改动这些意图的修改，没有留下新的", path)
        return out

    def edits_of(self, marks) -> list[dict]:
        marks = set(marks)
        return [e for e in self.entries() if e["source"] == "edit" and e["evidence"].get("mark") in marks]


def superseded(entries: list[dict]) -> set:
    out = set()
    for e in entries:
        s = e.get("supersedes")
        out.update([s] if isinstance(s, str) else s or ())
    return out


def render(entries: list[dict], limit: int = 40) -> str:
    """给模型和人看的样子：先是现在有效的意图（带锚点），再是最近的若干条记录，被取代的标出来。"""
    gone = superseded(entries)
    names = {"stated": "人说的", "edit": "人改的", "inferred": "推断", "decision": "判断", "retired": "退出",
             "proposal": "提议", "approved": "批准", "rejected": "拒绝"}
    lines = ["# 现在有效的意图", ""]
    live = [e for e in entries if e["source"] == "inferred" and e["evidence"].get("anchors") and e["id"] not in gone]
    for e in live:
        lines.append(f"- [{e['id']}] {e['evidence'].get('path', '')}：{e['text']}（锚点："
                     + "；".join(anchor_text(a) for a in e["evidence"]["anchors"]) + "）")
    if not live:
        lines.append("（没有）")
    lines += ["", "# 人的意图记录（从旧到新）", ""]
    for e in entries[-limit:]:
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(e["time"]))
        tag = names.get(e["source"], e["source"])
        if e["source"] == "inferred":
            tag += f"，把握：{e['confidence']}"
        head = f"- [{e['id']}] {when}（{tag}）"
        if e["id"] in gone:
            head += "（已被后面的取代）"
        sup = e.get("supersedes")
        if sup:
            head += f"（取代 {sup if isinstance(sup, str) else '、'.join(sup)}）"
        body = e["text"].strip()
        lines.append(head + ("\n\n" + _indent(body) + "\n" if "\n" in body else " " + body))
    return "\n".join(lines) + "\n"


def _indent(text: str) -> str:
    return "\n".join("      " + ln for ln in text.splitlines())


# ---------------------------------------------------------------------------
# 判断
# ---------------------------------------------------------------------------
PROMPT = """You are the intent judge of RightOfWay. A human and an AI agent are editing the same project at the same
time, and the human's intent has priority.
The agent now wants to make an edit that would change something the human decided: lines the human changed by hand
(the agent has read the human's latest version), something the human deleted, or an intent still in force.

Your question is narrow: does this edit UNDO or CONTRADICT what the human decided at the places listed below?
Whether the rest of the edit is a good idea, or does more than the human asked for, is NOT your question. Extra work
that leaves the human's decisions intact is allowed.

The human's intent has two sources, both in the "Intent record" below:
- Stated (labelled 人说的): messages the human sent to the agent. These are facts.
- Edits (labelled 人改的): changes the human made by hand, shown as before/after diffs. Infer what the human decided.
"现在有效的意图" lists intents still in force, each with anchors (checkable facts about the code). Entries labelled 推断
are earlier inferences (guesses); 判断 are earlier verdicts; 退出 marks intents that are no longer in force.
Newer entries outweigh older ones. What the human stated outweighs what was inferred. A later action by the human
can override something the human said earlier.

How to decide:
- allow: the edit keeps what the human decided (possibly moved, renamed or restructured, with the same effect), or
  the human recently and explicitly asked for exactly this change.
- refuse: the edit reverts or erases the human's change, or sets things the opposite way, without the human asking.
- unsure: you cannot tell. If you cannot tell, answer unsure. Do not guess.

If you allow, also say which of the human's decisions concerned here are STILL IN FORCE AFTER the edit, so they stay
protected later ("intents"). Give each one or more anchors that hold in the file AFTER the edit. Two kinds only:
  {{"kind": "value", "name": "<constant or function the value belongs to>", "value": "<the literal, e.g. 8 or 1.3>"}}
  {{"kind": "symbol", "name": "<a function, class or constant name that must keep existing>"}}
Only list decisions the human made (values the human set, names the human chose, things the human added). If the
human asked for the opposite and the old decision is gone, leave it out. At most 5. Otherwise use [].

Output one JSON object and nothing else. Write "reason", "human_intent" and intent "text" in the language the human uses:
{{"decision": "allow" | "refuse" | "unsure", "reason": "one or two sentences, addressed to the agent and the human", "human_intent": "one sentence: what the human decided at these places", "intents": [{{"text": "one sentence", "anchors": [...]}}]}}

## Intent record

{intent}

## What this edit to {path} would change that the human decided

{touched}

## The human's changes at these places (before / after)

{human_diffs}

## The edit the agent wants to make ({tool})

{edit}
"""


def build_prompt(req: dict) -> str:
    return PROMPT.format(intent=req.get("intent") or "(empty)", path=req.get("path", ""),
                         touched=req.get("touched") or "(none)", human_diffs=req.get("human_diffs") or "(no diff recorded)",
                         tool=req.get("tool", ""), edit=req.get("edit") or "(none)")


def parse_reply(text: str) -> Verdict:
    """从模型的输出里读出 JSON。读不出来、字段不对：拿不准。"""
    start = text.find("{")
    while start != -1:
        depth = 0
        for k in range(start, len(text)):
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        d = json.loads(text[start:k + 1])
                    except ValueError:
                        break
                    if isinstance(d, dict) and d.get("decision") in (ALLOW, REFUSE, UNSURE):
                        its = d.get("intents")
                        return Verdict(d["decision"], str(d.get("reason") or ""), str(d.get("human_intent") or ""),
                                       tuple(its) if isinstance(its, list) else ())
                    break
        start = text.find("{", start + 1)
    return Verdict(UNSURE, "判断没有给出能读懂的结果")


def split_command(command: str, windows: Optional[bool] = None) -> list[str]:
    """命令行 → 参数列表。Windows 上路径里的反斜杠照原样留着，只去掉两头的引号；程序名按 PATH 找到完整路径
    （这样 npm 装的 claude.cmd 这类也能找到）。"""
    windows = os.name == "nt" if windows is None else windows
    if windows:
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in shlex.split(command, posix=False)]
    else:
        parts = shlex.split(command)
    if parts:
        parts[0] = shutil.which(parts[0]) or parts[0]
    return parts


def command_judge(command: Optional[str] = None, timeout: float = 45.0) -> Judge:
    """把请求交给一条命令判断：请求写成一段话从标准输入送进去，从标准输出读结果。
    命令默认取环境变量 RIGHTOFWAY_JUDGE_CMD，没有就是 `claude -p`。在临时目录里运行，并带上 INSIDE 这个环境变量，
    这样它不会读到这个项目的配置，它触发的 RightOfWay hooks 也什么都不做。"""
    argv = split_command(command or os.environ.get("RIGHTOFWAY_JUDGE_CMD") or "claude -p")

    def judge(req: dict) -> Verdict:
        try:
            out = subprocess.run(argv, input=build_prompt(req).encode("utf-8"), capture_output=True, timeout=timeout,
                                 cwd=tempfile.gettempdir(), env={**os.environ, INSIDE: "1"})
        except (OSError, subprocess.SubprocessError) as exc:
            return Verdict(UNSURE, f"判断没有跑成（{type(exc).__name__}）")
        if out.returncode != 0:
            return Verdict(UNSURE, f"判断没有跑成（退出码 {out.returncode}）")
        return parse_reply(out.stdout.decode("utf-8", "replace"))
    return judge


def default_judge() -> Optional[Judge]:
    """Claude Code 这条路默认开着意图判断；RIGHTOFWAY_INTENT=0 关掉（关掉之后人改过的行只有人交还才能改）。"""
    if os.environ.get("RIGHTOFWAY_INTENT", "1").strip().lower() in ("0", "off", "false", "no"):
        return None
    return command_judge()
