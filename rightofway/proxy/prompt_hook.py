"""人发了一条新提示：往标记文件里加一行。给 AI 客户端的"用户提交提示"钩子用（Claude Code 的 UserPromptSubmit）：

    python -m rightofway.proxy.prompt_hook <标记文件>

代理启动时带上 --prompt-marker <同一个文件>，下一次工具调用时就知道这是一条新提示（--policy latest 用它判断
人的修改和提示谁更新）。只记时间，不记提示的内容。钩子从标准输入收到的东西读完就丢掉，不输出任何东西。
"""
import json
import sys
import time


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        return 2
    try:
        sys.stdin.buffer.read()
    except Exception:                                # noqa: BLE001
        pass
    with open(argv[0], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": time.time()}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
