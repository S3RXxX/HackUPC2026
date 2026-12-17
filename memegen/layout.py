"""Find where caption text fits best on an image and draw it there.

Idea
----
Text is easiest to read (and hides the least of the joke) where the picture is
"calm": flat sky, walls, empty panel borders. We measure how busy every part
of the image is (edge strength + local colour variation), then search many
candidate rectangles and pick the one that is

* calm (low mean busyness),
* big enough for the caption to be set at a readable size,
* in a sensible position (first caption towards the top, last towards the
  bottom, like classic memes),
* not overlapping captions that were already placed.

The search runs on a small copy of the image and uses an integral image, so
every rectangle costs O(1) to evaluate. Once a box is chosen the text is
word-wrapped and set at the largest font size that fits it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts", "Anton-Regular.ttf")

ANALYSIS_SIDE = 160  # long side of the copy used for the search
CHAR_W = 0.50  # average glyph width / font size for the Anton font (upper case)
LINE_H = 1.12  # line height / font size


@dataclass
class Placement:
    text: str
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in image pixels
    font_size: int
    lines: list[str]
    busyness: float  # 0 (flat) .. 1 (very busy) inside the box
    fill: tuple[int, int, int]
    stroke: tuple[int, int, int]
    backdrop: bool


# ------------------------------------------------------------------ analysis

def busyness_map(img: Image.Image, side: int = ANALYSIS_SIDE) -> np.ndarray:
    """Return an HxW array in [0, 1]: how visually busy each pixel area is."""
    small = img.convert("RGB")
    small.thumbnail((side, side), Image.Resampling.LANCZOS)
    a = np.asarray(small, dtype=np.float32) / 255.0

    # Edge strength per channel, combined.
    gx = np.zeros_like(a)
    gy = np.zeros_like(a)
    gx[:, 1:] = np.abs(np.diff(a, axis=1))
    gy[1:, :] = np.abs(np.diff(a, axis=0))
    edges = np.sqrt((gx ** 2 + gy ** 2).sum(axis=2))

    # Local colour variation (std in a 5x5 window) catches texture/gradients
    # that single-pixel differences miss.
    lum = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    mean = _box_blur(lum, 2)
    var = np.clip(_box_blur(lum * lum, 2) - mean * mean, 0, None)
    std = np.sqrt(var)

    raw = edges + 1.5 * std
    raw = _box_blur(raw, 2)  # text needs calm *areas*, not calm pixels
    scale = np.percentile(raw, 95) + 1e-6
    return np.clip(raw / scale, 0.0, 1.0)


def _box_blur(x: np.ndarray, r: int) -> np.ndarray:
    ii = _integral(x)
    h, w = x.shape
    ys = np.arange(h)
    xs = np.arange(w)
    y0 = np.clip(ys - r, 0, h)[:, None]
    y1 = np.clip(ys + r + 1, 0, h)[:, None]
    x0 = np.clip(xs - r, 0, w)[None, :]
    x1 = np.clip(xs + r + 1, 0, w)[None, :]
    s = ii[y1, x1] - ii[y0, x1] - ii[y1, x0] + ii[y0, x0]
    return s / ((y1 - y0) * (x1 - x0))


def _integral(x: np.ndarray) -> np.ndarray:
    ii = np.zeros((x.shape[0] + 1, x.shape[1] + 1), dtype=np.float64)
    ii[1:, 1:] = x.cumsum(0).cumsum(1)
    return ii


def heatmap_overlay(img: Image.Image, busy: np.ndarray, placements: list[Placement] | None = None) -> Image.Image:
    """Debug view: red = busy, transparent = calm, with chosen boxes outlined."""
    base = img.convert("RGB")
    heat = Image.fromarray((busy * 255).astype(np.uint8)).resize(base.size, Image.Resampling.BILINEAR)
    red = Image.new("RGB", base.size, (255, 40, 40))
    out = Image.composite(red, base, heat.point(lambda v: int(v * 0.7)))
    if placements:
        d = ImageDraw.Draw(out)
        lw = max(2, base.width // 250)
        for p in placements:
            d.rectangle(p.box, outline=(40, 255, 80), width=lw)
    return out


# ------------------------------------------------------------------ search

def _estimate_font(w: float, h: float, text: str) -> np.ndarray | float:
    """Largest font size (in analysis pixels) at which `text` roughly fits w x h."""
    n = max(len(text), 1)
    longest = max((len(t) for t in text.split()), default=1)
    by_area = np.sqrt(0.80 * w * h / (n * CHAR_W * LINE_H))
    by_word = 0.95 * w / (longest * CHAR_W)
    by_height = 0.9 * h / LINE_H
    return np.minimum(np.minimum(by_area, by_word), by_height)


def find_box(busy: np.ndarray, text: str, index: int = 0, count: int = 1,
             blocked: np.ndarray | None = None) -> tuple[tuple[int, int, int, int], float]:
    """Best box for `text` on the analysis grid. Returns (x0, y0, x1, y1), mean busyness."""
    H, W = busy.shape
    cost_map = busy.astype(np.float64)
    if blocked is not None:
        cost_map = cost_map + blocked * 50.0  # effectively forbidden
    ii = _integral(cost_map)

    ideal_font = min(H, W) / 9.0  # a comfortable meme-caption size
    min_font = min(H, W) / 32.0  # below this it is unreadable

    if count == 1:
        targets = (0.12, 0.88)  # either the top or the bottom is fine
    else:
        t = index / (count - 1)
        targets = (0.12 + 0.76 * t,)

    best = None
    for wf in (1.0, 0.9, 0.75, 0.6, 0.45, 0.33):
        bw = max(4, int(round(W * wf)))
        for hf in (0.12, 0.17, 0.23, 0.30, 0.38, 0.48):
            bh = max(3, int(round(H * hf)))
            if bh > H or bw > W:
                continue
            step_y = max(1, H // 40)
            step_x = max(1, W // 40)
            ys = np.arange(0, H - bh + 1, step_y)
            xs = np.arange(0, W - bw + 1, step_x)
            Y0 = ys[:, None]
            X0 = xs[None, :]
            s = ii[Y0 + bh, X0 + bw] - ii[Y0, X0 + bw] - ii[Y0 + bh, X0] + ii[Y0, X0]
            mean_busy = s / (bw * bh)

            font = float(_estimate_font(bw, bh, text))
            if font < min_font:
                continue
            size_penalty = 1.0 - min(font, ideal_font) / ideal_font
            # Slightly prefer not to waste space: oversized boxes cover the image.
            area_penalty = 0.15 * (bw * bh) / (W * H)

            cy = (Y0 + bh / 2.0) / H
            pos_penalty = np.min(np.stack([np.abs(cy - t) for t in targets]), axis=0)
            # Captions read better when centred horizontally (unless it is much calmer elsewhere).
            cx = (X0 + bw / 2.0) / W
            center_penalty = np.abs(cx - 0.5)

            score = (1.6 * mean_busy + 1.0 * size_penalty + area_penalty
                     + 0.55 * pos_penalty + 0.15 * center_penalty)
            k = np.unravel_index(np.argmin(score), score.shape)
            val = float(score[k])
            if best is None or val < best[0]:
                y0 = int(ys[k[0]])
                x0 = int(xs[k[1]])
                best = (val, (x0, y0, x0 + bw, y0 + bh), float(mean_busy[k]))

    if best is None:  # very long text on a tiny image: use the full width at the top/bottom
        y0 = 0 if (count == 1 or index == 0) else int(H * 0.6)
        return (0, y0, W, min(H, y0 + int(H * 0.4))), 1.0
    return best[1], min(best[2], 1.0)


# ------------------------------------------------------------------ text fitting

def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        cur = ""
        for word in paragraph.split():
            trial = f"{cur} {word}".strip()
            if font.getlength(trial) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
    return lines or [""]


def fit_text(text: str, box_w: int, box_h: int, font_path: str = FONT_PATH,
             max_size: int | None = None) -> tuple[int, list[str]]:
    """Largest font size (binary search) whose wrapped text fits in box_w x box_h."""
    lo, hi = 8, max_size or max(8, box_h)
    best = (lo, _wrap(text, ImageFont.truetype(font_path, lo), box_w))
    while lo <= hi:
        mid = (lo + hi) // 2
        font = ImageFont.truetype(font_path, mid)
        lines = _wrap(text, font, box_w)
        widest = max(font.getlength(line) for line in lines)
        height = len(lines) * mid * LINE_H
        if widest <= box_w and height <= box_h:
            best = (mid, lines)
            lo = mid + 1
        else:
            hi = mid - 1
    size, lines = best
    return size, _balance(text, ImageFont.truetype(font_path, size), box_w, len(lines))


def _balance(text: str, font: ImageFont.FreeTypeFont, box_w: int, n_lines: int) -> list[str]:
    """Narrow the wrap width as long as the line count stays the same, so lines
    come out evenly long (no lonely last word)."""
    lines = _wrap(text, font, box_w)
    if n_lines < 2:
        return lines
    lo, hi = 1.0, float(box_w)
    while hi - lo > 2:
        mid = (lo + hi) / 2
        if len(_wrap(text, font, mid)) <= n_lines and all(font.getlength(w) <= mid for w in text.split()):
            hi = mid
        else:
            lo = mid
    return _wrap(text, font, hi)


# ------------------------------------------------------------------ main API

def place_captions(img: Image.Image, texts: list[str], uppercase: bool = True,
                   busy: np.ndarray | None = None) -> list[Placement]:
    texts = [t.strip() for t in texts if t and t.strip()]
    if not texts:
        return []
    if uppercase:
        texts = [t.upper() for t in texts]
    if busy is None:
        busy = busyness_map(img)
    H, W = busy.shape
    sx = img.width / W
    sy = img.height / H
    blocked = np.zeros_like(busy)
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)

    placements = []
    for i, text in enumerate(texts):
        (x0, y0, x1, y1), mean_busy = find_box(busy, text, i, len(texts), blocked)
        blocked[y0:y1, x0:x1] = 1.0

        # Scale to full resolution, with a small inner margin.
        bx0, by0 = int(x0 * sx), int(y0 * sy)
        bx1, by1 = int(x1 * sx), int(y1 * sy)
        pad = int(0.03 * min(bx1 - bx0, by1 - by0)) + 2
        bx0, by0, bx1, by1 = bx0 + pad, by0 + pad, bx1 - pad, by1 - pad
        max_size = int(min(img.width, img.height) / 6)
        size, lines = fit_text(text, bx1 - bx0, by1 - by0, max_size=max_size)

        # Colour: classic white-on-black-outline, inverted on very bright areas.
        region = rgb[by0:by1, bx0:bx1]
        lum = float((region @ np.array([0.299, 0.587, 0.114])).mean() / 255.0) if region.size else 0.5
        if lum > 0.78:
            fill, stroke = (0, 0, 0), (255, 255, 255)
        else:
            fill, stroke = (255, 255, 255), (0, 0, 0)
        placements.append(Placement(text, (bx0, by0, bx1, by1), size, lines, mean_busy,
                                    fill, stroke, backdrop=mean_busy > 0.45))
    return placements


def draw_placements(img: Image.Image, placements: list[Placement], font_path: str = FONT_PATH,
                    backdrop: str = "auto") -> Image.Image:
    """Render captions. backdrop: 'auto' (only on busy areas), 'always' or 'never'."""
    out = img.convert("RGBA")
    overlay = Image.new("RGBA", out.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    text_layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    td = ImageDraw.Draw(text_layer)

    for p in placements:
        font = ImageFont.truetype(font_path, p.font_size)
        line_h = p.font_size * LINE_H
        x0, y0, x1, y1 = p.box
        total_h = line_h * len(p.lines)
        top = y0 + (y1 - y0 - total_h) / 2
        stroke_w = max(1, round(p.font_size / 14))

        widths = [font.getlength(line) for line in p.lines]
        want_backdrop = backdrop == "always" or (backdrop == "auto" and p.backdrop)
        if want_backdrop:
            m = p.font_size * 0.25
            bx0 = (x0 + x1) / 2 - max(widths) / 2 - m
            bx1 = (x0 + x1) / 2 + max(widths) / 2 + m
            shade = (255, 255, 255, 150) if p.fill == (0, 0, 0) else (0, 0, 0, 140)
            od.rounded_rectangle((bx0, top - m * 0.6, bx1, top + total_h + m * 0.4),
                                 radius=int(m), fill=shade)

        for k, line in enumerate(p.lines):
            x = (x0 + x1) / 2 - widths[k] / 2
            y = top + k * line_h
            td.text((x, y), line, font=font, fill=p.fill + (255,),
                    stroke_width=stroke_w, stroke_fill=p.stroke + (255,))

    out = Image.alpha_composite(out, overlay)
    out = Image.alpha_composite(out, text_layer)
    return out.convert("RGB")


def render_meme(img: Image.Image, texts: list[str], uppercase: bool = True, backdrop: str = "auto",
                max_side: int = 1400) -> tuple[Image.Image, list[Placement], np.ndarray]:
    """Convenience: downscale, place and draw. Returns (meme, placements, busyness map)."""
    img = img.convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    busy = busyness_map(img)
    placements = place_captions(img, texts, uppercase=uppercase, busy=busy)
    return draw_placements(img, placements, backdrop=backdrop), placements, busy
