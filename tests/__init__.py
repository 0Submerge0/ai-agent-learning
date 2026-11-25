"""测试包的入口。

这里做一件很小但必要的事：把 `src/` 加进 sys.path。

原因：`src/v5_planner.py` 里写的是 `from agent.budget import Budget`，
它默认自己是「在 src 目录里直接运行的脚本」。测试从仓库根跑，
就得替它把 src 放进搜索路径。
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
