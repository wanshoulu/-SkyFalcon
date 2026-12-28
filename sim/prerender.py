"""预渲染器：把合成场景一次性落盘为分块 uint8 memmap + 真值旁路。

产物（data/ 目录，gitignored；32 位 numpy 单数组上限 2^31 元素 → 分块）：
- {stem}_c{k}.npy     (chunk, H, W) uint8 帧块（每块 ≤500 帧）
- {stem}_truth.npy    (N, max_targets, 3) float32：[x, y, present]
- {stem}_meta.json    n_frames / fps / width / height / chunk_size / epoch_start_s

用法：
    python -m sim.prerender --preset easy
    python -m sim.prerender --preset hard
    python -m sim.prerender --preset m2
    python -m sim.prerender --preset m3
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from sim.render import EPOCH_START_S, Scenario
from sim.scenario import EASY, HARD, M2_MULTI, M3_DIM, ScenarioParams

PRESETS: dict[str, ScenarioParams] = {"easy": EASY, "hard": HARD, "m2": M2_MULTI,
                                      "m3": M3_DIM}
CHUNK_FRAMES = 500

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def prerender(params: ScenarioParams, stem: Path) -> dict[str, object]:
    """渲染整个场景并写入分块帧堆 + 真值旁路。返回统计信息（同时写 meta.json）。"""
    sc = Scenario(params)
    p = params
    n_frames = int(p.duration_s * p.fps)
    n_chunks = (n_frames + CHUNK_FRAMES - 1) // CHUNK_FRAMES
    DATA_DIR.mkdir(exist_ok=True)

    frames_meta = {
        "n_frames": n_frames,
        "fps": p.fps,
        "width": p.width,
        "height": p.height,
        "chunk_size": CHUNK_FRAMES,
        "n_chunks": n_chunks,
        "epoch_start_s": EPOCH_START_S,
        "preset": str(stem.name),
        # M2：遮挡窗（EO 盲区；msim_node 读此参数——单一真理源）
        "occlusions": [[t0, t1] for (t0, t1) in p.occlusions],
        # M3：暗淡窗（低 SNR 难例源；OTA 聚合的靶区）
        "dim_windows": [[t0, t1, amp] for (t0, t1, amp) in p.dim_windows],
    }

    truth = np.zeros((n_frames, p.n_targets, 3), dtype=np.float32)
    t0 = time.perf_counter()
    n_present = 0
    chunk_file = None
    chunk_arr: np.ndarray | None = None
    cur_chunk = -1
    for frame, _ts, fi, targets in sc.frames_with_truth():
        ck, off = divmod(fi, CHUNK_FRAMES)
        if ck != cur_chunk:
            if chunk_arr is not None:
                chunk_arr.flush()  # type: ignore[union-attr]
                del chunk_arr      # 释放 mmap 地址空间（32 位进程约束）
                chunk_arr = None
                chunk_file = None
            cur_chunk = ck
            chunk_file = stem.parent / f"{stem.name}_c{ck}.npy"
            in_chunk = min(CHUNK_FRAMES, n_frames - ck * CHUNK_FRAMES)
            chunk_arr = np.lib.format.open_memmap(
                chunk_file, mode="w+", dtype=np.uint8,
                shape=(in_chunk, p.height, p.width))
        chunk_arr[off] = np.clip(frame, 0, 255).astype(np.uint8)  # type: ignore[index]
        for k, (x, y) in enumerate(targets):
            truth[fi, k] = (x, y, 1.0)
            n_present += 1
    if chunk_arr is not None:
        chunk_arr.flush()  # type: ignore[union-attr]
    truth_path = stem.parent / (stem.name + "_truth.npy")
    np.save(truth_path, truth)

    meta_path = stem.parent / (stem.name + "_meta.json")
    meta = {**frames_meta,
            "truth_path": str(truth_path),
            "presence_frames": n_present,
            "presence_ratio": n_present / (n_frames * p.n_targets) if n_frames else 0.0,
            "render_seconds": round(time.perf_counter() - t0, 1)}
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="预渲染合成场景到 data/")
    ap.add_argument("--preset", choices=list(PRESETS), default="easy")
    ap.add_argument("--duration", type=float, default=None, help="覆盖时长（秒）")
    args = ap.parse_args(argv)

    params = PRESETS[args.preset]
    if args.duration is not None:
        params = replace(params, duration_s=args.duration)

    meta = prerender(params, DATA_DIR / f"scenario_{args.preset}")
    for k, v in meta.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
