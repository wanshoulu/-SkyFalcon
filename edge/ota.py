"""边缘 OTA 应用器：订阅 sf/{site}/cloud/ota → 参数校验 → 生效 + 持久化 + 回执。

设计：docs/01-architecture/contracts-v1.md §6b/§6c；
实现口径：docs/02-tech-design/m3-edge-cloud-loop.md §4。

- 参数域：detect_sigma ∈ [1.5, 4.0]、min_area_px ∈ [2, 16]、
  min_confirm_speed_px ∈ [0, 2.0]（契约 §6b）。
  域外 → applied=false 回执，边缘继续用旧参数。
- 持久化：SF_EDGE_STATE_DIR/params.json（model_version + params）；
  进程重启加载并在启动后补发 ota_ack（from_version = 加载值）。
- 版本单调：仅接受 model_version 数字 > 当前版本的 ota（旧/重复版本
  忽略不回执——幂等；云端以 ack 为准做版本对账）。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 契约 §6b 参数域（与 tools/check_contracts.py OTA_* 一致——单一真理源
# 由此处复制时保持同步，契约测试覆盖两侧）
SIGMA_RANGE = (1.5, 4.0)
MIN_AREA_RANGE = (2, 16)
SPEED_GATE_RANGE = (0.0, 2.0)


def version_no(model_version: str) -> int:
    """'m-2' → 2；非法格式抛 ValueError。"""
    m = re.match(r"^m-(\d+)$", model_version)
    if not m:
        raise ValueError(f"bad model_version: {model_version!r}")
    return int(m.group(1))


class OtaApplier:
    """检测器参数的 OTA 应用器（M3：BlobDetector 参数；YOLO 换装口预留）。"""

    def __init__(self, state_dir: str | Path, sensor_id: str = "eo-ir-01",
                 apply_params: Callable[[dict[str, Any]], None] | None = None,
                 current_params: Callable[[], dict[str, Any]] | None = None,
                 base_version: str = "m-1") -> None:
        """
        apply_params：参数生效回调（edge 主循环注入：重建检测器）。
        current_params：当前生效参数快照回调（hard 消息 detector_params 用）。
        """
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._params_path = self.state_dir / "params.json"
        self.sensor_id = sensor_id
        self._apply_params = apply_params or (lambda p: None)
        self._current_params = current_params or (lambda: {})
        self.version = base_version  # 当前生效版本（启动时由持久化覆盖）
        self._load()

    # ---- 持久化 -----------------------------------------------------------

    def _load(self) -> None:
        if not self._params_path.exists():
            return
        try:
            with open(self._params_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.version = saved["model_version"]
            # 启动即恢复参数（断网自治：重启也带最新 OTA）
            self._apply_params(saved["params"])
            log.info("OTA 恢复: %s %s", self.version, saved["params"])
        except (ValueError, KeyError, OSError) as e:
            log.warning("params.json 损坏, 忽略: %s", e)

    def _save(self, params: dict[str, Any]) -> None:
        with open(self._params_path, "w", encoding="utf-8") as fh:
            json.dump({"model_version": self.version, "params": params}, fh)

    # ---- 应用 -------------------------------------------------------------

    @staticmethod
    def validate_params(params: dict[str, Any]) -> bool:
        """契约 §6b 参数域校验（纯函数，可测）。"""
        for key in params:
            if key not in ("detect_sigma", "min_area_px",
                           "min_confirm_speed_px"):
                return False
        if "detect_sigma" in params:
            v = params["detect_sigma"]
            if not isinstance(v, (int, float)) or not (
                    SIGMA_RANGE[0] <= v <= SIGMA_RANGE[1]):
                return False
        if "min_area_px" in params:
            v = params["min_area_px"]
            if not isinstance(v, int) or not (
                    MIN_AREA_RANGE[0] <= v <= MIN_AREA_RANGE[1]):
                return False
        if "min_confirm_speed_px" in params:
            v = params["min_confirm_speed_px"]
            if not isinstance(v, (int, float)) or not (
                    SPEED_GATE_RANGE[0] <= v <= SPEED_GATE_RANGE[1]):
                return False
        return True

    def apply_ota(self, data: dict[str, Any]) -> dict[str, Any] | None:
        """处理一条 ota.data → 生效 + 持久化；返回 ota_ack.data 或 None（忽略）。

        - 版本不比当前新：None（幂等忽略，不回执——云端重发由 ack 对账驱动）
        - 参数域非法：applied=false 回执（边缘保旧参数，版本不前进——
          契约 v1.4：同版本重发（修复参数后）可再被接受）
        - 正常：apply_params 回调 → applied=true 回执
        """
        try:
            incoming = version_no(data["model_version"])
        except (KeyError, ValueError):
            return None  # 非法 envelope 直接丢
        try:
            current = version_no(self.version)
        except ValueError:
            current = -1
        if incoming <= current:
            return None

        from_version = self.version
        params = data.get("params", {})
        if not self.validate_params(params):
            # 契约 v1.4：域外拒绝不消耗版本号——版本保持当前值，
            # 不落盘。同版本重发（参数修复后）满足 incoming > current
            # 可再被接受；防重复下发由云端版本对账承担，不由边缘
            # 预支版本号承担（否则云端对账永远认为已生效）。
            return {"model_version": data["model_version"], "applied": False,
                    "from_version": from_version}
        self.version = data["model_version"]
        self._apply_params(params)
        self._save(params)
        return {"model_version": data["model_version"], "applied": True,
                "from_version": from_version}

    def startup_ack_data(self) -> dict[str, Any] | None:
        """启动补发回执（from_version = 当前生效版本，语义为「当前版本回执」）。"""
        if self.version == "m-1":
            return None  # 从未收过 OTA，无需回执
        return {"model_version": self.version, "applied": True,
                "from_version": self.version}
