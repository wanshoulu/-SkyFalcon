"""Convert Anti-UAV410 segments (per-segment zips) into skyfalcon replay format.

Source: huseyincavus/anti-uav410 (cc-by-nc-4.0), derived from the Anti-UAV410
challenge data (arXiv:2101.08466). IR frames 640x512 grayscale-stored-as-RGB;
IR_label.json carries per-frame {exist: [0/1...], gt_rect: [[x,y,w,h]...]}
(x,y = top-left corner).

Output (prerender-compatible, so edge/cloud replay and metrics work
unchanged; see sim/prerender.py):
    data/scenario_au410_<seg>_c{k}.npy   chunked uint8 frames (H, W)
    data/scenario_au410_<seg>_truth.npy  (N, max_targets, 3) float32 [x, y, present]
    data/scenario_au410_<seg>_meta.json  prerender meta fields
Truth is converted to center coordinates (cx = x + w/2, cy = y + h/2) to match
the sim convention (render.py truth = blob center; metrics compares centers).

Usage:
    python tools/dataset_convert.py data/external/hf/<seg>.zip [--out data]
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

CHUNK_FRAMES = 500  # 与 sim/prerender.py 一致
FPS = 25  # 数据集标称帧率


def convert(zip_path: Path, out_root: Path) -> Path:
    stem = f"scenario_au410_{zip_path.stem}"
    out_prefix = out_root / stem
    meta_path = out_root / (stem + "_meta.json")
    if meta_path.exists():
        print(f"[skip] {meta_path} 已存在")
        return out_prefix

    zf = zipfile.ZipFile(zip_path)
    names = zf.namelist()
    label_name = next(n for n in names if n.endswith("IR_label.json"))
    label = json.loads(zf.read(label_name))
    jpgs = sorted(n for n in names if n.endswith(".jpg"))
    assert len(jpgs) == len(label["exist"]), (
        f"frame/label mismatch: {len(jpgs)} jpg vs {len(label['exist'])} labels"
    )

    n = len(jpgs)
    n_chunks = (n + CHUNK_FRAMES - 1) // CHUNK_FRAMES
    out_root.mkdir(parents=True, exist_ok=True)

    truth = np.zeros((n, 1, 3), dtype=np.float32)  # 单目标数据集: max_targets=1
    for chunk in range(n_chunks):
        lo, hi = chunk * CHUNK_FRAMES, min((chunk + 1) * CHUNK_FRAMES, n)
        arr = np.lib.format.open_memmap(
            out_root / f"{stem}_c{chunk}.npy", mode="w+", dtype=np.uint8,
            shape=(hi - lo, 512, 640))
        for i in range(lo, hi):
            im = Image.open(io.BytesIO(zf.read(jpgs[i])))
            if im.mode != "RGB":
                im = im.convert("RGB")
            # 灰度存成 RGB(R≈G≈B),取 R 通道 = IR 强度
            arr[i - lo] = np.asarray(im, dtype=np.uint8)[:, :, 0]
            if label["exist"][i]:
                x, y, w, h = (float(v) for v in label["gt_rect"][i])
                truth[i, 0] = (x + w / 2, y + h / 2, 1.0)
        arr.flush()
        del arr

    presence = int(truth[:, :, 2].sum())
    meta = {
        "n_frames": n,
        "fps": FPS,
        "width": 640,
        "height": 512,
        "chunk_size": CHUNK_FRAMES,
        "n_chunks": n_chunks,
        "epoch_start_s": 1_767_225_600.0,  # 与 sim/render.py EPOCH_START_S 一致
        "preset": stem,
        "source": "anti-uav410 (cc-by-nc-4.0)",
        "segment": zip_path.stem,
        "truth_path": str(out_root / (stem + "_truth.npy")),
        "presence_frames": presence,
        "presence_ratio": presence / n if n else 0.0,
    }
    np.save(out_root / (stem + "_truth.npy"), truth)
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(f"[ok] {stem}: {n} frames, presence {presence}/{n}")
    return out_prefix


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("zips", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, default=Path("data"))
    args = ap.parse_args()
    for z in args.zips:
        convert(z, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
