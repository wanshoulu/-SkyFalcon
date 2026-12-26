"""开发期快检（不进 CI）：单帧检测耗时与正确性（tiny 场景 + easy 少量帧）。"""

import sys
import time

sys.path.insert(0, ".")

from edge.detect.blob import BlobDetector  # noqa: E402
from sim.render import Scenario  # noqa: E402
from sim.scenario import ScenarioParams  # noqa: E402

# tiny：480p、10s、同噪声模型
tiny = ScenarioParams(
    width=640, height=480, fps=25, duration_s=10.0,
    miss_rate=0.10, clutter_rate=0.005,
    seed=42,
)
sc = Scenario(tiny)
det = BlobDetector(miss_rate=0.0)

t0 = time.perf_counter()
n_dets = 0
n_frames = 0
for frame, _ts, _fi, _targets in sc.frames_with_truth():
    d = det.detect(frame)
    n_dets += len(d)
    n_frames += 1
dt = time.perf_counter() - t0
print(f"tiny 480p: {n_frames} frames, {n_dets} detections, {dt:.1f}s "
      f"({dt / n_frames * 1000:.1f} ms/frame)")

# 检测正确性：目标在场帧的检测中心应贴近真值
tp = fn = 0
det2 = BlobDetector(miss_rate=0.0)
sc2 = Scenario(tiny)
for frame, _ts, _fi, targets in sc2.frames_with_truth():
    dets = det2.detect(frame)
    if targets:
        tx, ty = targets[0][0], targets[0][1]
        hit = any(abs(D.bbox[0] + D.bbox[2] / 2 - tx) < 20
                  and abs(D.bbox[1] + D.bbox[3] / 2 - ty) < 20 for D in dets)
        tp += hit
        fn += (not hit)
print(f"tiny Pd={tp}/{tp + fn} = {tp / (tp + fn) if tp + fn else 0:.3f}")
