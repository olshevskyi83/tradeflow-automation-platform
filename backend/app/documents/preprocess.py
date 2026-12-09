"""Configurable, non-destructive image preprocessing for scanned pages."""

import io
from dataclasses import dataclass, field

from PIL import Image, ImageChops, ImageFilter, ImageOps

TARGET_LONG_SIDE = 2200
MIN_LONG_SIDE = 1200
MAX_SKEW_DEGREES = 8.0


@dataclass
class PreprocessConfig:
    grayscale: bool = True
    autocontrast: bool = True
    threshold: int | None = None
    denoise: bool = False
    deskew: bool = True
    normalize_resolution: bool = True
    trim_border: bool = False
    steps: list[str] = field(default_factory=list)


def estimate_skew_degrees(image: Image.Image, limit: float = MAX_SKEW_DEGREES) -> float:
    """Estimate skew with a projection-profile search on a downscaled binary image."""
    grey = image.convert("L")
    scale = min(1.0, 500 / max(grey.width, grey.height, 1))
    if scale < 1.0:
        grey = grey.resize((max(1, int(grey.width * scale)), max(1, int(grey.height * scale))))
    binary = grey.point(lambda value: 0 if value < 170 else 255)
    best_angle = 0.0
    best_score = -1.0
    steps = int(limit * 2) + 1
    for index in range(steps):
        angle = -limit + index
        rotated = binary.rotate(angle, resample=Image.BILINEAR, expand=False, fillcolor=255)
        profile = ImageOps.invert(rotated).resize((1, rotated.height), Image.BOX)
        score = sum(value * value for value in profile.getdata())
        if score > best_score:
            best_score = score
            best_angle = angle
    return round(best_angle, 2)


def preprocess_image(data: bytes, config: PreprocessConfig | None = None) -> tuple[bytes, dict]:
    """Apply the configured steps and return PNG bytes plus an applied-step record."""
    config = config or PreprocessConfig()
    applied: list[str] = []
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGB")
        if config.grayscale:
            image = image.convert("L")
            applied.append("grayscale")
        if config.trim_border:
            background = Image.new(image.mode, image.size, 255)
            bounds = ImageChops.difference(image, background).getbbox()
            if bounds and bounds != (0, 0, image.width, image.height):
                image = image.crop(bounds)
                applied.append("trim_border")
        if config.normalize_resolution:
            long_side = max(image.width, image.height)
            if long_side > TARGET_LONG_SIDE:
                factor = TARGET_LONG_SIDE / long_side
                image = image.resize(
                    (max(1, int(image.width * factor)), max(1, int(image.height * factor)))
                )
                applied.append("downscale")
            elif long_side < MIN_LONG_SIDE:
                factor = MIN_LONG_SIDE / long_side
                image = image.resize(
                    (max(1, int(image.width * factor)), max(1, int(image.height * factor)))
                )
                applied.append("upscale")
        if config.deskew:
            angle = estimate_skew_degrees(image)
            if abs(angle) >= 0.5:
                image = image.rotate(
                    angle, expand=False, fillcolor=255 if image.mode == "L" else "white"
                )
                applied.append(f"deskew:{angle}")
        if config.autocontrast:
            image = ImageOps.autocontrast(image, cutoff=1)
            applied.append("autocontrast")
        if config.denoise:
            image = image.filter(ImageFilter.MedianFilter(size=3))
            applied.append("median_denoise")
        if config.threshold is not None:
            image = image.point(lambda value: 255 if value > config.threshold else 0)
            applied.append(f"threshold:{config.threshold}")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue(), {"steps": applied, "width": image.width, "height": image.height}
