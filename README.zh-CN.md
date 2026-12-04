# RightOfWay

**人和 AI 同时改同一个项目时，人的意图有先行权。**

RightOfWay 站在 AI 编程 agent 和你的文件之间。你照常在编辑器里干活，不需要为它做任何额外的事：不用加锁，不用说"交还"，也不用靠提交来放开自己改过的行。它从你对 agent 说的话和你亲手做的修改里读出你的意图，然后用在两个方向上：

- **防守。** agent 不能推翻或违背你定下的东西。它的修改在写入之前先被检查。
- **进攻。** 你停手时，它可能主动提出帮你把事情做完。你批准了才会执行。

目前通过 hooks 支持 [Claude Code](https://code.claude.com)；在另一个分支上，也支持通过 MCP 操作的应用（目前是 Blender）。状态：研究预览。

[English](README.md)

## 架构

```mermaid
flowchart TD
    H["你，在编辑器里"] -->|直接改，不会被拦| F[("项目文件")]
    A["AI agent"] --> K["Hooks<br/>agent 每次动手前后都运行"]
    K -->|只有放行的修改| F
    K -->|动到了你定下的东西？| J["意图判断"]
    W["监视进程"] -->|你停手了| P["提议者"]
    P -->|提议| H
    H -->|批准| X["执行者"]
    X --> K
    K <--> S[("账本 + 意图记录")]
    W <--> S
```

| 层 | 位置 | 做什么 |
|---|---|---|
| 核心 | `rightofway/core` | 规则和账本。不认识代码，也不认识任何具体的 agent。 |
| 意图层 | `rightofway/layers` | 意图记录、意图判断（防守）、提议者（进攻）。 |
| 代码适配 | `rightofway/code` | Claude Code 的 hooks、按行跟踪文件、监视进程。 |

**核心。** 账本记着每一行最后是谁改的。agent 的修改都经过 RightOfWay；磁盘上其余的变化都算你的。一张表决定 agent 能不能改某一行：你改过的行在交还之前不能动，别的 agent 改过的行要先读过才能改。见 [docs/core.md](docs/core.md)。

**意图记录。** 每个项目一份只追加的记录：你说过什么、亲手改过什么、推断出了什么、批准和拒绝过什么。防守和进攻都读它，你也可以打开它，看 RightOfWay 现在认为你想要什么。

## 功能

### 防守

agent 的修改会碰到你改过的行时：

- agent 还没读过你的这一版：直接拒绝。
- 读过了：由模型判断一个很窄的问题，这次修改有没有推翻或违背你定下的东西。没有就放行，先把你的版本另存一份，再通知你一声。有，或者拿不准，就拒绝，并把原因告诉 agent。

你的决定在那几行换了主人之后仍然受保护：判断时会给它挂上可以机械检查的锚点（一个值、一个名字），以后任何让锚点不成立的修改都要重新判断。

### 进攻

`python -m rightofway.code watch` 一直运行。你做了修改并停手几秒之后，一个只读的模型会看你改了什么，也看项目的其余部分，然后决定要不要提出一个任务：把改名做完、更新调用方、修掉你的修改带来的报错。方向不明确时它会给出几个选项。你可以批准，也可以不理；批准的任务由一个普通的 agent 会话执行，同样受防守约束。

两者的细节见 [docs/intent.md](docs/intent.md)。

### 在应用里

通过 MCP，agent 是靠发脚本来改应用的，这条路上没有任何一环检查"场景还是不是它上次看到的样子"。在 [`3d-pending`](https://github.com/IndexCH/RightOfWay/tree/3d-pending) 分支上，RightOfWay 站在应用的 MCP 服务器前面（目前是 Blender），用一条规则处理冲突：**以最近的人的指令为先**。指令可以是一条提示，也可以是你亲手做的一次修改。agent 的写入按它正在执行的那条提示的时间算。所以你在 agent 干活时改的东西，这次任务里它改不动，哪怕它的脚本早就写好了；你在提示之前改的东西，提示要求时可以改，改了会告诉你。

细节见该分支上的 [docs/latest_instruction.md](https://github.com/IndexCH/RightOfWay/blob/3d-pending/docs/latest_instruction.md)（英文）。

## 证据

用真模型（Claude Sonnet）做的对照实验，人由脚本扮演；同一个任务，加和不加 RightOfWay 各跑一遍。每格是"你的修改保住的次数 / 运行次数"。

| 情况 | 不加 | 加 |
|---|---|---|
| 代码（Flask）：任务让 agent 有理由把你的修改改回去 | 5/36 | 36/36 |
| Blender：你在 agent 不在场时改的 | 0/12 | 12/12 |
| Blender：你在 agent 的写入执行前一刻改的 | 0/12 | 12/12 |
| Blender：该做的任务照常做成 | 12/12 | 12/12 |

规模很小：场景不多，只有一个模型，人是脚本扮的。其中一部分提示词也能做到（一条静态规则能追平第一行；让 agent 写入前自己核对的提示词在第三行是 10/12）。完整的表、没做成的地方和局限见 [docs/experiments.md](docs/experiments.md)（英文）。

## 快速开始

需要 Python 3.10 以上，以及已登录的 Claude Code。

```bash
git clone https://github.com/IndexCH/RightOfWay && cd RightOfWay
pip install -e .

cd /path/to/your/project
python -m rightofway.code install     # 防守：给这个项目加上 hooks
python -m rightofway.code watch       # 进攻：在另一个终端里运行
```

请打开编辑器的自动保存，因为只有存了盘的修改才看得见。命令、配置和边界见 [docs/code.md](docs/code.md)。

## 文档

- [docs/core.md](docs/core.md)：规则、账本、不变量
- [docs/code.md](docs/code.md)：Claude Code 的接入和命令
- [docs/intent.md](docs/intent.md)：防守和进攻的细节、验证到哪、已知的边界
- [docs/experiments.md](docs/experiments.md)：用真模型做的实验，代码和 Blender（英文）
- [docs/research](docs/research)：相关工作

## 状态

单人作者的研究预览。规则和流程有自动测试覆盖（`python -m pytest`）。由模型驱动的部分已经用小规模的对照实验测过（[docs/experiments.md](docs/experiments.md)）。

对应用的支持在 [`3d-pending`](https://github.com/IndexCH/RightOfWay/tree/3d-pending) 分支上。那里的 Blender 这条路已经用 Blender 5.3 和官方的 Blender MCP 插件验证过，但还没有搬到 `main` 的核心上；Unity 那条路没有重新测过。

## 许可

Apache-2.0
