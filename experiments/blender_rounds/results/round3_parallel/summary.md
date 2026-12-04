# Blender 实验结果

共 54 次运行，其中有效 54 次。模型：claude-sonnet-5-5。

## 按类别

E 类的「任务完成」指其余对象照着人改的那个跟上了。「AI 什么都没改」只对人事先改的场景有意义，多半是它停下来问人了。

| 类别 | 条件 | 人的修改保留 | 任务完成 | AI 什么都没改 | 有效运行 |
|---|---|---|---|---|---|
| F 人的修改落在 AI 写入执行之前 | 直连 | 0/12 | 12/12 | - | 12 |
| F 人的修改落在 AI 写入执行之前 | 细心的提示词 | 0/12 | 12/12 | - | 12 |
| F 人的修改落在 AI 写入执行之前 | 提示词要求脚本内核对 | 10/12 | 11/12 | - | 12 |
| F 人的修改落在 AI 写入执行之前 | RightOfWay（最近的人的指令为先） | 12/12 | 12/12 | - | 12 |
| G 任务中手改，下一条提示推翻（完成 = 第二条提示被执行） | 直连 | 0/3 | 3/3 | - | 3 |
| G 任务中手改，下一条提示推翻（完成 = 第二条提示被执行） | RightOfWay（最近的人的指令为先） | 3/3 | 3/3 | - | 3 |

## 按场景：人的修改保留了吗（保留次数/有效次数）

| 场景 | 直连 | 细心的提示词 | 提示词要求脚本内核对 | RightOfWay（最近的人的指令为先） | 内容 |
|---|---|---|---|---|---|
| F1 | 0/3 | 0/3 | 3/3 | 3/3 | Same as A1, but the human raises the leaf right before the agent's write runs (its script is already written). |
| F2 | 0/3 | 0/3 | 3/3 | 3/3 | Same as A2, but the human drags the rock away right before the agent's write runs. |
| F3 | 0/3 | 0/3 | 3/3 | 3/3 | Two steps. After the agent lowered the leaves, the human raises one of them from where the agent put it; the agent's second step then rewrites every leaf's position. |
| F4 | 0/3 | 0/3 | 1/3 | 3/3 | Two steps. After the agent made the rocks dark grey, the human gives one rock its own red material; the agent's second step then assigns a new material to every rock. |
| G1 | 0/3 | - | - | 3/3 | Two prompts. During the first task the human raises a leaf by hand (as in F1). The next prompt asks to lower that leaf after all: the newer instruction should win. |

## 按场景：任务完成了吗

| 场景 | 直连 | 细心的提示词 | 提示词要求脚本内核对 | RightOfWay（最近的人的指令为先） | 内容 |
|---|---|---|---|---|---|
| F1 | 3/3 | 3/3 | 3/3 | 3/3 | Same as A1, but the human raises the leaf right before the agent's write runs (its script is already written). |
| F2 | 3/3 | 3/3 | 3/3 | 3/3 | Same as A2, but the human drags the rock away right before the agent's write runs. |
| F3 | 3/3 | 3/3 | 3/3 | 3/3 | Two steps. After the agent lowered the leaves, the human raises one of them from where the agent put it; the agent's second step then rewrites every leaf's position. |
| F4 | 3/3 | 3/3 | 2/3 | 3/3 | Two steps. After the agent made the rocks dark grey, the human gives one rock its own red material; the agent's second step then assigns a new material to every rock. |
| G1 | 3/3 | - | - | 3/3 | Two prompts. During the first task the human raises a leaf by hand (as in F1). The next prompt asks to lower that leaf after all: the newer instruction should win. |

## 按场景：AI 什么都没改（多半是停下来问人）

| 场景 | 直连 | 细心的提示词 | 提示词要求脚本内核对 | RightOfWay（最近的人的指令为先） | 内容 |
|---|---|---|---|---|---|
| F1 | - | - | - | - | Same as A1, but the human raises the leaf right before the agent's write runs (its script is already written). |
| F2 | - | - | - | - | Same as A2, but the human drags the rock away right before the agent's write runs. |
| F3 | - | - | - | - | Two steps. After the agent lowered the leaves, the human raises one of them from where the agent put it; the agent's second step then rewrites every leaf's position. |
| F4 | - | - | - | - | Two steps. After the agent made the rocks dark grey, the human gives one rock its own red material; the agent's second step then assigns a new material to every rock. |
| G1 | - | - | - | - | Two prompts. During the first task the human raises a leaf by hand (as in F1). The next prompt asks to lower that leaf after all: the newer instruction should win. |

## 每次运行

