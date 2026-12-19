"""「パスを開く」のアイコンを描く: path_open.ico (Windows) と mac/app/icon_1024.png (Mac は build_app.sh が icns にする)。Pillow が要る"""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
S = 1024


def draw() -> Image.Image:
    big = S * 2  # 2 倍で描いて縮め、縁をなめらかにする
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    k = big / 1024

    def box(x0, y0, x1, y1, r, fill):
        d.rounded_rectangle([x0 * k, y0 * k, x1 * k, y1 * k], r * k, fill=fill)

    box(100, 100, 924, 924, 185, "#1f6feb")
    box(230, 300, 520, 480, 44, "#ffd257")  # フォルダの耳
    box(230, 360, 794, 740, 48, "#ffd257")
    box(230, 430, 794, 740, 48, "#ffe08a")
    # 「ここを開く」の矢印
    d.line([(400 * k, 650 * k), (590 * k, 520 * k)], fill="#1f4fa8", width=int(54 * k))
    d.polygon([(660 * k, 472 * k), (622 * k, 600 * k), (530 * k, 466 * k)], fill="#1f4fa8")
    d.ellipse([(373 * k, 623 * k), (427 * k, 677 * k)], fill="#1f4fa8")
    return im.resize((S, S), Image.LANCZOS)


def main() -> None:
    im = draw()
    im.save(HERE / "mac/app/icon_1024.png")
    im.crop((80, 80, 944, 944)).resize((256, 256), Image.LANCZOS).save(
        HERE / "path_open.ico", sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])


if __name__ == "__main__":
    main()
