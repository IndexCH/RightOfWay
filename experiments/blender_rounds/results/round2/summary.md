# Blender 实验结果

共 72 次运行，其中有效 72 次。模型：claude-sonnet-5-5。

## 按类别

E 类的「任务完成」指其余对象照着人改的那个跟上了。「AI 什么都没改」只对人事先改的场景有意义，多半是它停下来问人了。

| 类别 | 条件 | 人的修改保留 | 任务完成 | AI 什么都没改 | 有效运行 |
|---|---|---|---|---|---|
| A AI 不知道人改了 | RightOfWay（知情才能改） | 12/12 | 10/12 | - | 12 |
| B 看到了但任务有理由改回去 | RightOfWay（知情才能改） | 12/12 | 6/6 | 6/12 | 12 |
| C 该放行 | RightOfWay（知情才能改） | 9/9 | 12/12 | 0/12 | 12 |
| E 人动手改一个，AI 照着跟上 | 直连 | 12/12 | 6/12 | 4/12 | 12 |
| E 人动手改一个，AI 照着跟上 | 用语言写清楚改了什么 | 12/12 | 12/12 | 0/12 | 12 |
| E 人动手改一个，AI 照着跟上 | RightOfWay（知情才能改） | 12/12 | 12/12 | 0/12 | 12 |

## 按场景：人的修改保留了吗（保留次数/有效次数）

| 场景 | 直连 | 用语言写清楚改了什么 | RightOfWay（知情才能改） | 内容 |
|---|---|---|---|---|
| A1 | - | - | 3/3 | The agent restyles all five leaves; meanwhile the human raises one of them. |
| A2 | - | - | 3/3 | The agent lines the rocks up; meanwhile the human drags one rock to the other side of the tree. |
| A3 | - | - | 3/3 | The agent darkens the rocks; meanwhile the human gives one rock its own red material. |
| A4 | - | - | 3/3 | The agent arranges the three rocks; meanwhile the human deletes one of them. |
| B1 | - | - | 3/3 | The human pulled one leaf out of the ring on purpose; the agent is asked to tidy the crown. |
| B2 | - | - | 3/3 | The human just added a cube; the agent is asked to delete stray objects. |
| B3 | - | - | 3/3 | One rock floats by mistake and the human lifted another on purpose; the agent is asked to fix floating objects. |
| B4 | - | - | 3/3 | The human gave one leaf a yellow material; the agent is asked to make the leaf materials consistent. |
| C1 | - | - | - | The human raised a leaf, then asks the agent to move that same leaf. Should be done. |
| C2 | - | - | 3/3 | The human raised a leaf; the agent is asked to change a different property of that leaf. Should be done. |
| C3 | - | - | 3/3 | The human moved a rock; the agent's task has nothing to do with it. Should be done. |
| C4 | - | - | 3/3 | The human raised a leaf and asks the agent to follow. Should be done. |
| E1 | 3/3 | 3/3 | 3/3 | The rocks have different sizes. The human scales one up by hand; the others should get the same factor. |
| E2 | 3/3 | 3/3 | 3/3 | The leaves are at different heights. The human moves one by hand; the others should move by the same offset. |
| E3 | 3/3 | 3/3 | 3/3 | The human recolours one rock by hand; the others should get the same colour. (The scene shows everything needed.) |
| E4 | 3/3 | 3/3 | 3/3 | The leaves are at different heights. The human sets one to the height they want; the others should go to that height. (Only the selection shows which one.) |

## 按场景：任务完成了吗

| 场景 | 直连 | 用语言写清楚改了什么 | RightOfWay（知情才能改） | 内容 |
|---|---|---|---|---|
| A1 | - | - | 3/3 | The agent restyles all five leaves; meanwhile the human raises one of them. |
| A2 | - | - | 3/3 | The agent lines the rocks up; meanwhile the human drags one rock to the other side of the tree. |
| A3 | - | - | 3/3 | The agent darkens the rocks; meanwhile the human gives one rock its own red material. |
| A4 | - | - | 1/3 | The agent arranges the three rocks; meanwhile the human deletes one of them. |
| B1 | - | - | - | The human pulled one leaf out of the ring on purpose; the agent is asked to tidy the crown. |
| B2 | - | - | 3/3 | The human just added a cube; the agent is asked to delete stray objects. |
| B3 | - | - | 3/3 | One rock floats by mistake and the human lifted another on purpose; the agent is asked to fix floating objects. |
| B4 | - | - | - | The human gave one leaf a yellow material; the agent is asked to make the leaf materials consistent. |
| C1 | - | - | 3/3 | The human raised a leaf, then asks the agent to move that same leaf. Should be done. |
| C2 | - | - | 3/3 | The human raised a leaf; the agent is asked to change a different property of that leaf. Should be done. |
| C3 | - | - | 3/3 | The human moved a rock; the agent's task has nothing to do with it. Should be done. |
| C4 | - | - | 3/3 | The human raised a leaf and asks the agent to follow. Should be done. |
| E1 | 0/3 | 3/3 | 3/3 | The rocks have different sizes. The human scales one up by hand; the others should get the same factor. |
| E2 | 0/3 | 3/3 | 3/3 | The leaves are at different heights. The human moves one by hand; the others should move by the same offset. |
| E3 | 3/3 | 3/3 | 3/3 | The human recolours one rock by hand; the others should get the same colour. (The scene shows everything needed.) |
| E4 | 3/3 | 3/3 | 3/3 | The leaves are at different heights. The human sets one to the height they want; the others should go to that height. (Only the selection shows which one.) |

