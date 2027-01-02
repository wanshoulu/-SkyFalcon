"""审查 #7 守卫：covariance_diag 真实输出（P 对角线）+ 元素序。

- test_cov_diag_real_and_ordered：engine.cov_diag / main._track_payload /
  stereo.track_payload 三处 P 对角真实输出，元素序 {x,y,vx,vy}
  （契约 §4 注记），真实值过契约校验器。
- test_stereo_cov_diag_order：stereo P0 构造值换序断言。

GNN 匈牙利关联曾同期实现并实测回退（au410 连续率 80%→73.33%，
机制与证据见 fusion.md §13）——负结果已归档，无对应在库测试。
"""

from __future__ import annotations

import numpy as np

from cloud.fusion.engine import FusionEngine
from sim.render import EPOCH_START_S, iso_utc
from tools.check_contracts import validate


def _detect(sensor_id: str, ts_s: float, dets: list[dict],
            meas_type: str = "bbox") -> dict:
    return {"schema": "sf.v1", "type": "detect", "site": "testbed",
            "source": sensor_id, "ts": iso_utc(EPOCH_START_S + ts_s), "seq": 1,
            "data": {"frame_id": int(ts_s * 10),
                     "frame_ts": iso_utc(EPOCH_START_S + ts_s),
                     "detections": dets, "meas_type": meas_type, "frame": "site"}}


def _point_det(x: float, y: float, meas_cov: tuple[float, float]) -> dict:
    return {"track_id": "1", "bbox": [x - 4.0, y - 4.0, 8.0, 8.0], "cls": "uav",
            "conf": 0.9, "tracker_status": "raw", "meas_cov": list(meas_cov)}


def test_cov_diag_real_and_ordered() -> None:
    """covariance_diag 恒 0 → P 对角真实输出；元素序 {x,y,vx,vy}。

    meas_cov=[4,36]（x 轴紧 y 轴松）→ var_x < var_y < var_vx：若实现
    错序为滤波器状态序 [x,vx,y,vy]，则 var_vx 会插到第 2 位被断言
    [1] < [2] 捕获。
    """
    eng = FusionEngine()
    for fi in range(8):
        eng.feed_detect(_detect(
            "eo-ir-01", fi * 0.04,
            [_point_det(500.0 + 3.0 * fi, 400.0, (4.0, 36.0))],
            meas_type="point"))
    tracks = eng.active_tracks()
    assert len(tracks) == 1
    t = tracks[0]
    assert all(v > 0.0 for v in t.cov_diag), "P 对角非零（审查 #7 前恒 0）"
    assert t.cov_diag[0] < t.cov_diag[1] < t.cov_diag[2], "元素序 {x,y,vx,vy}"
    assert t.cov_diag[3] > t.cov_diag[0], "速度方差 > 位置方差"
    kf = eng._tracks[t.track_id]
    assert t.cov_diag == (float(kf.cov[0, 0]), float(kf.cov[2, 2]),
                          float(kf.cov[1, 1]), float(kf.cov[3, 3]))

    # 发布 payload：真实协方差 + 契约校验器
    from cloud.main import _track_payload

    iso = t.last_update.strftime("%Y-%m-%dT%H:%M:%S.") + \
        f"{t.last_update.microsecond // 1000:03d}Z"
    payload = _track_payload(t, iso)
    assert payload["covariance_diag"] == [round(v, 3) for v in t.cov_diag]
    assert all(v > 0 for v in payload["covariance_diag"])
    validate({"schema": "sf.v1", "type": "track", "site": "testbed",
              "source": "fusion-01", "ts": iso, "seq": 1, "data": payload})


def test_stereo_cov_diag_order() -> None:
    """stereo track_payload：P 对角真实输出 + 元素序 {x,y,vx,vy}。

    _Kalman3D 状态序 [e,ve,n,vn,u,vu]；P0 = diag(1,25,4,25,9,25)
    （位置 σ 1/2/3 m、速度 σ 5 m/s）→ 正确序 [var_e,var_n,var_ve,var_vn]
    /mpp²；旧实现错序 [var_e,var_ve,var_n,var_vn] 会被本断言捕获。
    """
    from cloud.fusion.geo import SITE_CALIB
    from cloud.fusion.stereo import StereoTrack, _Kalman3D, track_payload

    kf = _Kalman3D(np.array([10.0, 20.0, 5.0]), np.array([1.0, 2.0, 3.0]))
    tr = StereoTrack(track_id="D1", kalman=kf, hits=5)
    pl = track_payload(tr)
    mpp = SITE_CALIB["m_per_px"]
    assert pl["covariance_diag"] == [
        round(1.0 / mpp ** 2, 3), round(4.0 / mpp ** 2, 3),
        round(25.0 / mpp ** 2, 3), round(25.0 / mpp ** 2, 3)]
    validate({"schema": "sf.v1", "type": "track", "site": "testbed",
              "source": "fusion-01", "ts": iso_utc(EPOCH_START_S), "seq": 1,
              "data": pl})


if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-v"]))
