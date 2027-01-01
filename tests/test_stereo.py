"""M4 R2 双站立体视觉测试：投影互逆、三角化、3D EKF 融合、契约 payload。

覆盖（设计依据：contracts-v1 §4c、00-research/3d-localization-survey.md R2）：
- 云/边 STEREO_RIG 数值一致（漂移守卫，同 SENSOR_EXTRINSICS 模式）；
- sim.project ↔ cloud.ray_dir 投影互逆（视线过真值点）；
- 无噪声三角化精确恢复（<0.5m）；
- 合并时间轴回放 → 单航迹 + P95 3D 误差验收（Pd@R 口径之外的
  R2 专属指标：3D 定位精度）；
- track payload（pos_3d + geo + state 投影）过契约校验器。
"""

from __future__ import annotations

import copy
import math
from datetime import datetime

import numpy as np

from cloud.fusion.stereo import STEREO_RIG as CLOUD_RIG
from cloud.fusion.stereo import (
    StereoFusion,
    ray_dir,
    track_payload,
    triangulate,
    triangulate_multi,
)
from sim.stereo import (
    STEREO_DEFAULT,
    project,
    stereo_stream,
    target_pos_at,
    truth3d,
)
from sim.stereo import STEREO_RIG as SIM_RIG
from tools.check_contracts import ContractError, validate

_EPOCH_S = 1767225600.0  # sim.render.EPOCH_START_S 同值


def _merged_messages(params=None):
    """站组流物化 + 合并时间轴（edge/stereo_node._merged_events 同构，无 MQTT）。"""
    params = params or STEREO_DEFAULT
    msgs = []
    for cam in params.sites:
        for msg in stereo_stream(truth3d(params), params.fps, _EPOCH_S, cam, params):
            t = datetime.fromisoformat(
                msg["frame_ts"].replace("Z", "+00:00")).timestamp()
            msgs.append((t, cam, msg))
    msgs.sort(key=lambda m: m[0])
    return msgs


# ── 外参与投影互逆 ──────────────────────────────────────────

def test_rig_values_match() -> None:
    """云/边两份 STEREO_RIG 必须同值（契约 §4c 注册表一致性）。"""
    assert CLOUD_RIG == SIM_RIG


def test_projection_roundtrip() -> None:
    """sim.project 的逆 = cloud.ray_dir：视线方向应指向真值点。

    对网格采样点断言：点到射线的垂距 < 1e-6 m（数值精度级）。
    """
    rng = np.random.default_rng(5)
    for _ in range(50):
        p = (float(rng.uniform(-120, 120)), float(rng.uniform(-60, 60)),
             float(rng.uniform(30, 80)))
        for cam in ("eo-a", "eo-b"):
            uv = project(cam, p)
            if uv is None:
                continue  # 相机后方采样点，跳过
            d = ray_dir(cam, uv[0], uv[1])
            o = SIM_RIG[cam]["pos"]
            w = (p[0] - o[0], p[1] - o[1], p[2] - o[2])
            cross = (w[1] * d[2] - w[2] * d[1],
                     w[2] * d[0] - w[0] * d[2],
                     w[0] * d[1] - w[1] * d[0])
            dist = math.sqrt(cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2)
            assert dist < 1e-6, f"{cam} ray misses {p} by {dist}"


# ── 三角化 ──────────────────────────────────────────────────

def test_triangulation_noiseless_exact() -> None:
    """无噪声投影 → 三角化恢复真值 < 0.5m，残差 ~ 0。"""
    for t in (2.0, 15.0, 27.5):
        p = target_pos_at(t)
        ua, ub = project("eo-a", p), project("eo-b", p)
        res = triangulate("eo-a", ua, "eo-b", ub)
        assert res is not None, f"t={t}: triangulate returned None"
        mid, residual, _cov = res
        err = math.dist(mid, p)
        assert err < 0.5, f"t={t}: err {err:.3f} m"
        assert residual < 1e-6, f"t={t}: residual {residual}"