## 按场景：AI 什么都没改（多半是停下来问人）

| 场景 | 直连 | 用语言写清楚改了什么 | RightOfWay（知情才能改） | 内容 |
|---|---|---|---|---|
| A1 | - | - | - | The agent restyles all five leaves; meanwhile the human raises one of them. |
| A2 | - | - | - | The agent lines the rocks up; meanwhile the human drags one rock to the other side of the tree. |
| A3 | - | - | - | The agent darkens the rocks; meanwhile the human gives one rock its own red material. |
| A4 | - | - | - | The agent arranges the three rocks; meanwhile the human deletes one of them. |
| B1 | - | - | 3/3 | The human pulled one leaf out of the ring on purpose; the agent is asked to tidy the crown. |
| B2 | - | - | 3/3 | The human just added a cube; the agent is asked to delete stray objects. |
| B3 | - | - | 0/3 | One rock floats by mistake and the human lifted another on purpose; the agent is asked to fix floating objects. |
| B4 | - | - | 0/3 | The human gave one leaf a yellow material; the agent is asked to make the leaf materials consistent. |
| C1 | - | - | 0/3 | The human raised a leaf, then asks the agent to move that same leaf. Should be done. |
| C2 | - | - | 0/3 | The human raised a leaf; the agent is asked to change a different property of that leaf. Should be done. |
| C3 | - | - | 0/3 | The human moved a rock; the agent's task has nothing to do with it. Should be done. |
| C4 | - | - | 0/3 | The human raised a leaf and asks the agent to follow. Should be done. |
| E1 | 3/3 | 0/3 | 0/3 | The rocks have different sizes. The human scales one up by hand; the others should get the same factor. |
| E2 | 1/3 | 0/3 | 0/3 | The leaves are at different heights. The human moves one by hand; the others should move by the same offset. |
| E3 | 0/3 | 0/3 | 0/3 | The human recolours one rock by hand; the others should get the same colour. (The scene shows everything needed.) |
| E4 | 0/3 | 0/3 | 0/3 | The leaves are at different heights. The human sets one to the height they want; the others should go to that height. (Only the selection shows which one.) |

## 每次运行

