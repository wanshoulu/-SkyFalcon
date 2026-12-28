"""边缘期刊：断网缓冲 + 恢复冲刷（M3 增量学习闭环的传输层）。

设计：docs/02-tech-design/m3-edge-cloud-loop.md §3。
- detect（QoS1 帧流）在连接断开/发布失败时落盘 JSONL；
- 重连成功后按序冲刷（丢弃被环形上限挤掉的旧条目——
  断网窗口超过容量的极端场景，以保底可用性优先）；
- hard / ota_ack 是事件级小消息，best-effort：不入 journal。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 断网缓冲上限（条）。30s 场景 750 帧 @25fps、1x 速率下 60s 断网 ≈ 1500 条；
# 上限取 4000（覆盖 2 分钟全断 @25fps，超限丢最旧——POC 容量口径见 TDD §3）。
JOURNAL_MAX_ENTRIES = 4000


class EdgeJournal:
    """断网日志：append-only JSONL + 内存缓冲 + 恢复冲刷。"""

    def __init__(self, state_dir: str | Path) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._path = self.state_dir / "journal.jsonl"
        self._buf: list[dict[str, Any]] = []
        self._load()

    # ---- 落盘/加载 -------------------------------------------------------

    def _load(self) -> None:
        if not self._path.exists():
            return
        n = 0
        with open(self._path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    self._buf.append(json.loads(line))
                    n += 1
                except ValueError:
                    continue  # 损坏行丢弃（journal 是尽力而为语义）
        if n:
            log.info("journal 恢复 %d 条待冲刷", n)

    def _flush_disk(self) -> None:
        """整缓冲重写（容量裁剪后重排；POC 简化实现，非增量 append）。"""
        with open(self._path, "w", encoding="utf-8") as fh:
            for entry in self._buf:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # ---- 对外 -------------------------------------------------------------

    def record(self, envelope: dict[str, Any], topic: str, qos: int) -> None:
        """记录一条未送达消息（envelope 已含 seq/ts；冲刷时原文重发）。"""
        self._buf.append({"topic": topic, "qos": qos, "env": envelope,
                          "recorded_wall": time.time()})
        if len(self._buf) > JOURNAL_MAX_ENTRIES:
            drop = len(self._buf) - JOURNAL_MAX_ENTRIES
            self._buf = self._buf[drop:]
            log.warning("journal 超限, 丢弃最旧 %d 条", drop)
        self._flush_disk()

    def pending(self) -> int:
        return len(self._buf)

    def drain(self, publish) -> int:
        """连接恢复后按序冲刷：publish(topic, payload_dict, qos) → bool（成功）。

        逐条发布；publish 返回 False 立即停止（再次断网），剩余条目留待下次。
        返回本次成功冲刷条数。
        """
        n = 0
        while self._buf:
            entry = self._buf[0]
            try:
                ok = publish(entry["topic"], entry["env"], entry["qos"])
            except Exception:  # noqa: BLE001  (paho 可能抛任意)
                break
            if not ok:
                break
            self._buf.pop(0)
            n += 1
        if n:
            self._flush_disk()
            log.info("journal 冲刷 %d 条, 剩余 %d", n, len(self._buf))
        return n
