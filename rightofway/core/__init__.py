"""RightOfWay 的核心（spec/core.md）：换任何媒介、任何应用、任何 AI 侧都用得上的部分，只有这些。

核心只认识这几个词：单元、作者、版本、归人、暂时不能改、许可单、结算、交还、墓碑、账本。
它不知道单元是什么（属性、行、单元格……），不存内容，不认识任何应用、任何 AI 客户端。

- rules       规则，全是纯函数：判断表（judge）、暂时不能改（temporary）、总闸（gate）、收紧层的出口（tighten）、
              谁做的（observed_author）、一次执行结束后每个单元怎么归类（classify、settle_predicted、settle_window）
- ledger      账本，核心里唯一存东西的地方：标记、两种容器（按位置、按编号）、每个 AI 看过什么、许可单、交还
- positional  按位置的容器里标记怎么跟着位置走（纯函数）
- invariants  三条不变量：账本 = 实际、要保持的保持住了、说的都是真的（只读）
- loops       反复改改不动的东西：数次数，提醒人
- store       账本存盘：追加写的日志，定期压缩，文件锁

意图层（意图记录、判断、主动提议）在 rightofway/layers，通过核心的规则和交还接入。
"""
