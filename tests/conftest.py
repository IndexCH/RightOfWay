"""测试里默认关掉意图判断的模型调用（它会去起 `claude -p`）；要测它的测试自己传一个假的判断函数。"""
import os

os.environ["RIGHTOFWAY_INTENT"] = "0"
