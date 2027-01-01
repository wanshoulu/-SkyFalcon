"""pytest 全局环境。

路径钩子：仓库根加入 sys.path（tools/edge/cloud/sim 顶层可导入）。
e2e 审计隔离（M5 全链路审计）：SF_ALERT_LOG / SF_HITL_LOG 默认指向
data/tmp/e2e-*.jsonl——e2e 子进程（test_e2e_*.py 的 env 继承
os.environ）产生的测试告警不再污染演示数据 data/*.jsonl。
显式 monkeypatch.setenv 优先（setdefault 不覆盖）。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "SF_ALERT_LOG", str(ROOT / "data" / "tmp" / "e2e-alert-audit.jsonl"))
os.environ.setdefault(
    "SF_HITL_LOG", str(ROOT / "data" / "tmp" / "e2e-hitl-audit.jsonl"))
