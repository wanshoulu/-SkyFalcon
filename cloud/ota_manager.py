"""云端 OTA 管理器：难例聚合 → 离线参数寻优 → 版本下发。

设计：docs/02-tech-design/m3-edge-cloud-loop.md §4。

闭环链路（M3 POC 语义）：
1. 云端订阅 sf/{site}/edge/+/hard，收集难例（含检测器参数快照）；
2. 难例攒到阈值（hard_min 条）→ 触发一轮聚合寻优：
   在 SF_DATA_PREFIX 场景上离线重放（BlobDetector+IoUTracker 纯组合，
   不走 MQTT——离线评测语义），对候选参数网格 {3.0, 2.6, 2.2, 1.8} ×
   {min_area_px: 4} 评估 dim 难例窗内召回与假航迹；
3. 择优：召回最大，假航迹增量 ≤ 容差（默认 +2 轨/分钟）；
   增益 ≥ min_gain_pp（百分点）才推——否则维持现状（防抖）；
4. 下发 ota（model_version m-{n} 单调递增），等边缘 ota_ack。
   applied=false（域外拒绝，契约 v1.4）→ 基线回退 + 记异常告警，
   不重试（参数域校验确定性，同 payload 重试必然再失败）。

聚合是 CPU 密集同步操作：cloud 主循环 asyncio.to_thread 包裹，不阻塞
检测流消费（设计 §4 线程模型）。

基线语义（v2）：寻优基线 = 当前已部署参数（deployed），不是网格[0]——
否则 OTA 生效后每轮都用旧基线重复推送同参数（版本空转）。
防抖语义：每轮完成评估即消费难例批次（无增益也消费）；仅场景数据
不可读（基础设施未就绪）时不消费、下轮重试。
持久化：state_path（SF_OTA_STATE）保存 version/deployed/last_result，
重启后版本单调性不回退（否则 edge 的版本门槛会拒绝重推）。
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 参数候选网格（M3 POC：检测灵敏度单一维度；网格扩展记录在 TDD §5）。
# min_confirm_speed_px（au410 校准）：静态杂波抑制速度门限 0.8 px/帧
# （五段实测 recall 持平 0.968、假轨 135→56 条 -58%）。合成场景默认 0
# （无静态热斑，行为不变）——真实段网格候选显式带 0.8。
CANDIDATE_GRID: list[dict[str, Any]] = [
    {"detect_sigma": 3.0, "min_area_px": 4, "min_confirm_speed_px": 0.8},
    {"detect_sigma": 3.0, "min_area_px": 4},
    {"detect_sigma": 2.6, "min_area_px": 4},
    {"detect_sigma": 2.2, "min_area_px": 4},
    {"detect_sigma": 1.8, "min_area_px": 4},
]


def evaluate_params_on_scenario(data_prefix: str,
                                params: dict[str, Any],
                                stride: int = 1) -> dict[str, float]:
    """离线重放一个场景评估参数（不依赖 MQTT/进程——纯函数式可测）。

    返回 {recall, false_tracks}：
    - recall：难例窗（meta.dim_windows）内真值帧被发布航迹覆盖的比例
      （20px 口径，与 e2e 一致）；
    - false_tracks：全场「从未与真值匹配（任意帧 20px 内）却发布过」的
      假航迹条数（按 track_id 去重；丢失后漂移的 ghost 在丢失前匹配过
      真值 → 不计——那是重捕获固有代价，不是 FAR 回归）。
    - stride：评测帧步进（1=逐帧）。recall 是比例估计量——同分布
      采样下 hit/tot 比率不变, 首选 1;OTA 寻优是「参数相对排序」用途,
      stride=4 采样 1/4 帧排序不变（探针实测 m3c: 1.8 > 2.2 > 2.6 > 3.0,
      增益差 ~74pp 远大于采样噪声）。BFS→scipy.label 后 5 候选
      热缓存 ~15s / 冷 ~32s, 适配 70s OTA 等待窗。
    """
    import json

    import numpy as np

    from edge.detect.detector import BlobDetector
    from edge.track.tracker import IoUTracker, TrackStatus

    with open(f"{data_prefix}_meta.json", encoding="utf-8") as fh:
        meta = json.load(fh)
    truth = np.load(f"{data_prefix}_truth.npy")
    # 评测窗:合成场景用 dim_windows(难例窗);真实数据集段(au410)
    # 无遮蔽窗概念 → 全程都是评测窗(否则 tot=0,recall 恒 0)。
    dim_windows = ([(w[0], w[1]) for w in meta.get("dim_windows", [])]
                   or [(0.0, float("inf"))])

    n_frames, fps = meta["n_frames"], meta["fps"]
    det = BlobDetector(detect_sigma=float(params.get("detect_sigma", 3.0)),
                       min_area_px=int(params.get("min_area_px", 4)))
    trk = IoUTracker(min_confirm_speed_px=float(
        params.get("min_confirm_speed_px", 0.0)))

    hit = tot = 0
    track_ever_matched: dict[int, bool] = {}
    track_published: dict[int, bool] = {}
    # mmap 按 chunk 缓存：逐帧 np.load 会在 1250 帧场景上开 1250 次文件
    # （×5 候选 = 6250 次 open），Windows 下句柄创建 dominates 实测时长；
    # chunk 常驻后同一段连续帧复用同一 mmap 视图（内存页由 OS 按需换入）。
    cur_ck = -1
    frames = None
    for fi in range(0, n_frames, max(1, stride)):
        ck, off = divmod(fi, meta["chunk_size"])
        if ck != cur_ck:
            frames_path = f"{data_prefix}_c{ck}.npy"
            frames = np.load(frames_path, mmap_mode="r")
            cur_ck = ck
        img = np.asarray(frames[off])
        dets = det.detect(np.asarray(img))
        tracks = trk.update(dets)
        pub = [t for t in tracks
               if t.status in (TrackStatus.CONFIRMED, TrackStatus.COASTING)]
        for tr in pub:
            track_published[tr.track_id] = True
        t = fi / fps
        present = truth[fi, 0, 2] > 0.5 if truth.shape[1] else False
        in_dim = any(w0 <= t < w1 for w0, w1 in dim_windows)
        if present and in_dim:
            tot += 1
            tx, ty = float(truth[fi, 0, 0]), float(truth[fi, 0, 1])
            for tr in pub:
                if (abs(tr.bbox[0] + tr.bbox[2] / 2 - tx) < 20 and
                        abs(tr.bbox[1] + tr.bbox[3] / 2 - ty) < 20):
                    hit += 1
                    track_ever_matched[tr.track_id] = True
                    break
        if present:
            tx, ty = float(truth[fi, 0, 0]), float(truth[fi, 0, 1])
            for tr in pub:
                if (abs(tr.bbox[0] + tr.bbox[2] / 2 - tx) < 20 and
                        abs(tr.bbox[1] + tr.bbox[3] / 2 - ty) < 20):
                    track_ever_matched[tr.track_id] = True
    false_tracks = sum(1 for tid, published in track_published.items()
                       if published and not track_ever_matched.get(tid, False))
    return {"recall": hit / max(1, tot), "false_tracks": float(false_tracks)}


class OtaManager:
    """难例聚合 + 寻优 + 版本管理（纯状态机；发布由 CloudBus 注入回调）"""

    def __init__(self, data_prefix: str | None = None,
                 hard_min: int = 3,
                 false_track_tolerance: int = 2,
                 min_gain_pp: float = 5.0,
                 state_path: str | Path | None = None) -> None:
        """
        data_prefix：寻优重放的场景（SF_DATA_PREFIX；None = 禁用寻优，
        仅记账——测试注入用）。
        hard_min：触发寻优的难例条数下限。
        false_track_tolerance：假航迹增量容差（轨/场景）。
        min_gain_pp：推送所需最小召回增益（百分点）。
        state_path：状态持久化文件（None = 不持久化，仅测试用）。
        """
        self.data_prefix = data_prefix
        self.hard_min = hard_min
        self.false_track_tolerance = false_track_tolerance
        self.min_gain_pp = min_gain_pp
        self.hard_count = 0
        self.version_no = 1  # 下发过的最大版本号（当前基线 m-1）
        # 当前已部署参数（寻优基线）。初始 = 工厂默认（网格[0]）；
        # 推送成功后更新为被选参数。
        self.deployed: dict[str, Any] = dict(CANDIDATE_GRID[0])
        self.last_result: dict[str, Any] | None = None
        self.acks: list[dict[str, Any]] = []   # 最近回执（环形 20 条）
        # v1.4：拒收回退基线（推送前快照；applied=false 时恢复）
        self._deployed_before_push: dict[str, Any] | None = None
        self.last_reject: dict[str, Any] | None = None
        self.retraining = False                # 主循环置位（board 可观测）
        self._state_path = Path(state_path) if state_path else None
        self._load_state()

    # ---- 持久化 -----------------------------------------------------------

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.exists():
            return
        try:
            saved = json.loads(self._state_path.read_text(encoding="utf-8"))
            self.version_no = int(saved["version_no"])
            self.deployed = dict(saved["deployed"])
            self.last_result = saved.get("last_result")
        except (ValueError, KeyError, OSError) as e:
            log.warning("OTA 状态文件损坏, 忽略: %s", e)

    def _save_state(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(
            json.dumps({"version_no": self.version_no,
                        "deployed": self.deployed,
                        "last_result": self.last_result},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 难例收集 ---------------------------------------------------------

    def record_hard(self, data: dict[str, Any]) -> None:
        """收到一条 hard → 计数（POC：聚合输入为场景重放，hard 只做触发器
        与参数快照审计；帧级难例挖掘记录在 TDD §5 演进）。"""
        self.hard_count += 1

    def should_retrain(self) -> bool:
        return self.hard_count >= self.hard_min

    def record_ack(self, data: dict[str, Any]) -> None:
        """收到一条 ota_ack → 记账（环形 20 条，board /api/ota 暴露）。"""
        now = datetime.now(UTC)
        ts = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
        entry = {"recv_ts": ts,
                 **{k: data.get(k) for k in
                    ("model_version", "applied", "from_version")}}
        self.acks.append(entry)
        del self.acks[:-20]
        if data.get("applied") is False:
            self._handle_reject(data)

    def _handle_reject(self, data: dict[str, Any]) -> None:
        """域外拒收回执（契约 v1.4）：告警 + 基线回退，不重试。

        边缘拒收 = 边缘实际仍在跑推送前参数。此时 self.deployed 已被
        retrain 乐观更新为被拒参数——不回退的话，下一轮寻优基线就是
        一个从未生效过的幻影参数（对账永远错）。回退仅匹配「拒收的
        正是最后一次下发」的情形（多连发无 ack 的竞态窗口留 POC）。
        """
        rejected = data.get("model_version")
        self.last_reject = {"model_version": rejected,
                            "from_version": data.get("from_version")}
        log.warning("OTA 拒收 (applied=false): %s ← 边缘实际运行 %s "
                    "(契约 v1.4: 参数域校验失败, 不重试)",
                    rejected, data.get("from_version"))
        if (rejected == f"m-{self.version_no}"
                and self._deployed_before_push is not None):
            self.deployed = dict(self._deployed_before_push)
            self._deployed_before_push = None
            self._save_state()

    def snapshot(self) -> dict[str, Any]:
        """board /api/ota 状态视图。"""
        return {
            "enabled": bool(self.data_prefix),
            "hard_count": self.hard_count,
            "hard_min": self.hard_min,
            "version_no": f"m-{self.version_no}",
            "deployed": dict(self.deployed),
            "last_result": self.last_result,
            "acks": list(self.acks),
            "retraining": self.retraining,
            "last_reject": self.last_reject,
        }

    # ---- 寻优 -------------------------------------------------------------

    def retrain(self) -> dict[str, Any] | None:
        """聚合寻优一轮 → 返回 ota.data payload 或 None（无增益/无场景）。

        返回 None 的情形（审计口径）：
        - data_prefix 未配置（寻优禁用；难例不消费，仅记账）
        - 场景文件不可读（基础设施未就绪；难例不消费，下批重试）
        - 增益 < min_gain_pp 或假航迹超容差（防抖；难例批次已消费）
        """
        if not self.data_prefix:
            return None
        baseline = dict(self.deployed)
        try:
            base_metrics = evaluate_params_on_scenario(
                self.data_prefix, baseline, stride=4)
        except (OSError, KeyError, ValueError) as e:
            log.warning("OTA 寻优场景不可读 (%s): %s", self.data_prefix, e)
            return None
        candidates = [dict(c) for c in CANDIDATE_GRID if c != self.deployed]
        best: dict[str, Any] | None = None
        for params in candidates:
            m = evaluate_params_on_scenario(self.data_prefix, params, stride=4)
            gain_pp = (m["recall"] - base_metrics["recall"]) * 100.0
            if m["false_tracks"] - base_metrics["false_tracks"] > \
                    self.false_track_tolerance:
                continue  # 假航迹超容差
            if best is None or m["recall"] > best["metrics"]["recall"]:
                best = {"params": params, "metrics": m, "gain_pp": gain_pp}
        consumed = self.hard_count
        self.hard_count = 0  # 本轮批次已消费（无论是否推送——防抖）
        self.last_result = {"baseline": base_metrics,
                            "best": best, "hard_count": consumed,
                            "pushed": None}
        self._save_state()
        if best is None or best["gain_pp"] < self.min_gain_pp:
            log.info("OTA 寻优无合格增益 (gain=%.1fpp < %.1fpp, hard=%d)",
                     best["gain_pp"] if best else -100.0,
                     self.min_gain_pp, consumed)
            return None
        self.version_no += 1
        self._deployed_before_push = dict(self.deployed)
        self.deployed = dict(best["params"])
        self.last_result["pushed"] = f"m-{self.version_no}"
        self._save_state()
        note = (f"recall {base_metrics['recall']:.2f}"
                f"->{best['metrics']['recall']:.2f}, "
                f"false_tracks {base_metrics['false_tracks']:.0f}"
                f"->{best['metrics']['false_tracks']:.0f}")
        return {
            "model_version": f"m-{self.version_no}",
            "params": dict(best["params"]),
            "rollout_pct": 100,
            "hard_count": consumed,
            "training_note": note,
        }
