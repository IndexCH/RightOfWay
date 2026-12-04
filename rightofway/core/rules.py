"""判断规则（spec/core.md 第 3、4 节）。核心里所有"能不能改"都在这里算，别处只调用（P9）。

核心只认识单元：有编号、有指纹、值能写成文字。一个单元是属性、行还是字符，由应用侧决定；这里不知道。

判断表（单元和墓碑都用它；墓碑看的是"删掉它的是谁"）：

  这个单元最后是谁改的                 这个 AI 能不能改
  没人改过（基线），或者已经交还       能
  它自己                               能
  人，或者来源不明                     不能，直到交还。交还是一个事件，谁来触发在核心之外：
                                       人自己，或者替人判断的一层（AI 看过这一版之后，判断它的修改不违背人的意图）
                                       可选的策略"知情才能改"（informed）：和下一行一样，先看过这一版，才能改
  别的 AI（以及适配侧起名的其他作者）   先看过这一版，才能改

"人或来源不明改的、还没交还"是一种状态（hold），和"最后是谁改的"分开记：AI 违规改了人改过的东西，账本照实记这个 AI
改的，但这个单元仍然是人的（第 6 节）。所以先看 hold，再看最后是谁改的。

暂时不能改的情况（temporary）：人正在改（占用），两个 AI 冲突后预留给其中一个，或者适配侧报来的别的暂时原因。
总闸（gate）：人暂停了全部 AI、有一次执行的结果还没查清、这个 AI 违规后被暂停——什么都不放行。

意图层的出口（tighten）：许可单可以被一个可选的层再收紧（多保持一些单元），任何东西都不能放松它。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Optional

# ---------------------------------------------------------------------------
# 统一术语：谁
# ---------------------------------------------------------------------------
HUMAN, AGENT, EXTERNAL = "human", "agent", "external"      # 操作者的种类
BASELINE = "baseline"                 # 基线：没人改过（开始协作前就在的样子）
EXTERNAL_PREFIX = "external:"         # 来源不明：external:<来源>，和人的修改一样保护
UNATTRIBUTED = "external:unattributed"   # 来源不明里最常用的一种：结果没收到的那次执行前后

# ---------------------------------------------------------------------------
# 统一术语：为什么要保持（许可单里每个要保持的单元带一个原因）
# ---------------------------------------------------------------------------
KEEP_HUMAN = "human"                  # 人改过（或来源不明），或者人正在改（占用）
KEEP_OTHER_AGENT = "other_agent"      # 别的 AI 在这个 AI 上次看之后改过（后到的让先到的）
KEEP_RESERVED = "reserved"            # 预留给了另一个 AI
KEEP_LOCKED = "locked"                # 只有人能改的单元（人永远不交还的那种，例如 RightOfWay 自己的配置）


def is_external(author: Optional[str]) -> bool:
    return bool(author) and author.startswith(EXTERNAL_PREFIX)


def category(author: Optional[str], kind: Optional[str] = None) -> str:
    """作者的类别：baseline | human | external | agent。kind 是登记的操作者种类（有的话以它为准）。
    不是人、不是来源不明的，都按 AI 算（包括适配侧自己起名的作者，例如版本控制带来的变化）。"""
    if author is None or author == BASELINE:
        return BASELINE
    if kind == EXTERNAL or is_external(author):
        return EXTERNAL
    if kind == HUMAN:
        return HUMAN
    if kind is None and author == HUMAN:
        return HUMAN
    return AGENT


@dataclass(frozen=True)
class Last:
    """判断一个单元（或一个墓碑）要知道的：最后是谁改的（删的）、那是第几版、现在是不是还归人（hold）。

    author  最后改它的操作者；None 或 BASELINE 表示没人改过（基线）。
    kind    登记的操作者种类（human / agent / external）；不知道时按 author 推断。
    stamp   这一版的版本号，和 AI 看过的版本比（同一个单元、同一个容器里单调增加）。
    held    人或来源不明改过、还没交还时，是谁（人的编号或 external:<来源>）；None 表示不归人。
    """
    author: Optional[str] = None
    kind: Optional[str] = None
    stamp: int = 0
    held: Optional[str] = None


def judge(last: Last, agent: str, seen: Optional[int], informed: bool = False) -> Optional[dict]:
    """判断表：这个 AI 现在能不能改这个单元。返回 None 表示能；否则是要保持的原因
    （{"reason": ..., "by"?: 先改的 AI, "source"?: 来源不明的来源}）。
    seen：这个 AI 看过的这个单元（或容器）的版本；None 表示从没看过。
    informed：可选的策略"知情才能改"。人（或来源不明）改过、还没交还的单元，这个 AI 看过人改成的这一版之后可以改，
    和"别的 AI 改过的，先看过这一版才能改"是同一条规则；没看过的照旧保持。改不改由知道任务的 AI 自己决定，
    核心只保证它是知情的。默认关：人交还之前都不能改。"""
    if last.held and not (informed and seen is not None and seen >= last.stamp):
        return {"reason": KEEP_HUMAN, **({"source": last.held} if is_external(last.held) else {})}
    cat = category(last.author, last.kind)
    if cat == BASELINE or last.author == agent:
        return None
    if cat in (HUMAN, EXTERNAL):
        return None                                   # 人改的、已经交还
    if seen is not None and seen >= last.stamp:
        return None                                   # 别的 AI：这一版它看过了
    return {"reason": KEEP_OTHER_AGENT, "by": last.author}


def may_override(seen: Optional[int], stamp: int, *, informed: bool = False, latest: bool = False,
                 edit_seq: Optional[int] = None, prompt_seq: Optional[int] = None) -> bool:
    """人（或来源不明）改过、还没交还的单元，这个 AI 现在能不能改（两种可选的策略；都关着时不能，直到交还）。

    informed  知情才能改：它看过人改成的这一版（seen >= stamp）。
    latest    以最近的人的指令为先：人的手动修改和人的提示排在同一条时间线上，后来的为准。AI 的写入不是新指令，
              它在执行的是一条旧提示，所以按那条提示的时间算。于是：
                人的修改晚于这个 AI 正在执行的提示（edit_seq > prompt_seq）：修改更新，这次任务里不能改，
                  AI 知不知道都一样（"知道你改了"不等于"你同意它改"）；等人的下一条提示。
                人的修改早于提示：提示更新，AI 看过这一版之后可以改（改不改由知道提示内容的 AI 决定）。
              还没记过提示（prompt_seq 为 None）时，人的修改都算更新的。"""
    if not (informed or latest) or seen is None or seen < stamp:
        return False
    if latest and (prompt_seq is None or (edit_seq is not None and edit_seq > prompt_seq)):
        return False
    return True


def judge_tombstone(last: Last, agent: str, seen: Optional[int], informed: bool = False) -> Optional[dict]:
    """墓碑（删掉的单元）：AI 能不能把它补回来。和单元用同一张表，看的是删掉它的是谁（last.author）：
    人或来源不明删的，人交还之前不能补回；它自己删的能；别的 AI 删的，先看过这次删除。
    AI 违规删掉了人改过的东西时，这个单元仍然归人（hold），但删掉它的是这个 AI——墓碑按删的人算，不按 hold 算。"""
    if category(last.author, last.kind) not in (HUMAN, EXTERNAL):
        last = Last(last.author, last.kind, last.stamp, None)
    return judge(last, agent, seen, informed)


# ---------------------------------------------------------------------------
# 暂时不能改的情况
# ---------------------------------------------------------------------------
def temporary(agent: str, *, other: Optional[dict] = None, reserved: Optional[tuple[str, float]] = None,
              occupied: Optional[str] = None, now: Optional[float] = None) -> Optional[dict]:
    """适配侧报来的暂时原因（other）、预留给别的 AI（没到期）、人正在改（占用）。顺序就是报告原因的顺序。"""
    if other:
        return dict(other)
    if reserved is not None and reserved[0] != agent and reserved[1] > (time.time() if now is None else now):
        return {"reason": KEEP_RESERVED, "by": reserved[0]}
    if occupied:
        return {"reason": KEEP_HUMAN}
    return None


def gate(agent: str, *, paused: bool = False, in_doubt: Optional[dict] = None,
         suspended: Optional[dict] = None) -> Optional[dict]:
    """总闸：这个 AI 现在能不能开始一次新的执行。返回不许的原因，None 表示可以。
      paused     人暂停了全部 AI；
      in_doubt   有一次执行发出去了、结果还没查清：查清之前谁的差异都说不准，所以谁都不开始新的执行；
      suspended  这个 AI 上次违规（或可能违规），被暂停了，等人处理。"""
    if paused:
        return {"reason": "paused"}
    if in_doubt:
        pid = sorted(in_doubt)[0]
        return {"reason": "in_doubt", "permitId": pid, "agent": in_doubt[pid]["agent"]}
    if suspended and agent in suspended:
        return {"reason": "suspended", **suspended[agent]}
    return None


# ---------------------------------------------------------------------------
# 意图层的出口：只能收紧
# ---------------------------------------------------------------------------
Tightener = Callable[[str, dict], dict]


def tighten(agent: str, keep: dict, layer: Optional[Tightener]) -> dict:
    """可选的一层（以后的意图层）看过许可单之后，可以多要求保持一些单元，不能少：它交回的结果里，
    原来要保持的都还在、原因不变；新加的才用它给的原因。没有这一层（None）时原样返回，保护照样成立。"""
    if layer is None:
        return keep
    extra = layer(agent, dict(keep)) or {}
    out = dict(keep)
    for uid, why in extra.items():
        out.setdefault(uid, dict(why))
    return out


# ---------------------------------------------------------------------------
# 谁做的：观察到的变化记在谁名下
# ---------------------------------------------------------------------------
def observed_author(human: str, source: Optional[str] = None) -> str:
    """AI 的执行之外看到的变化：都是人的。说不准是谁的（source：适配侧给的来源，例如结果没查清的那次执行前后）
    记为来源不明 external:<来源>，和人的修改一样保护。"""
    if source:
        return source if source.startswith(EXTERNAL_PREFIX) else EXTERNAL_PREFIX + source
    return human


# ---------------------------------------------------------------------------
# 结算：不能原子执行、事后才知道改了什么的执行
# ---------------------------------------------------------------------------
# 不能原子执行的执行：这么多秒以内结束的，人插进来的可能很小，变化算 AI 的；更久的说不准是谁的
QUICK_WINDOW = 3.0


@dataclass(frozen=True)
class WindowDecision:
    author: str                  # "agent"：算这个 AI 的；"unattributed"：说不准是谁的
    restore: bool = False        # 放回执行前的样子（整个容器），AI 的版本另存一份
    backup_before: bool = False  # 不放回，但把执行前的样子另存一份（可能是人刚打的字），提醒人


def settle_window(*, hits: bool, quick: bool, from_reference: bool, deleted: bool, lost: bool,
                  locked: bool = False) -> WindowDecision:
    """一次不能原子执行的执行（执行期间人也可能在改）结束后，一个容器里的变化算谁的、要不要放回。
    hits：这个变化碰到了这个 AI 不能改的单元；quick：执行很快就结束了（人插进来的可能很小）；
    from_reference：变化之后的样子正好是一个已知的参照（多半是命令做的）；
    deleted：整个容器被删掉了；lost：没等到结束通知（结果没收到），变化一律说不准是谁的；
    locked：只有人能改的容器，碰到了就放回，不管多久。"""
    if locked and hits:
        return WindowDecision("agent", restore=True)
    if not lost and (quick or from_reference or (deleted and hits)):
        return WindowDecision("agent", restore=hits)
    return WindowDecision("unattributed", backup_before=hits)


# ---------------------------------------------------------------------------
# 结算：能原子执行的执行（快照 → 执行 → 放回，一次做完），逐个单元归类
# ---------------------------------------------------------------------------
KEPT, BREACH, REVERTED = "kept", "breach", "reverted"
APPLIED, CREATED, SIDE_EFFECT = "applied", "created", "side_effect"


def classify(before, raw, final, *, required: bool) -> Optional[str]:
    """一次执行结束后，一个单元归哪一类。三个指纹（None：不存在）：执行前、执行后（放回前）、最终。
    required：许可单要求保持它。AI 动过它 = 执行后和执行前不一样。
      最终和执行前一样：AI 没动过 → None（没事发生）；动过、要保持 → kept（保持住了）；动过、不用保持 → reverted（多放回了）。
      最终和执行前不一样：要保持 → breach（违规：没保持住）；
                          不用保持：就是 AI 改成的样子 → applied（执行前没有的是 created）；别的样子 → side_effect（连带变化）。"""
    attempted = raw != before
    if final == before:
        if not attempted:
            return None
        return KEPT if required else REVERTED
    if required:
        return BREACH
    if attempted and final == raw:
        return CREATED if before is None else APPLIED
    return SIDE_EFFECT


@dataclass(frozen=True)
class EditDecision:
    status: str                  # unchanged | applied | applied_extra | restore
    note: str = ""


def settle_predicted(*, actual: Optional[str], known: Optional[str], predicted: Optional[str],
                     hits_if_unpredicted: bool) -> EditDecision:
    """一次事先能算出结果的执行（例如按字符串替换的编辑）结束后，按实际状态结算。参数都是指纹（None：不存在）。
      和账本里一样            → 没有变化；
      和事先算的一样          → 都是这个 AI 的；
      不一样（执行期间别的也在改，或者工具实际做的和算的不一样）→ 算出来的那部分是 AI 的，多出来的说不准是谁的；
      事先没能算出结果        → 按实际差异核对：碰到了不能动的单元就放回（AI 的版本另存一份），否则都是 AI 的。"""
    if actual == known:
        return EditDecision("unchanged")
    if predicted is not None and actual == predicted:
        return EditDecision("applied")
    if predicted is not None:
        return EditDecision("applied_extra")
    if hits_if_unpredicted:
        return EditDecision("restore")
    return EditDecision("applied")


def refuse_whole(hits: dict, separable: bool) -> bool:
    """执行前就知道会改哪些单元时（事先算出了结果、类型化的命令）：碰到了不能改的单元怎么办。
    separable=False（一次编辑里的几行互相关联，例如改名）：整次拒绝，一个单元都不改；
    separable=True（每个单元各自独立，例如一条命令设的几个属性）：去掉不能改的，其余照常。"""
    return bool(hits) and not separable
