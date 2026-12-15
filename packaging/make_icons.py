"""Dessine l'icône de l'application (coche blanche sur carré bleu) en PNG, ICO et ICNS."""

from pathlib import Path

from PIL import Image, ImageDraw

BLUE = (11, 92, 173, 255)


def draw(size: int) -> Image.Image:
    scale = 4  # dessin agrandi puis réduit, pour des bords lisses
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, big - 1, big - 1), radius=int(big * 0.22), fill=BLUE)
    w = max(1, int(big * 0.1))
    points = [(big * 0.28, big * 0.52), (big * 0.43, big * 0.67), (big * 0.73, big * 0.35)]
    d.line(points, fill="white", width=w, joint="curve")
    for x, y in (points[0], points[-1]):
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill="white")
    return img.resize((size, size), Image.LANCZOS)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    base = draw(1024)
    base.resize((256, 256), Image.LANCZOS).save(out / "veritexte.png")
    base.save(out / "veritexte.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    base.save(out / "veritexte.icns")


if __name__ == "__main__":
    main(Path(__file__).parent / "build-icons")
