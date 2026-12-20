"""Measured, conservative correction of individual photographs and Reels shots."""
from __future__ import annotations
from PIL import ImageEnhance, ImageStat


def _bound(value, low, high):
    return max(low, min(high, value))


def _percentile(histogram, fraction):
    target = max(1, sum(histogram) * fraction)
    count = 0
    for level, frequency in enumerate(histogram):
        count += frequency
        if count >= target:
            return level / 255
    return 1.0


def color_stats(image):
    sample = image.convert("RGB")
    sample.thumbnail((480, 480))
    luma = sample.convert("L")
    histogram = luma.histogram()
    # Near-black and near-white pixels have unstable hue; do not let them
    # determine saturation correction.
    hsv = sample.convert("HSV")
    pixels = hsv.get_flattened_data() if hasattr(hsv, "get_flattened_data") else hsv.getdata()
    saturation = [s / 255 for _, s, v in pixels if 18 < v < 247]
    return {
        "mean": ImageStat.Stat(luma).mean[0] / 255,
        "shadow": _percentile(histogram, .02),
        "highlight": _percentile(histogram, .98),
        "saturation": sum(saturation) / len(saturation) if saturation else 0.0,
    }


def adaptive_grade(stats, hint=None, *, previous=None):
    """Contrast, saturation, additive brightness (FFmpeg units).

    Presets are bounded suggestions, never a fixed filter. Preserve a foggy,
    nocturnal or already-muted source. Match nearby shots only gently.
    """
    mean, low, high, richness = (stats[k] for k in ("mean", "shadow", "highlight", "saturation"))
    contrast = 1 - .04 * _bound((high - low - .48) / .45, 0, 1)
    richness_weight = _bound((richness - .24) / .44, 0, 1)
    saturation = 1 - .075 * richness_weight
    if hint is not None:
        saturation -= .035 * richness_weight * _bound((1 - hint[1]) / .12, 0, 1)
    shift = -.009 * _bound((high - .93) / .07, 0, 1) if mean > .40 else 0.0
    if previous is not None and .18 < previous < .82 and .18 < mean < .82:
        delta = previous - mean
        if abs(delta) <= .18:
            shift += _bound(delta * .06, -.012, .012)
    # Do not introduce clipping into naturally bright or dark footage.
    if high >= .95:
        shift = min(shift, 0)
    if low <= .06:
        shift = max(shift, 0)
    return tuple(round(v, 4) for v in (contrast, saturation, _bound(shift, -.015, .015)))


def grade_photo(image, hint=None):
    stats = color_stats(image)
    contrast, saturation, shift = adaptive_grade(stats, hint)
    result = ImageEnhance.Contrast(image).enhance(contrast)
    result = ImageEnhance.Color(result).enhance(saturation)
    brightness = 1 + shift
    result = ImageEnhance.Brightness(result).enhance(brightness)
    return result, {
        "policy": "adaptive-v1",
        "source": {k: round(v, 4) for k, v in stats.items()},
        "contrast": contrast, "saturation": saturation,
        "brightness_factor": round(brightness, 4),
    }