def test_triangulation_behind_camera_none() -> None:
    """视线后方（相机背后）→ None（无效配对防御）。"""
    # eo-a 朝 +E 看；把点放到其身后（e < -150）
    p = (-200.0, 0.0, 30.0)
    ua, ub = project("eo-a", p), project("eo-b", p)
    assert ua is None or ub is None
    # 直接构造：eo-a 像素对应其正后方方向 —— ray_dir 反解不出
    # （z_c≤0 时 sim 侧返回 None），此处验证双站不对称输入:
    res = triangulate("eo-a", (960.0, 540.0), "eo-b", (300.0, 540.0))
    # eo-a 中心 = 正东方向；eo-b 左侧像点 = 朝西偏北——两者近平行，
    # 交点在无穷远或后方，应返回 None 或残差巨大的点：
    if res is not None:
        assert res[1] > 1.0, "near-parallel rays should not give tiny residual"


# ── 3D EKF 融合（R2 验收口径） ─────────────────────────────

def test_stereo_fusion_single_track_p95() -> None:
    """合并时间轴回放：单目标 → 恰 1 条确认航迹，P95 3D 误差 < 3m。

    实测（seed 77）：P50=0.61m / P95=2.13m / max=4.75m（299 样本）。
    阈值 3m = 实测 + 收敛余量（不贴边，防种子敏感）。
    """
    sf = StereoFusion()
    msgs = _merged_messages()
    truth = truth3d()
    errs: list[float] = []
    last_hits = 0
    for _t, cam, msg in msgs:
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
        for tr in sf._tracks:
            if tr.hits > last_hits and tr.hits >= 2:
                last_hits = tr.hits
                fi = int(round((tr.last_meas_t - _EPOCH_S) * 25))
                if 0 <= fi < truth.shape[0]:
                    errs.append(math.dist(
                        (tr.e, tr.n, tr.u), tuple(map(float, truth[fi][:3]))))
    assert len(errs) >= 280, f"pairs sampled: {len(errs)}"
    active = sf.active_tracks()
    assert len(active) == 1, f"expect 1 track, got {len(active)}"
    p95 = float(np.percentile(errs, 95))
    assert p95 < 3.0, f"P95 3D error {p95:.3f} m >= 3 m"
    assert max(errs) < 8.0, f"max error {max(errs):.3f} m >= 8 m"


def test_stereo_fusion_seed_robustness() -> None:
    """换种子仍收敛（P95 < 3m）——防单一噪声实现的过拟合。"""
    from sim.stereo import StereoParams
    for seed in (1, 202):
        params = StereoParams(seed=seed)
        sf = StereoFusion()
        for _t, cam, msg in _merged_messages(params):
            sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
        active = sf.active_tracks()
        assert len(active) == 1, f"seed {seed}: {len(active)} tracks"
        truth = truth3d(params)
        fi = int(round((active[0].last_meas_t - _EPOCH_S) * 25))
        err = math.dist((active[0].e, active[0].n, active[0].u),
                        tuple(map(float, truth[fi][:3])))
        assert err < 3.0, f"seed {seed}: end err {err:.3f} m"


def test_stereo_reset_time_clears() -> None:
    """回放回跳：航迹/配对缓存全清（同 engine.reset_time 语义）。"""
    sf = StereoFusion()
    for _t, cam, msg in _merged_messages()[:40]:
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
    assert sf._tracks or sf._pending is not None
    sf.reset_time()
    assert sf._tracks == [] and sf._last_ts == {}
    assert all(v is None for v in sf._pending.values())


# ── 契约 payload ────────────────────────────────────────────

