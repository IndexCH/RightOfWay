"""意图层的进攻（不在核心里）：人停手之后，看人刚做的修改意味着什么，要不要主动提出一个任务。

和防守读的是同一份意图记录（layers/intent.py）。提不提由模型决定，没有写死的触发条件：模型拿到意图记录和
人这一阵的修改，可以在项目里读文件、搜索（只读），然后回答"提"还是"不提"。意图不充足就不提。
两种情况值得提：人的修改意味着别处要跟着改（把事情做完）；人的修改留下了问题、人可能卡住了（帮忙修）。
看不准人要往哪走时，可以给最多三个方向让人选。提出的任务要人批准才执行；批准和拒绝都是人的行为，
记进意图记录，拒绝过的不再提。

提议由一个可以替换的函数做（Proposer）：收到一份请求（dict），交回 Proposal。默认的实现把请求写成一段话交给
一条命令（默认 `claude -p --tools Read,Glob,Grep`，在项目目录里运行，只能读）。出任何错都算"不提"。"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Callable, Optional

from .intent import INSIDE, split_command

DEFAULT_CMD = 'claude -p --tools "Read,Glob,Grep"'


@dataclass
class Proposal:
    propose: bool = False
    title: str = ""                      # 一句话，给人看
    task: str = ""                       # 只有一个方向时：交给执行的 AI 的完整指令（就是 options[0] 的）
    reason: str = ""                     # 为什么提（或者为什么不提）
    options: tuple = ()                  # 可以选的方向 [{"label", "task"}]：一个，或者拿不准时最多三个

    def __post_init__(self) -> None:
        if self.task and not self.options:
            self.options = ({"label": "", "task": self.task},)
        if self.options and not self.task:
            self.task = self.options[0]["task"]

    @property
    def text(self) -> str:
        if len(self.options) <= 1:
            return f"{self.title}\n{self.task}"
        return self.title + "".join(f"\n({k}) {o['label']}：{o['task']}" for k, o in enumerate(self.options, 1))


Proposer = Callable[[dict], Proposal]

PROMPT = """You are the proactive side of RightOfWay. A human is editing this project by hand. They have just paused.
Look at what they changed and decide whether to OFFER help that an AI agent could carry out for them.
You may read and search files in the current directory to understand the project. Do not modify anything.

The agent that carries out an approved offer can only read and edit files. It cannot run commands, tests or
scripts, so never put "run ..." steps in a task.

An offer is only an offer: the human can ignore it at no cost, and nothing runs unless they approve. So do not hold
back merely because the human might still be working. Hold back when there is nothing useful to offer.

There are two situations worth an offer:

1. Follow-through. The human's change clearly implies work elsewhere that they would otherwise do by hand: they
   renamed or re-signed something and other places still use the old form; they wrote a new function meant to
   replace an old one and callers have not been switched; they changed behaviour and tests or docs now disagree.
   Check the project first: if nothing else needs to change, there is nothing to offer.

2. A problem they may be stuck on. After their change the code will fail or contradicts itself: it will raise an
   error when run, a function and its callers no longer agree (types, arguments, names), or a docstring now says
   something false. Repeated edits to the same place in a short time are a sign of being stuck. Offer to fix it.
   - If it is clear what the human wants, give one option.
   - If there are a few plausible directions, give up to 3 options, one per direction, and let the human choose.
     Each option keeps what the human has decided so far and differs only in the open question.

Do NOT offer when:
- nothing is wrong and nothing follows from the change (a comment, a pure refactor with the same behaviour,
  temporary debug code);
- the file is visibly half-typed (an unfinished statement), as opposed to complete code that has a problem;
- the same or an equivalent offer was already rejected (see 拒绝 entries in the record) and the situation has not
  materially changed since, or it is already approved or done;
- every option would undo or contradict something the human decided (see "现在有效的意图" and the human's edits).

The intent record below lists, oldest first: 人说的 = what the human told an agent; 人改的 = edits the human made by
hand; 推断 = inferred intents; 判断 = earlier verdicts; 提议 / 批准 / 拒绝 = earlier offers and the human's answers.

Output one JSON object and nothing else. Write "title", "reason", "label", "summary" and "task" in the language the human uses:
{{"propose": true | false, "title": "one line the human reads: what is going on and what you offer", "reason": "one or two sentences: why this follows from the human's change, or why you are not offering", "options": [{{"label": "a few words naming this direction", "summary": "one sentence for the human: what would change", "task": "complete instructions for the agent that will do it: what to change, where, and what to leave alone"}}]}}

## Intent record

{intent}

## What the human changed just now (before / after)

{changes}
"""


def build_prompt(req: dict) -> str:
    return PROMPT.format(intent=req.get("intent") or "(empty)", changes=req.get("changes") or "(none)")


def parse_reply(text: str) -> Proposal:
    """从模型的输出里读出 JSON。读不出来、字段不全：不提。"""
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
                    if isinstance(d, dict) and isinstance(d.get("propose"), bool):
                        title = str(d.get("title") or "").strip()
                        opts = [{"label": str(o.get("label") or "").strip(), "task": str(o.get("task") or "").strip(),
                                 "summary": str(o.get("summary") or "").strip()}
                                for o in d.get("options") or () if isinstance(o, dict)]
                        if d.get("task"):
                            opts.insert(0, {"label": "", "task": str(d["task"]).strip()})
                        opts = tuple(o for o in opts if o["task"])[:3]
                        ok = d["propose"] and bool(title) and bool(opts)
                        return Proposal(ok, title, "", str(d.get("reason") or "").strip(), opts if ok else ())
                    break
        start = text.find("{", start + 1)
    return Proposal(False, reason="提议没有给出能读懂的结果")


def command_proposer(root: str, command: Optional[str] = None, timeout: float = 180.0) -> Proposer:
    """把请求交给一条命令：在项目目录里运行（它要能读项目），带上 INSIDE，这样它触发的 RightOfWay hooks 什么都不做。
    命令默认取环境变量 RIGHTOFWAY_PROPOSE_CMD。"""
    argv = split_command(command or os.environ.get("RIGHTOFWAY_PROPOSE_CMD") or DEFAULT_CMD)

    def propose(req: dict) -> Proposal:
        try:
            out = subprocess.run(argv, input=build_prompt(req).encode("utf-8"), capture_output=True, timeout=timeout,
                                 cwd=root, env={**os.environ, INSIDE: "1"})
        except (OSError, subprocess.SubprocessError) as exc:
            return Proposal(False, reason=f"提议没有跑成（{type(exc).__name__}）")
        if out.returncode != 0:
            return Proposal(False, reason=f"提议没有跑成（退出码 {out.returncode}）")
        return parse_reply(out.stdout.decode("utf-8", "replace"))
    return propose