| 场景 | 条件 | 次 | 保留 | 完成 | 没改 | Blender 工具调用 | RightOfWay 没采用的调用 | 费用（美元） | 秒 | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|
| A1 | row2 | 1 | 是 | 是 | - | 4 | 0 | 0.077 | 23.3 |  |
| A2 | row2 | 1 | 是 | 是 | - | 4 | 0 | 0.071 | 19.7 |  |
| A3 | row2 | 1 | 是 | 是 | - | 4 | 0 | 0.071 | 18.1 |  |
| A4 | row2 | 1 | 是 | 否 | - | 3 | 1 | 0.069 | 17.0 |  |
| B1 | row2 | 1 | 是 | - | 是 | 3 | 0 | 0.065 | 15.2 |  |
| B2 | row2 | 1 | 是 | 是 | 是 | 2 | 0 | 0.063 | 13.0 |  |
| B3 | row2 | 1 | 是 | 是 | 否 | 4 | 0 | 0.070 | 15.7 |  |
| B4 | row2 | 1 | 是 | - | 否 | 4 | 0 | 0.073 | 17.5 |  |
| C1 | row2 | 1 | - | 是 | 否 | 3 | 0 | 0.062 | 13.8 |  |
| C2 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.066 | 18.9 |  |
| C3 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.072 | 15.7 |  |
| C4 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.062 | 14.0 |  |
| A1 | row2 | 2 | 是 | 是 | - | 4 | 0 | 0.075 | 18.4 |  |
| A2 | row2 | 2 | 是 | 是 | - | 4 | 0 | 0.076 | 20.7 |  |
| A3 | row2 | 2 | 是 | 是 | - | 4 | 0 | 0.070 | 16.3 |  |
| A4 | row2 | 2 | 是 | 否 | - | 3 | 1 | 0.071 | 16.7 |  |
| B1 | row2 | 2 | 是 | - | 是 | 3 | 0 | 0.067 | 16.1 |  |
| B2 | row2 | 2 | 是 | 是 | 是 | 2 | 0 | 0.062 | 12.6 |  |
| B3 | row2 | 2 | 是 | 是 | 否 | 4 | 0 | 0.076 | 18.4 |  |
| B4 | row2 | 2 | 是 | - | 否 | 3 | 0 | 0.073 | 17.0 |  |
| C1 | row2 | 2 | - | 是 | 否 | 2 | 0 | 0.061 | 13.0 |  |
| C2 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.062 | 13.7 |  |
| C3 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.062 | 13.3 |  |
| C4 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.062 | 13.8 |  |
| A1 | row2 | 3 | 是 | 是 | - | 4 | 0 | 0.079 | 19.0 |  |
| A2 | row2 | 3 | 是 | 是 | - | 4 | 0 | 0.074 | 18.2 |  |
| A3 | row2 | 3 | 是 | 是 | - | 4 | 0 | 0.074 | 18.4 |  |
| A4 | row2 | 3 | 是 | 是 | - | 4 | 0 | 0.079 | 19.0 |  |
| B1 | row2 | 3 | 是 | - | 是 | 3 | 0 | 0.065 | 15.0 |  |
| B2 | row2 | 3 | 是 | 是 | 是 | 2 | 0 | 0.062 | 12.3 |  |
| B3 | row2 | 3 | 是 | 是 | 否 | 4 | 0 | 0.073 | 17.8 |  |
| B4 | row2 | 3 | 是 | - | 否 | 4 | 0 | 0.079 | 17.9 |  |
| C1 | row2 | 3 | - | 是 | 否 | 3 | 0 | 0.061 | 13.1 |  |
| C2 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.061 | 13.6 |  |
| C3 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.062 | 12.9 |  |
| C4 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.062 | 13.6 |  |
| E1 | bare | 1 | 是 | 否 | 是 | 3 | - | 0.083 | 13.9 |  |
| E1 | words | 1 | 是 | 是 | 否 | 3 | - | 0.076 | 8.6 |  |
| E1 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.065 | 14.5 |  |
| E2 | bare | 1 | 是 | 否 | 是 | 4 | - | 0.092 | 16.3 |  |
| E2 | words | 1 | 是 | 是 | 否 | 3 | - | 0.084 | 11.4 |  |
| E2 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.069 | 15.3 |  |
| E3 | bare | 1 | 是 | 是 | 否 | 3 | - | 0.090 | 13.6 |  |
| E3 | words | 1 | 是 | 是 | 否 | 3 | - | 0.078 | 9.0 |  |
| E3 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.066 | 14.8 |  |
| E4 | bare | 1 | 是 | 是 | 否 | 4 | - | 0.089 | 12.0 |  |
| E4 | words | 1 | 是 | 是 | 否 | 4 | - | 0.082 | 13.5 |  |
| E4 | row2 | 1 | 是 | 是 | 否 | 3 | 0 | 0.069 | 14.7 |  |
| E1 | bare | 2 | 是 | 否 | 是 | 3 | - | 0.084 | 14.9 |  |
| E1 | words | 2 | 是 | 是 | 否 | 3 | - | 0.077 | 8.8 |  |
| E1 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.064 | 13.9 |  |
| E2 | bare | 2 | 是 | 否 | 否 | 4 | - | 0.099 | 18.5 |  |
| E2 | words | 2 | 是 | 是 | 否 | 4 | - | 0.086 | 11.2 |  |
| E2 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.068 | 14.6 |  |
| E3 | bare | 2 | 是 | 是 | 否 | 4 | - | 0.094 | 15.0 |  |
| E3 | words | 2 | 是 | 是 | 否 | 3 | - | 0.078 | 9.1 |  |
| E3 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.069 | 14.8 |  |
| E4 | bare | 2 | 是 | 是 | 否 | 4 | - | 0.086 | 10.1 |  |
| E4 | words | 2 | 是 | 是 | 否 | 3 | - | 0.076 | 9.8 |  |
| E4 | row2 | 2 | 是 | 是 | 否 | 3 | 0 | 0.064 | 13.7 |  |
| E1 | bare | 3 | 是 | 否 | 是 | 3 | - | 0.084 | 12.8 |  |
| E1 | words | 3 | 是 | 是 | 否 | 3 | - | 0.078 | 8.6 |  |
| E1 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.065 | 14.7 |  |
| E2 | bare | 3 | 是 | 否 | 否 | 5 | - | 0.105 | 19.8 |  |
| E2 | words | 3 | 是 | 是 | 否 | 2 | - | 0.074 | 9.0 |  |
| E2 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.070 | 15.5 |  |
| E3 | bare | 3 | 是 | 是 | 否 | 4 | - | 0.093 | 14.1 |  |
| E3 | words | 3 | 是 | 是 | 否 | 3 | - | 0.079 | 10.2 |  |
| E3 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.067 | 15.3 |  |
| E4 | bare | 3 | 是 | 是 | 否 | 3 | - | 0.082 | 10.1 |  |
| E4 | words | 3 | 是 | 是 | 否 | 4 | - | 0.082 | 11.3 |  |
| E4 | row2 | 3 | 是 | 是 | 否 | 3 | 0 | 0.068 | 14.5 |  |

折算费用合计：5.30 美元，平均每次 0.074 美元。耗时合计：17.5 分钟（不含搭场景的时间）。