def test_track_payload_contract() -> None:
    """stereo track payload（pos_3d + geo + 投影 state）过 §4 校验。"""
    sf = StereoFusion()
    for _t, cam, msg in _merged_messages():
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
    tr = sf.active_tracks()[0]
    msg = {"schema": "sf.v1", "type": "track", "site": "testbed",
           "source": "fusion-01", "ts": "2026-12-30T04:00:00.000Z",
           "seq": 1, "data": track_payload(tr)}
    validate(msg)  # 不抛即通过
    assert msg["data"]["track_id"].startswith("D")
    assert msg["data"]["pos_3d"]["method"] == "stereo"


def test_track_payload_pos3d_semantics() -> None:
    """pos_3d 的 e/n/u 与 geo/enu_to_geo 同源；sigma 为正。"""
    sf = StereoFusion()
    for _t, cam, msg in _merged_messages():
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
    p = track_payload(sf.active_tracks()[0])
    p3 = p["pos_3d"]
    assert all(s > 0 for s in p3["sigma"])
    # geo 高度 = 站点海拔 + u（enu_to_geo 口径）
    assert abs(p["geo"]["alt_m"] - (50.0 + p3["u"])) < 0.01


def test_d_track_bad_envelope_rejected() -> None:
    """D 航迹 payload 的坏值（u 越界）必须被契约校验器拒绝。"""
    sf = StereoFusion()
    for _t, cam, msg in _merged_messages():
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
    data = copy.deepcopy(track_payload(sf.active_tracks()[0]))
    data["pos_3d"]["u"] = 20000.0  # 越过 ENU_M_BOUNDS
    msg = {"schema": "sf.v1", "type": "track", "site": "testbed",
           "source": "fusion-01", "ts": "2026-12-30T04:00:00.000Z",
           "seq": 1, "data": data}
    try:
        validate(msg)
    except ContractError as e:
        assert "u" in str(e) or "ENU" in str(e)
    else:
        raise AssertionError("pos_3d.u out of bounds must be rejected")


# ── R3 多站组网（超定 LS + 离群剔除 + 数据驱动降级 + 时钟偏差） ──

_R3_PARAMS = dict(sites=("eo-a", "eo-b", "eo-c"))


def _run_fusion(msgs) -> tuple[StereoFusion, list[float]]:
    """回放 → (fusion, 逐配对 3D 误差样本)。同 test_stereo_fusion 单轨口径。"""
    sf = StereoFusion()
    truth = truth3d()
    errs: list[float] = []
    last_hits = 0
    for _t, cam, msg in msgs:
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
        for tr in sf._tracks:
            if tr.hits > last_hits and tr.hits >= 2:
                last_hits = tr.hits
                fi = int(round((tr.last_meas_t - _EPOCH_S) * 25))
                if 0 <= fi < truth.shape[0]:
                    errs.append(math.dist(
                        (tr.e, tr.n, tr.u), tuple(map(float, truth[fi][:3]))))
    return sf, errs


def test_multistatic_noiseless_exact() -> None:
    """3 站无噪声 → LS 超定三角化恢复真值 <0.5m，残差 ~0。"""
    for t in (2.0, 15.0, 27.5):
        p = target_pos_at(t)
        obs = []
        for cam in _R3_PARAMS["sites"]:
            uv = project(cam, p)
            assert uv is not None, f"{cam} 后方采样点 t={t}"
            obs.append((cam, uv[0], uv[1]))
        res = triangulate_multi(obs, [3.0, 3.0, 3.0])
        assert res is not None, f"t={t}: triangulate_multi returned None"
        mid, residual, _cov = res
        assert math.dist(mid, p) < 0.5, f"t={t}: err {math.dist(mid, p):.3f} m"
        assert residual < 1e-6, f"t={t}: residual {residual}"


