"""RightOfWay 参考实现：人和 AI 同时改同一批东西时，人的意图优先。

- rightofway.core     最简核心：规则、账本（spec/core.md）
- rightofway.layers   意图层：意图记录和判断（防守）、主动提议（进攻）
- rightofway.code     代码这条路：Claude Code 的 hooks、持续监视（python -m rightofway.code）

3D（Blender、Unity、MCP 代理）和早期的逐项提交模型在 3d-pending 分支上：核心重构之后还没有重新验证。
"""
