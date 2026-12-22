"""Generate the metriccontract mark and platform icon assets."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]

BACKGROUND_TOP = (12, 31, 51, 255)
BACKGROUND_BOTTOM = (17, 77, 94, 255)
BAR_COLORS = [
    (96, 165, 250, 255),
    (45, 212, 191, 255),
    (251, 191, 36, 255),
]
CHECK_COLOR = (255, 255, 255, 255)


def _rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((16, 16, size - 16, size - 16), radius=radius, fill=255)
    return mask


def render_mark(size: int) -> Image.Image:
    scale = size / 512

    background = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = Image.new("RGBA", (size, size), BACKGROUND_TOP)
    gradient_draw = ImageDraw.Draw(gradient)
    for y in range(size):
        ratio = y / max(size - 1, 1)
        color = tuple(
            round(BACKGROUND_TOP[index] * (1 - ratio) + BACKGROUND_BOTTOM[index] * ratio)
            for index in range(4)
        )
        gradient_draw.line((0, y, size, y), fill=color)
    background.paste(gradient, (0, 0), _rounded_mask(size, round(108 * scale)))

    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse(
        (
            round(250 * scale),
            round(-70 * scale),
            round(610 * scale),
            round(290 * scale),
        ),
        fill=(45, 212, 191, 35),
    )
    background.alpha_composite(
        Image.composite(
            glow, Image.new("RGBA", (size, size)), _rounded_mask(size, round(108 * scale))
        )
    )

    draw = ImageDraw.Draw(background)
    bar_specs = [
        (104, 286, 56, 128),
        (228, 222, 56, 192),
        (352, 148, 56, 266),
    ]
    for (x, y, width, height), color in zip(bar_specs, BAR_COLORS, strict=True):
        draw.rounded_rectangle(
            (
                round(x * scale),
                round(y * scale),
                round((x + width) * scale),
                round((y + height) * scale),
            ),
            radius=round(18 * scale),
            fill=color,
        )

    check_points = [
        (round(96 * scale), round(136 * scale)),
        (round(205 * scale), round(238 * scale)),
        (round(402 * scale), round(82 * scale)),
    ]
    draw.line(
        check_points,
        fill=(0, 0, 0, 55),
        width=round(34 * scale),
        joint="curve",
    )
    draw.line(
        check_points,
        fill=CHECK_COLOR,
        width=round(24 * scale),
        joint="curve",
    )
    for point in (check_points[0], check_points[-1]):
        radius = round(12 * scale)
        draw.ellipse(
            (point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius),
            fill=CHECK_COLOR,
        )
    return background


def main() -> None:
    asset_dir = ROOT / "assets"
    package_asset_dir = ROOT / "src" / "metriccontract" / "assets"
    packaging_dir = ROOT / "packaging"
    for directory in (asset_dir, package_asset_dir, packaging_dir):
        directory.mkdir(parents=True, exist_ok=True)

    mark = render_mark(512)
    mark.save(asset_dir / "logo.png", optimize=True)
    mark.resize((256, 256), Image.Resampling.LANCZOS).save(
        package_asset_dir / "metriccontract.png",
        optimize=True,
    )

    icon_sizes = [(size, size) for size in (16, 24, 32, 48, 64, 128, 256)]
    mark.save(package_asset_dir / "metriccontract.ico", format="ICO", sizes=icon_sizes)
    mark.save(packaging_dir / "metriccontract.ico", format="ICO", sizes=icon_sizes)
    mark.save(packaging_dir / "metriccontract.icns", format="ICNS")


if __name__ == "__main__":
    main()
