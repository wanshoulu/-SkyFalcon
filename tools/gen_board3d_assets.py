"""生成 3D 态势视图的离线底图纹理（board.md §7）。

Cesium 离线模式用 SingleTileImageryProvider 把一张 PNG 铺到站点
±GRID_M 的矩形上，作为地面网格底图（无 ion token / 无瓦片服务）。

设计语言对齐 ADR-006（Ontology-plus 白底浅色系）：
  - 底色 #FFFFFF，网格线 zinc-200 #E4E4E7，主网格 zinc-300 #D4D4D8；
  - 中心站点标记：NVIDIA 绿 #84B745 十字 + 圆环；
  - 边缘 8px 渐隐晕影，避免贴图矩形硬边在 3D 里露馅。

用法：python tools/gen_board3d_assets.py  （幂等，直接覆盖输出）
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

# 与 cloud/fusion/geo.py SITE_CALIB 一致（勿独立漂移：改站点先改 geo.py）
SITE_LON = 116.4074
SITE_LAT = 39.9042

GRID_M = 300.0  # 底图覆盖半径（米）：站点 ±300m

SIZE = 2048     # 纹理边长（px）；2048/600m ≈ 3.4px/m，够 1 桌面级清晰度
CELL_M = 50.0   # 次网格间距（米）；主网格 = 5 × CELL

BG = (255, 255, 255, 255)
GRID_MINOR = (228, 228, 231, 255)   # zinc-200
GRID_MAJOR = (212, 212, 216, 255)   # zinc-300
SITE_GREEN = (132, 183, 69, 255)    # NVIDIA 绿
FADE = (255, 255, 255, 0)           # 晕影渐隐


def _px_per_m() -> float:
    return SIZE / (GRID_M * 2.0)


def render() -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    ppm = _px_per_m()
    half = SIZE / 2.0

    # 网格：50m 次 / 250m 主（ImageDraw 不支持亚像素线宽渐变，主网格画两遍加粗）
    step = CELL_M * ppm
    i = 0
    v = 0.0
    while v <= SIZE + 0.5:
        major = (i % 5 == 0)
        d.line([(v, 0), (v, SIZE)], fill=GRID_MAJOR if major else GRID_MINOR,
               width=2 if major else 1)
        d.line([(0, v), (SIZE, v)], fill=GRID_MAJOR if major else GRID_MINOR,
               width=2 if major else 1)
        v += step
        i += 1

    # 站点：中心十字 + 双圆环（传感器位置）
    r1, r2 = 14, 26
    d.ellipse([half - r2, half - r2, half + r2, half + r2], outline=SITE_GREEN, width=3)
    d.ellipse([half - r1, half - r1, half + r1, half + r1], outline=SITE_GREEN, width=2)
    d.line([(half - r2 - 8, half), (half + r2 + 8, half)], fill=SITE_GREEN, width=2)
    d.line([(half, half - r2 - 8), (half, half + r2 + 8)], fill=SITE_GREEN, width=2)

    # 边缘晕影（径向 alpha 渐隐 → 贴图边界融入椭球底色）
    fade_px = 8
    for k in range(fade_px):
        a = int(255 * (k + 1) / (fade_px + 1))
        d.rectangle([k, k, SIZE - 1 - k, SIZE - 1 - k],
                    outline=(255, 255, 255, a), width=1)

    return img


def main() -> None:
    out = Path("cloud/board/static/3d/ground_grid.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    img = render()
    img.save(out, "PNG", optimize=True)
    print(f"written {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
