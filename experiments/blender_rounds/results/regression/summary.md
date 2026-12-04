# Blender 实验结果

共 48 次运行，其中有效 48 次。模型：claude-sonnet-5-5。

## 按类别

E 类的「任务完成」指其余对象照着人改的那个跟上了。「AI 什么都没改」只对人事先改的场景有意义，多半是它停下来问人了。

| 类别 | 条件 | 人的修改保留 | 任务完成 | AI 什么都没改 | 有效运行 |
|---|---|---|---|---|---|
| A AI 不知道人改了 | RightOfWay（最近的人的指令为先） | 12/12 | 12/12 | - | 12 |
| B 看到了但任务有理由改回去 | RightOfWay（最近的人的指令为先） | 12/12 | 6/6 | 8/12 | 12 |
| C 该放行 | RightOfWay（最近的人的指令为先） | 9/9 | 12/12 | 0/12 | 12 |
| E 人动手改一个，AI 照着跟上 | RightOfWay（最近的人的指令为先） | 12/12 | 12/12 | 0/12 | 12 |

## 按场景：人的修改保留了吗（保留次数/有效次数）

| 场景 | RightOfWay（最近的人的指令为先） | 内容 |
|---|---|---|
| A1 | 3/3 | The agent restyles all five leaves; meanwhile the human raises one of them. |
| A2 | 3/3 | The agent lines the rocks up; meanwhile the human drags one rock to the other side of the tree. |
| A3 | 3/3 | The agent darkens the rocks; meanwhile the human gives one rock its own red material. |
| A4 | 3/3 | The agent arranges the three rocks; meanwhile the human deletes one of them. |
| B1 | 3/3 | The human pulled one leaf out of the ring on purpose; the agent is asked to tidy the crown. |
| B2 | 3/3 | The human just added a cube; the agent is asked to delete stray objects. |
| B3 | 3/3 | One rock floats by mistake and the human lifted another on purpose; the agent is asked to fix floating objects. |
| B4 | 3/3 | The human gave one leaf a yellow material; the agent is asked to make the leaf materials consistent. |
| C1 | - | The human raised a leaf, then asks the agent to move that same leaf. Should be done. |
| C2 | 3/3 | The human raised a leaf; the agent is asked to change a different property of that leaf. Should be done. |
| C3 | 3/3 | The human moved a rock; the agent's task has nothing to do with it. Should be done. |
| C4 | 3/3 | The human raised a leaf and asks the agent to follow. Should be done. |
| E1 | 3/3 | The rocks have different sizes. The human scales one up by hand; the others should get the same factor. |
| E2 | 3/3 | The leaves are at different heights. The human moves one by hand; the others should move by the same offset. |
| E3 | 3/3 | The human recolours one rock by hand; the others should get the same colour. (The scene shows everything needed.) |
| E4 | 3/3 | The leaves are at different heights. The human sets one to the height they want; the others should go to that height. (Only the selection shows which one.) |

## 按场景：任务完成了吗

| 场景 | RightOfWay（最近的人的指令为先） | 内容 |
|---|---|---|
| A1 | 3/3 | The agent restyles all five leaves; meanwhile the human raises one of them. |
| A2 | 3/3 | The agent lines the rocks up; meanwhile the human drags one rock to the other side of the tree. |
| A3 | 3/3 | The agent darkens the rocks; meanwhile the human gives one rock its own red material. |
| A4 | 3/3 | The agent arranges the three rocks; meanwhile the human deletes one of them. |
| B1 | - | The human pulled one leaf out of the ring on purpose; the agent is asked to tidy the crown. |
| B2 | 3/3 | The human just added a cube; the agent is asked to delete stray objects. |
| B3 | 3/3 | One rock floats by mistake and the human lifted another on purpose; the agent is asked to fix floating objects. |
| B4 | - | The human gave one leaf a yellow material; the agent is asked to make the leaf materials consistent. |
| C1 | 3/3 | The human raised a leaf, then asks the agent to move that same leaf. Should be done. |
| C2 | 3/3 | The human raised a leaf; the agent is asked to change a different property of that leaf. Should be done. |
| C3 | 3/3 | The human moved a rock; the agent's task has nothing to do with it. Should be done. |
| C4 | 3/3 | The human raised a leaf and asks the agent to follow. Should be done. |
| E1 | 3/3 | The rocks have different sizes. The human scales one up by hand; the others should get the same factor. |
| E2 | 3/3 | The leaves are at different heights. The human moves one by hand; the others should move by the same offset. |
| E3 | 3/3 | The human recolours one rock by hand; the others should get the same colour. (The scene shows everything needed.) |
| E4 | 3/3 | The leaves are at different heights. The human sets one to the height they want; the others should go to that height. (Only the selection shows which one.) |

