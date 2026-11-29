"""意图层（不在核心里）：人的意图的记录，以及"AI 这次修改违不违背人的意图"的判断。

人不需要为 RightOfWay 做任何额外的事（不用说"交还"，不用提交）。人改过的单元，AI 能不能再改，分两步：
  1. AI 还没看过人的这一版 → 不能（确定的，核心的判断表；AI 重新读一遍就过了这一步）；
  2. 看过了 → 问这里：这次修改和人的意图一致，就由这一层替人交还这次碰到的单元，放行；
     违背、或者拿不准 → 不放行（拿不准一律按违背算）。
放行之前，人的版本另存一份；放行之后告诉人一声，不需要人回应。

意图记录（IntentLog）：只追加的 JSONL，一行一条；另外生成一份 Markdown 给模型和人看。每条：
  source      stated（人说的：发给 AI 的消息）| edit（看到的人的修改：改前改后的差异）|
              inferred（从人的修改推断的）| decision（一次判断的结果）
  text        一句话；evidence：证据（消息原文、账本里的标记、文件和行）；confidence：high | medium | low
  supersedes  它取代了哪一条（意图转向：旧的不删）
说的和猜的分开：推断的（inferred）不能推翻人说的（stated）。

判断由一个可以替换的函数做（Judge）：收到一份请求（dict），交回 Verdict。默认的实现把请求写成一段话，
交给一条命令（默认 `claude -p`），从它的输出里读出 JSON。出任何错都算"拿不准"。"""
from __future__ import annotations

import json
import os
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

    @property
    def allowed(self) -> bool:
        return self.decision == ALLOW


Judge = Callable[[dict], Verdict]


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
            supersedes: Optional[str] = None) -> dict:
        items = self.entries()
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
                        supersedes=prev["id"] if prev else None)

    def edits_of(self, marks) -> list[dict]:
        marks = set(marks)
        return [e for e in self.entries() if e["source"] == "edit" and e["evidence"].get("mark") in marks]


def render(entries: list[dict], limit: int = 40) -> str:
    """给模型和人看的样子：最近的若干条，被取代的标出来。"""
    gone = {e["supersedes"] for e in entries if e.get("supersedes")}
    names = {"stated": "人说的", "edit": "人改的", "inferred": "推断", "decision": "判断"}
    lines = ["# 人的意图记录（从旧到新）", ""]
    for e in entries[-limit:]:
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(e["time"]))
        tag = names.get(e["source"], e["source"])
        if e["source"] == "inferred":
            tag += f"，把握：{e['confidence']}"
        head = f"- [{e['id']}] {when}（{tag}）"
        if e["id"] in gone:
            head += "（已被后面的取代）"
        if e.get("supersedes"):
            head += f"（取代 {e['supersedes']}）"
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
The agent now wants to make an edit that touches lines the human changed by hand (or restores something the human
deleted). The agent has already read the human's latest version.
Decide whether this edit goes against the human's intent.

The human's intent has two sources, both listed in the "Intent record" below:
- Stated (labelled 人说的): messages the human sent to the agent. These are facts.
- Edits (labelled 人改的): changes the human made by hand, shown as before/after diffs. Infer the direction the human
  is heading from them. Entries labelled 推断 are earlier inferences (guesses); entries labelled 判断 are earlier verdicts.
Newer entries outweigh older ones. What the human stated outweighs what was inferred. A later action by the human
can override something the human said earlier.

How to decide:
- allow: the edit keeps, extends or completes what the human's change achieved, or the human recently and explicitly
  asked for exactly this change.
- refuse: the edit reverts or erases the human's change, or moves in the opposite direction.
- unsure: you cannot tell. If you cannot tell, answer unsure. Do not guess.

Output one JSON object and nothing else. Write "reason" and "human_intent" in the language the human uses:
{{"decision": "allow" | "refuse" | "unsure", "reason": "one or two sentences, addressed to the agent and the human", "human_intent": "one sentence: what you think the human wants on these lines"}}

## Intent record

{intent}

## Places in {path} this edit would touch that the human changed (current content)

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
                        return Verdict(d["decision"], str(d.get("reason") or ""), str(d.get("human_intent") or ""))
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