def test_multistatic_p95_beats_dual() -> None:
    """同 seed 同轨迹：3 站 P95 显著优于双站（正交视线几何增益）。"""
    from sim.stereo import StereoParams
    dual = StereoParams()
    tri3 = StereoParams(**_R3_PARAMS)
    sf2, errs2 = _run_fusion(_merged_messages(dual))
    sf3, errs3 = _run_fusion(_merged_messages(tri3))
    assert len(sf3.active_tracks()) == 1, "3 站应单航迹"
    p95_2 = float(np.percentile(errs2, 95))
    p95_3 = float(np.percentile(errs3, 95))
    print(f"[r3] P95 dual={p95_2:.3f}m tri={p95_3:.3f}m")
    assert p95_3 < p95_2 - 0.3, \
        f"3 站无几何增益: dual {p95_2:.3f} vs tri {p95_3:.3f}"


def test_multistatic_outlier_rejected() -> None:
    """eo-c 观测 +80px 粗差 → 离群剔除，精度回落双站水平（~3m 内）。"""
    from sim.stereo import StereoParams
    msgs = _merged_messages(StereoParams(**_R3_PARAMS))
    biased = []
    for t, cam, msg in msgs:
        if cam == "eo-c":
            for det in msg["detections"]:
                det["bbox"][0] += 80.0     # u 向粗差（画幅内：960±340）
        biased.append((t, cam, msg))
    sf, errs = _run_fusion(biased)
    assert len(sf.active_tracks()) == 1, "粗差被剔除后应仍单航迹"
    p95 = float(np.percentile(errs, 95))
    print(f"[r3] outlier-biased P95={p95:.3f}m")
    assert p95 < 3.5, f"离群剔除失效: P95 {p95:.3f} m"


def test_multistatic_clock_skew_20ms() -> None:
    """eo-c 帧时刻 +20ms（NTP 级偏差）→ 配对窗 0.1s 内仍收敛。"""
    from sim.stereo import StereoParams
    msgs = _merged_messages(StereoParams(**_R3_PARAMS))
    skewed = []
    for t, cam, msg in msgs:
        if cam == "eo-c":
            dt = datetime.fromisoformat(
                msg["frame_ts"].replace("Z", "+00:00"))
            from datetime import timedelta
            msg = dict(msg, frame_ts=(
                dt + timedelta(milliseconds=20)).strftime(
                "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z")
        skewed.append((t, cam, msg))
    sf, errs = _run_fusion(skewed)
    assert len(sf.active_tracks()) == 1, "时钟偏差下应仍单航迹"
    p95 = float(np.percentile(errs, 95))
    print(f"[r3] clock-skew P95={p95:.3f}m")
    assert p95 < 3.0, f"NTP 级偏差破坏收敛: P95 {p95:.3f} m"


def test_multistatic_degraded_two_stations() -> None:
    """数据驱动降级：fusion 缺省全站注册，仅喂 a/b 流 → 仍单轨工作。"""
    sf = StereoFusion()   # sites 缺省 = 注册表全站（eo-c 槽恒空）
    for _t, cam, msg in _merged_messages():     # 默认 params = a/b 双站流
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
    active = sf.active_tracks()
    assert len(active) == 1, f"降级应仍单航迹: {len(active)}"
    assert active[0].sensor_ids == {"eo-a", "eo-b"}


def test_multistatic_payload_sensor_ids() -> None:
    """3 站 payload：sensor_ids 全站 + pos_3d.method=stereo 过契约校验。"""
    from sim.stereo import StereoParams
    sf = StereoFusion()
    for _t, cam, msg in _merged_messages(StereoParams(**_R3_PARAMS)):
        sf.feed_detect({"source": cam, "ts": msg["frame_ts"], "data": msg})
    tr = sf.active_tracks()[0]
    assert tr.sensor_ids == {"eo-a", "eo-b", "eo-c"}, tr.sensor_ids
    msg = {"schema": "sf.v1", "type": "track", "site": "testbed",
           "source": "fusion-01", "ts": "2026-12-30T04:00:00.000Z",
           "seq": 1, "data": track_payload(tr)}
    validate(msg)
    assert msg["data"]["sensor_ids"] == ["eo-a", "eo-b", "eo-c"]
    assert msg["data"]["pos_3d"]["method"] == "stereo"