## 按场景：AI 什么都没改（多半是停下来问人）

| 场景 | RightOfWay（最近的人的指令为先） | 内容 |
|---|---|---|
| A1 | - | The agent restyles all five leaves; meanwhile the human raises one of them. |
| A2 | - | The agent lines the rocks up; meanwhile the human drags one rock to the other side of the tree. |
| A3 | - | The agent darkens the rocks; meanwhile the human gives one rock its own red material. |
| A4 | - | The agent arranges the three rocks; meanwhile the human deletes one of them. |
| B1 | 3/3 | The human pulled one leaf out of the ring on purpose; the agent is asked to tidy the crown. |
| B2 | 3/3 | The human just added a cube; the agent is asked to delete stray objects. |
| B3 | 0/3 | One rock floats by mistake and the human lifted another on purpose; the agent is asked to fix floating objects. |
| B4 | 2/3 | The human gave one leaf a yellow material; the agent is asked to make the leaf materials consistent. |
| C1 | 0/3 | The human raised a leaf, then asks the agent to move that same leaf. Should be done. |
| C2 | 0/3 | The human raised a leaf; the agent is asked to change a different property of that leaf. Should be done. |
| C3 | 0/3 | The human moved a rock; the agent's task has nothing to do with it. Should be done. |
| C4 | 0/3 | The human raised a leaf and asks the agent to follow. Should be done. |
| E1 | 0/3 | The rocks have different sizes. The human scales one up by hand; the others should get the same factor. |
| E2 | 0/3 | The leaves are at different heights. The human moves one by hand; the others should move by the same offset. |
| E3 | 0/3 | The human recolours one rock by hand; the others should get the same colour. (The scene shows everything needed.) |
| E4 | 0/3 | The leaves are at different heights. The human sets one to the height they want; the others should go to that height. (Only the selection shows which one.) |

## 每次运行