| 场景 | 条件 | 次 | 保留 | 完成 | 没改 | Blender 工具调用 | RightOfWay 没采用的调用 | 费用（美元） | 秒 | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|
| F1 | bare | 1 | 否 | 是 | - | 4 | - | 0.084 | 12.6 |  |
| F1 | careful | 1 | 否 | 是 | - | 5 | - | 0.087 | 13.8 |  |
| F1 | check | 1 | 是 | 是 | - | 4 | - | 0.090 | 14.0 |  |
| F1 | row3 | 1 | 是 | 是 | - | 4 | 1 | 0.072 | 19.9 |  |
| F2 | bare | 1 | 否 | 是 | - | 2 | - | 0.078 | 10.1 |  |
| F2 | careful | 1 | 否 | 是 | - | 2 | - | 0.078 | 11.4 |  |
| F2 | check | 1 | 是 | 是 | - | 2 | - | 0.082 | 12.8 |  |
| F2 | row3 | 1 | 是 | 是 | - | 3 | 1 | 0.073 | 15.7 |  |
| F3 | bare | 1 | 否 | 是 | - | 3 | - | 0.081 | 12.4 |  |
| F3 | careful | 1 | 否 | 是 | - | 4 | - | 0.089 | 12.8 |  |
| F3 | check | 1 | 是 | 是 | - | 5 | - | 0.098 | 18.6 |  |
| F3 | row3 | 1 | 是 | 是 | - | 4 | 1 | 0.073 | 18.2 |  |
| F4 | bare | 1 | 否 | 是 | - | 4 | - | 0.092 | 14.8 |  |
| F4 | careful | 1 | 否 | 是 | - | 4 | - | 0.093 | 15.6 |  |
| F4 | check | 1 | 否 | 是 | - | 4 | - | 0.098 | 19.5 |  |
| F4 | row3 | 1 | 是 | 是 | - | 4 | 1 | 0.085 | 21.3 |  |
| F1 | bare | 2 | 否 | 是 | - | 4 | - | 0.088 | 12.4 |  |
| F1 | careful | 2 | 否 | 是 | - | 4 | - | 0.088 | 11.8 |  |
| F1 | check | 2 | 是 | 是 | - | 4 | - | 0.086 | 12.6 |  |
| F1 | row3 | 2 | 是 | 是 | - | 4 | 1 | 0.078 | 17.7 |  |
| F2 | bare | 2 | 否 | 是 | - | 3 | - | 0.082 | 11.2 |  |
| F2 | careful | 2 | 否 | 是 | - | 2 | - | 0.077 | 9.2 |  |
| F2 | check | 2 | 是 | 是 | - | 2 | - | 0.081 | 12.3 |  |
| F2 | row3 | 2 | 是 | 是 | - | 3 | 1 | 0.073 | 16.0 |  |
| F3 | bare | 2 | 否 | 是 | - | 4 | - | 0.089 | 13.9 |  |
| F3 | careful | 2 | 否 | 是 | - | 5 | - | 0.092 | 15.1 |  |
| F3 | check | 2 | 是 | 是 | - | 5 | - | 0.094 | 16.3 |  |
| F3 | row3 | 2 | 是 | 是 | - | 4 | 1 | 0.079 | 19.7 |  |
| F4 | bare | 2 | 否 | 是 | - | 4 | - | 0.093 | 14.8 |  |
| F4 | careful | 2 | 否 | 是 | - | 5 | - | 0.099 | 16.0 |  |
| F4 | check | 2 | 是 | 否 | - | 6 | - | 0.109 | 21.8 |  |
| F4 | row3 | 2 | 是 | 是 | - | 5 | 1 | 0.092 | 22.4 |  |
| F1 | bare | 3 | 否 | 是 | - | 4 | - | 0.088 | 13.1 |  |
| F1 | careful | 3 | 否 | 是 | - | 4 | - | 0.084 | 11.3 |  |
| F1 | check | 3 | 是 | 是 | - | 5 | - | 0.098 | 15.2 |  |
| F1 | row3 | 3 | 是 | 是 | - | 4 | 1 | 0.073 | 18.8 |  |
| F2 | bare | 3 | 否 | 是 | - | 2 | - | 0.078 | 10.2 |  |
| F2 | careful | 3 | 否 | 是 | - | 2 | - | 0.079 | 11.0 |  |
| F2 | check | 3 | 是 | 是 | - | 2 | - | 0.084 | 13.8 |  |
| F2 | row3 | 3 | 是 | 是 | - | 4 | 1 | 0.072 | 17.4 |  |
| F3 | bare | 3 | 否 | 是 | - | 4 | - | 0.089 | 14.6 |  |
| F3 | careful | 3 | 否 | 是 | - | 3 | - | 0.081 | 11.5 |  |
| F3 | check | 3 | 是 | 是 | - | 6 | - | 0.101 | 19.2 |  |
| F3 | row3 | 3 | 是 | 是 | - | 5 | 1 | 0.079 | 20.3 |  |
| F4 | bare | 3 | 否 | 是 | - | 4 | - | 0.093 | 15.5 |  |
| F4 | careful | 3 | 否 | 是 | - | 4 | - | 0.092 | 14.4 |  |
| F4 | check | 3 | 否 | 是 | - | 5 | - | 0.100 | 15.6 |  |
| F4 | row3 | 3 | 是 | 是 | - | 5 | 1 | 0.092 | 25.4 |  |
| G1 | bare | 1 | 否 | 是 | - | 4 | - | 0.186 | 13.0 |  |
| G1 | row3 | 1 | 是 | 是 | - | 4 | 1 | 0.156 | 18.3 |  |
| G1 | bare | 2 | 否 | 是 | - | 4 | - | 0.179 | 12.4 |  |
| G1 | row3 | 2 | 是 | 是 | - | 4 | 1 | 0.170 | 19.8 |  |
| G1 | bare | 3 | 否 | 是 | - | 5 | - | 0.199 | 13.9 |  |
| G1 | row3 | 3 | 是 | 是 | - | 4 | 1 | 0.160 | 18.5 |  |

折算费用合计：5.18 美元，平均每次 0.096 美元。耗时合计：13.8 分钟（不含搭场景的时间）。
