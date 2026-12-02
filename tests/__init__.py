"""测试包的入口。

这里做一件很小但必要的事：把 `src/` 加进 sys.path。

原因：`src/v5_planner.py` 里写的是 `from agent.budget import Budget`，
它默认自己是「在 src 目录里直接运行的脚本」。测试从仓库根跑，
就得替它把 src 放进搜索路径。
"""

import sys
import uuid
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# 测试要写文件，而沙箱只允许 D:/E:（系统的 %TEMP% 在 C:，用不了）。
# 所有测试目录集中放在这一个根下，避免每跑一次就在 D:\ 根目录撒十几个 mkdtemp。
# 不自动删除：想清理时手动删 D:\_agent_test_tmp 即可。
TEST_TMP_ROOT = Path("D:/_agent_test_tmp")


def temp_dir(name: str) -> Path:
    path = TEST_TMP_ROOT / f"{name}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=True)
    return path
