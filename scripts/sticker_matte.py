"""Preserve real alpha. Key only a verified flat green or magenta screen."""
from statistics import median

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps


def corners(image):
    w, h = image.size
    return [image.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]


def load_static(source):
    with Image.open(source) as raw:
        if getattr(raw, "n_frames", 1) != 1:
            raise ValueError(f"{source}: 请提供单帧静态图")
        return ImageOps.exif_transpose(raw).convert("RGBA")


def check_alpha(image):
    alpha = image.getchannel("A")
    if not alpha.getbbox() or any(corners(alpha)):
        raise ValueError("主体为空或四角未完全透明，请检查留白及透明度")
    return image


def edge_connected(mask):
    """4-way flood from all edges together, protecting enclosed details."""
    padded = ImageOps.expand(mask, border=1, fill=255)
    try:
        import cv2
        import numpy as np
    except ImportError:
        ImageDraw.floodfill(padded, (0, 0), 127)
    else:
        data = np.array(padded)
        cv2.floodFill(data, None, (0, 0), 127, flags=4)
        padded = Image.fromarray(data)
    return padded.crop((1, 1, mask.width + 1, mask.height + 1)).point(
        lambda value: 255 if value == 127 else 0
    )


def remove_key(image, *, enclosed=False, expected="auto", contract=0):
    image = image.convert("RGBA")
    alpha = image.getchannel("A")
    if alpha.getextrema()[0] < 255:
        # Some native cutouts carry 1–3/255 noise across the clear backdrop.
        if 0 < max(corners(alpha)) <= 3:
            noise = edge_connected(alpha.point(lambda value: 255 if value <= 3 else 0))
            image.putalpha(ImageChops.subtract(alpha, noise))
        return check_alpha(image)
    rgb = image.convert("RGB")
    samples = corners(rgb)
    key = tuple(int(median(channel)) for channel in zip(*samples))
    r, g, b = key
    green = g - max(r, b) >= 110
    magenta = min(r, b) - g >= 110
    if not (green or magenta) or any(max(abs(a - b) for a, b in zip(p, key)) > 32 for p in samples):
        raise ValueError("需要真实透明图或四角一致的纯绿/品红底图，请先分离复杂背景")
    if expected not in ("auto", "green" if green else "magenta"):
        raise ValueError("指定的键色与原图不匹配")
    dr, dg, db = ImageChops.difference(rgb, Image.new("RGB", rgb.size, key)).split()
    distance = ImageChops.lighter(ImageChops.lighter(dr, dg), db)
    flat = distance.point(lambda d: 255 if d <= 32 else 0)
    w, h = flat.size
    border = ((0, 0, w, 1), (0, h - 1, w, h), (0, 0, 1, h), (w - 1, 0, w, h))
    if sum(flat.crop(box).histogram()[255] for box in border) < .95 * (2*w + 2*h):
        raise ValueError("四边不够均匀或主体触边，请检查原图")
    background = flat if enclosed else edge_connected(flat)
    # Soften only the narrow transition next to the recovered screen.
    near = background.filter(ImageFilter.MaxFilter(5))
    matte = distance.point(lambda d: max(0, min(255, round((d - 32) * 255 / 100))))
    alpha = Image.composite(matte, Image.new("L", rgb.size, 255), near)
    # A thin outline can enclose key-colored eyes/props within the transition band.
    if not enclosed:
        alpha = ImageChops.lighter(alpha, ImageChops.subtract(flat, background))
    red, green_channel, blue = rgb.split()
    if green:
        despilled = (red, ImageChops.darker(green_channel, ImageChops.lighter(red, blue)), blue)
    else:
        spill = ImageChops.subtract(ImageChops.darker(red, blue), green_channel)
        despilled = (ImageChops.subtract(red, spill), green_channel, ImageChops.subtract(blue, spill))
    edge = ImageChops.multiply(near, alpha.point(lambda a: 255 if 0 < a < 255 else 0))
    result = Image.composite(Image.merge("RGB", despilled), rgb, edge).convert("RGBA")
    if contract:
        alpha = alpha.filter(ImageFilter.MinFilter(2 * contract + 1))
    result.putalpha(alpha)
    return check_alpha(result)


def fit_canvas(image, size, pixel_art=False):
    scale = min(size / image.width, size / image.height)
    target = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    filters = getattr(Image, "Resampling", Image)
    resized = image.resize(target, filters.NEAREST if pixel_art else filters.LANCZOS)
    canvas = Image.new("RGBA", (size, size))
    canvas.alpha_composite(resized, ((size - target[0]) // 2, (size - target[1]) // 2))
    return check_alpha(canvas)
