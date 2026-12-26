"""Synthetic gas meter photos for tests."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFilter, ImageFont

COUNTER = (300, 380, 640, 110)  # x, y, w, h of the drum window on the base canvas
SERIAL = (330, 250, 420, 60)
SIZE = (1200, 900)


def meter_photo(
    digits: str,
    serial: str = "SN 4821 7735",
    dx: int = 0,
    dy: int = 0,
    scale: float = 1.0,
    angle: float = 0.0,
    brightness: int = 0,
    n_int: int = 5,
    model: str = "G4",
) -> Image.Image:
    """A meter face: grey body, black drums (last ones red), printed serial."""
    img = Image.new("RGB", SIZE, (170 + brightness, 170 + brightness, 165 + brightness))
    draw = ImageDraw.Draw(img)
    if model == "BK":
        # Another meter model: dark body, counter higher and narrower, other font size.
        return _other_model(img, draw, digits, serial, n_int, dx, dy)
    draw.rounded_rectangle((150, 150, 1050, 750), 40, fill=(215, 215, 210), outline=(60, 60, 60), width=6)
    font = ImageFont.load_default(size=78)
    small = ImageFont.load_default(size=44)
    x, y, w, h = COUNTER
    cw = w / len(digits)
    for i, ch in enumerate(digits):
        red = i >= n_int
        cx0 = x + i * cw
        draw.rectangle((cx0 + 3, y, cx0 + cw - 3, y + h), fill=(150, 20, 20) if red else (20, 20, 20))
        draw.text((cx0 + cw / 2, y + h / 2), ch, font=font, fill="white", anchor="mm")
    sx, sy, _, _ = SERIAL
    draw.text((sx, sy), serial, font=small, fill=(20, 20, 20))
    draw.text((330, 560), "G4  Qmax 6 m3/h", font=small, fill=(40, 40, 40))
    img = img.filter(ImageFilter.GaussianBlur(1.2))
    # Camera moved: scale, rotate about the centre, then shift.
    if scale != 1.0:
        big = img.resize((round(SIZE[0] * scale), round(SIZE[1] * scale)), Image.Resampling.BICUBIC)
        canvas = Image.new("RGB", SIZE, (170, 170, 165))
        canvas.paste(big, ((SIZE[0] - big.width) // 2, (SIZE[1] - big.height) // 2))
        img = canvas
    if angle:
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=(170, 170, 165))
    if dx or dy:
        img = img.transform(SIZE, Image.Transform.AFFINE, (1, 0, -dx, 0, 1, -dy), fillcolor=(170, 170, 165))
    return img


def as_jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def region(box: tuple[int, int, int, int], pad: int = 0) -> dict[str, float]:
    """Calibration region (fractions) for a box on the base canvas."""
    x, y, w, h = box
    return {"x": (x - pad) / SIZE[0], "y": (y - pad) / SIZE[1], "w": (w + 2 * pad) / SIZE[0], "h": (h + 2 * pad) / SIZE[1]}


OTHER_COUNTER = (420, 200, 440, 80)


def _other_model(img, draw, digits, serial, n_int, dx, dy):
    draw.rectangle((250, 100, 950, 800), fill=(60, 70, 90))
    draw.ellipse((350, 450, 850, 780), fill=(230, 230, 230))
    font = ImageFont.load_default(size=56)
    x, y, w, h = OTHER_COUNTER
    cw = w / len(digits)
    for i, ch in enumerate(digits):
        cx0 = x + i * cw
        draw.rectangle((cx0 + 2, y, cx0 + cw - 2, y + h), fill=(240, 240, 240) if i < n_int else (200, 40, 40))
        draw.text((cx0 + cw / 2, y + h / 2), ch, font=font, fill="black", anchor="mm")
    draw.text((440, 320), serial, font=ImageFont.load_default(size=36), fill="white")
    img = img.filter(ImageFilter.GaussianBlur(1.0))
    if dx or dy:
        img = img.transform(SIZE, Image.Transform.AFFINE, (1, 0, -dx, 0, 1, -dy), fillcolor=(170, 170, 165))
    return img
