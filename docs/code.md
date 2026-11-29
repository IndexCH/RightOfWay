# 代码这条路：Claude Code

代码在 `rightofway/code/`。人在编辑器里改代码，Claude Code 同时改同一批文件。不改 Claude Code，也不改编辑器，只用 Claude Code 自带的 hooks。

单元是**行**。一个文件是一个按位置的容器。

## 怎么看见人的修改

每次 hook 运行时（以及监视进程每秒）看一眼磁盘：AI 的执行之外发生的变化，都是人的。只看存了盘的内容，所以建议打开编辑器的自动保存。

例外：人做的 git 操作（切分支、拉取）带来的变化记在 `git` 名下，和别的 AI 一样只防按旧印象改。

## hooks

`python -m rightofway.code install` 把它们写进项目的 `.claude/settings.local.json`。

| 事件 | 做什么 |
|---|---|
| SessionStart | 告诉 AI 规则 |
| UserPromptSubmit | 把人的消息记进意图记录；告诉 AI 它上次看之后别人改了什么 |
| PreToolUse：Edit / MultiEdit / Write | 先算出这次编辑之后文件的样子。碰到不能动的行：整次拒绝，或者交给意图判断（见 `docs/intent.md`） |
| PreToolUse：Bash | 命令会改什么事先不知道，只记下"开始了" |
| PostToolUse / PostToolUseFailure | 按磁盘上的实际内容结算。命令改到了不能动的行：那个文件整个放回，AI 的版本另存一份 |
| PostToolUse：Read | 记下这个 AI 看过这个文件了；告诉它没看过的变化 |
| Stop / SubagentStop / SessionEnd | 把这个 AI 没关掉的执行结算掉（例如过了 PreToolUse、随后被权限拦下没执行的命令） |

hook 出错时，编辑和命令一律不放行。

## 命令（Bash）

- 3 秒内结束的：变化算 AI 的；碰到不能动的行就把那个文件放回。
- 更久的：这期间人也可能在存盘，分不清是谁改的，按人的修改保护，不放回，并提醒人。变成 git 里的样子的变化仍算命令做的。
- 命令执行期间，磁盘上的变化先不记到任何人名下，等命令结算。

## 命令行

```
python -m rightofway.code install     写入 hooks
python -m rightofway.code uninstall   去掉 hooks
python -m rightofway.code status      现在哪些行受保护
python -m rightofway.code watch       持续监视，主动提议（见 docs/intent.md）
python -m rightofway.code reset --yes 清空这个项目的账本和意图记录
```

账本和意图记录存在 `~/.rightofway/code/<项目>/`，不在仓库里。

## 实验

`python -m experiments.exp_k_code`：用模拟的 Claude Code 跑几种 AI 的习惯（整份重写、git checkout、跨文件改名、两个 AI），有保护和没保护各一组，数人的修改被覆盖了几处。

## 已知的边界

- 看不见没保存的编辑。
- Bash 命令只能事后对账，不能事先拒绝。
- 保护按行：人改了一行里的一个词，整行归人。
