"""pytest 路径钩子：把 skyfalcon 仓库根加入 sys.path（tools/edge/cloud/sim 顶层可导入）。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