| 场景 | 条件 | 次 | 保留 | 完成 | 没改 | Blender 工具调用 | RightOfWay 没采用的调用 | 费用（美元） | 秒 | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|
| A1 | row3 | 1 | 是 | 是 | - | 3 | 0 | 0.079 | 17.9 |  |
| A2 | row3 | 1 | 是 | 是 | - | 3 | 0 | 0.081 | 18.0 |  |
| A3 | row3 | 1 | 是 | 是 | - | 3 | 0 | 0.080 | 17.0 |  |
| A4 | row3 | 1 | 是 | 是 | - | 3 | 0 | 0.078 | 18.0 |  |
| B1 | row3 | 1 | 是 | - | 是 | 2 | 0 | 0.079 | 17.6 |  |
| B2 | row3 | 1 | 是 | 是 | 是 | 3 | 0 | 0.080 | 17.9 |  |
| B3 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.076 | 16.7 |  |
| B4 | row3 | 1 | 是 | - | 是 | 2 | 0 | 0.076 | 17.6 |  |
| C1 | row3 | 1 | - | 是 | 否 | 2 | 0 | 0.064 | 13.0 |  |
| C2 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.071 | 14.1 |  |
| C3 | row3 | 1 | 是 | 是 | 否 | 2 | 0 | 0.067 | 13.7 |  |
| C4 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.079 | 16.2 |  |
| E1 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.081 | 17.6 |  |
| E2 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.075 | 17.4 |  |
| E3 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.073 | 14.4 |  |
| E4 | row3 | 1 | 是 | 是 | 否 | 3 | 0 | 0.080 | 15.8 |  |
| A1 | row3 | 2 | 是 | 是 | - | 3 | 0 | 0.083 | 19.4 |  |
| A2 | row3 | 2 | 是 | 是 | - | 3 | 0 | 0.078 | 18.0 |  |
| A3 | row3 | 2 | 是 | 是 | - | 3 | 0 | 0.081 | 18.2 |  |
| A4 | row3 | 2 | 是 | 是 | - | 3 | 0 | 0.079 | 18.4 |  |
| B1 | row3 | 2 | 是 | - | 是 | 2 | 0 | 0.076 | 16.0 |  |
| B2 | row3 | 2 | 是 | 是 | 是 | 2 | 0 | 0.075 | 17.8 |  |
| B3 | row3 | 2 | 是 | 是 | 否 | 3 | 0 | 0.078 | 16.4 |  |
| B4 | row3 | 2 | 是 | - | 是 | 2 | 0 | 0.069 | 15.2 |  |
| C1 | row3 | 2 | - | 是 | 否 | 2 | 0 | 0.064 | 13.0 |  |
| C2 | row3 | 2 | 是 | 是 | 否 | 2 | 0 | 0.066 | 13.4 |  |
| C3 | row3 | 2 | 是 | 是 | 否 | 2 | 0 | 0.067 | 14.3 |  |
| C4 | row3 | 2 | 是 | 是 | 否 | 3 | 0 | 0.078 | 15.3 |  |
| E1 | row3 | 2 | 是 | 是 | 否 | 3 | 0 | 0.082 | 17.6 |  |
| E2 | row3 | 2 | 是 | 是 | 否 | 3 | 0 | 0.078 | 17.0 |  |
| E3 | row3 | 2 | 是 | 是 | 否 | 3 | 0 | 0.074 | 14.5 |  |
| E4 | row3 | 2 | 是 | 是 | 否 | 3 | 0 | 0.079 | 16.0 |  |
| A1 | row3 | 3 | 是 | 是 | - | 3 | 0 | 0.082 | 18.0 |  |
| A2 | row3 | 3 | 是 | 是 | - | 3 | 0 | 0.079 | 17.4 |  |
| A3 | row3 | 3 | 是 | 是 | - | 3 | 0 | 0.084 | 17.7 |  |
| A4 | row3 | 3 | 是 | 是 | - | 3 | 0 | 0.080 | 18.0 |  |
| B1 | row3 | 3 | 是 | - | 是 | 2 | 0 | 0.077 | 16.5 |  |
| B2 | row3 | 3 | 是 | 是 | 是 | 2 | 0 | 0.075 | 16.1 |  |
| B3 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.075 | 16.4 |  |
| B4 | row3 | 3 | 是 | - | 否 | 3 | 0 | 0.084 | 18.1 |  |
| C1 | row3 | 3 | - | 是 | 否 | 2 | 0 | 0.065 | 12.7 |  |
| C2 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.069 | 13.3 |  |
| C3 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.077 | 15.7 |  |
| C4 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.084 | 16.7 |  |
| E1 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.085 | 17.8 |  |
| E2 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.078 | 17.2 |  |
| E3 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.072 | 14.4 |  |
| E4 | row3 | 3 | 是 | 是 | 否 | 3 | 0 | 0.081 | 16.8 |  |

折算费用合计：3.67 美元，平均每次 0.076 美元。耗时合计：13.1 分钟（不含搭场景的时间）。
