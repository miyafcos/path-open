"""「パスを開く」のアイコン (青地に、開いたフォルダ 1 つ) を描く: path_open.ico・path_open_icon.png (Windows) と mac/app/icon_1024.png (Mac は build_app.sh が icns にする)。Pillow が要る"""
import math
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
BIG = 4096  # 大きく描いて縮め、縁をなめらかにする
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
BLUE, BACK, FRONT = "#1f6feb", "#f0a818", "#ffd95e"
# 1000 x 1000 の中の座標。mac/app/PathOpen.swift の menuIcon() も同じ図形を使う
BACK_SHAPE = [(190, 250), (420, 250), (490, 330), (770, 330), (770, 740), (190, 740)]
FRONT_SHAPE = [(300, 450), (880, 450), (770, 745), (185, 745)]


def draw(tile: float, folder: float, corner: float = 0.215) -> Image.Image:
    """tile: 青地の幅 (全体を 1 とする)。folder: フォルダの倍率。"""
    im = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    a = BIG * (1 - tile) / 2
    d.rounded_rectangle([a, a, BIG - a, BIG - a], BIG * tile * corner, fill=BLUE)
    k = BIG / 1000 * folder
    for shape, fill in ((BACK_SHAPE, BACK), (FRONT_SHAPE, FRONT)):
        pts = [(BIG / 2 + (x - 532) * k, BIG / 2 + (y - 497) * k) for x, y in shape]
        r = 28 * k
        d.polygon(pts, fill=fill)
        for (x, y), (x2, y2) in zip(pts, pts[1:] + pts[:1]):  # 辺を r だけ太らせ、角を丸める
            n = r / math.hypot(x2 - x, y2 - y)
            nx, ny = (y - y2) * n, (x2 - x) * n
            d.polygon([(x + nx, y + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x - nx, y - ny)], fill=fill)
            d.ellipse([x - r, y - r, x + r, y + r], fill=fill)
    return im


def main() -> None:
    draw(0.805, 0.80).resize((1024, 1024), Image.LANCZOS).save(HERE / "mac/app/icon_1024.png")  # Mac は周りに余白を取る決まり
    icons = []
    for n in SIZES:  # 小さいほどフォルダを大きくする (16 は右下の常駐アイコン)
        im = draw(1.0, 1.16, 0.18) if n <= 24 else draw(0.98, 1.08) if n <= 48 else draw(0.96, 0.98)
        icons.append(im.resize((n, n), Image.LANCZOS))
    icons[SIZES.index(32)].save(HERE / "path_open_icon.png")  # 設定画面の案内に出す絵
    icons[-1].save(HERE / "path_open.ico", sizes=[(n, n) for n in SIZES], append_images=icons[:-1])


if __name__ == "__main__":
    main()
