#!/usr/bin/env python3
"""
Seedream 微信表情包全套物料编排脚本。

职责：
1. 读取有序提示词
2. 调用 byted-ark-seedream-skill 生成无水印原图
3. 重命名并平铺到 ./原始目录/
4. 生成 240×240 主表情、5 张配套图、文案和 zip
"""

from __future__ import annotations

import argparse
from tempfile import TemporaryDirectory
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageChops
    from sticker_matte import load_static, edge_connected, remove_key, check_alpha
except ImportError:  # pragma: no cover
    print("ERROR: 需要 Pillow：python3 -m pip install pillow", file=sys.stderr)
    sys.exit(1)


SEEDREAM_SCRIPT = Path(os.environ.get(
    "SEEDREAM_SCRIPT", Path.home() / ".claude/skills/byted-ark-seedream-skill/scripts/generate.js"
)).expanduser().resolve()


@dataclass
class StickerPrompt:
    id: str
    title: str
    prompt: str
    text: str


@dataclass
class PackConfig:
    project_dir: Path
    prompt_file: Path
    theme: str
    album_name: str
    intro: str
    tip: str
    thanks: str
    size: str
    response_format: str
    optimize: bool
    skip_generate: bool
    transparent_mode: str
    raw_dir: Path
    art_dir: Path | None
    pixel_art: bool


# -----------------------------
# Text / path helpers
# -----------------------------

def safe_filename(text: str, max_len: int = 32) -> str:
    text = re.sub(r"[\\/:*?\"<>|\s]+", "_", text.strip())
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:max_len] or "untitled"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


# -----------------------------
# Prompt loading
# -----------------------------

def normalize_prompt_item(item: dict[str, Any], index: int) -> StickerPrompt:
    sid = str(item.get("id") or item.get("编号") or f"{index + 1:02d}").zfill(2)
    title = str(item.get("title") or item.get("name") or item.get("标题") or item.get("画面文字") or f"表情{sid}").strip()
    prompt = str(item.get("prompt") or item.get("提示词") or item.get("画面提示词") or "").strip()
    if not prompt:
        raise ValueError(f"第 {index + 1} 条缺少 prompt/提示词")
    text = str(item.get("text") or item.get("文字") or item.get("祝福文字") or title).strip()
    return StickerPrompt(sid, title, prompt, text)


def parse_markdown_prompts(text: str) -> list[StickerPrompt]:
    blocks = re.split(r"\n(?=\s*\d{1,2}\s*[｜|.、-])", text.strip())
    prompts: list[StickerPrompt] = []
    for idx, block in enumerate(blocks):
        if not block.strip():
            continue
        title_match = re.search(r"^\s*(\d{1,2})\s*[｜|.、-]\s*([^\n]+)", block)
        sid = title_match.group(1).zfill(2) if title_match else f"{idx + 1:02d}"
        title = title_match.group(2).strip() if title_match else f"表情{sid}"
        prompt_match = re.search(r"(?:提示词|画面提示词)[:：]\s*([\s\S]+)$", block)
        prompt = prompt_match.group(1).strip() if prompt_match else block.strip()
        prompt = re.sub(r"^```(?:\w+)?|```$", "", prompt).strip()
        prompts.append(StickerPrompt(sid, title, prompt, title))
    return prompts


def load_prompts(path: Path) -> list[StickerPrompt]:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("stickers") or data.get("prompts") or data.get("items")
        if not isinstance(data, list):
            raise ValueError("JSON 提示词文件应是数组，或包含 stickers/prompts/items 数组")
        if any(not isinstance(item, dict) for item in data):
            raise ValueError("每项应为包含标题和提示词的对象")
        return [normalize_prompt_item(item, i) for i, item in enumerate(data)]
    return parse_markdown_prompts(text)


# -----------------------------
# Seedream generation
# -----------------------------

def extract_json(stdout: str) -> dict[str, Any]:
    stdout = stdout.strip()
    if not stdout:
        raise ValueError("Seedream 未返回 JSON")
    start = stdout.find("{")
    end = stdout.rfind("}")
    if start < 0 or end < start:
        raise ValueError("无法解析 Seedream 输出，请检查生成状态，勿自动重试")
    return json.loads(stdout[start:end + 1])


def run_seedream(prompt: str, cfg: PackConfig) -> Path:
    cmd = [
        "node",
        str(SEEDREAM_SCRIPT),
        "--prompt", prompt,
        "--size", cfg.size,
        "--mode", "text-to-image",
        "--watermark", "false",
        "--optimize", "true" if cfg.optimize else "false",
        "--response_format", cfg.response_format,
    ]
    proc = subprocess.run(
        cmd,
        cwd=cfg.project_dir,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Seedream 调用失败，退出码 {proc.returncode}，请核对生成状态")
    result = extract_json(proc.stdout)
    images = result.get("images") or []
    for img in images:
        local_path = img.get("local_path")
        if img.get("download_success") and local_path:
            return cfg.project_dir / local_path
    raise RuntimeError("Seedream 没有下载成功的图片")


def originals(prompts, cfg):
    if not prompts or len({p.id for p in prompts}) != len(prompts):
        raise ValueError("提示词为空或存在重复编号")
    if any(not re.fullmatch(r"[0-9]{2,}", p.id) or not p.prompt.strip() or
           not p.title or len(p.title.splitlines()) != 1 for p in prompts):
        raise ValueError("请检查数字编号、单行标题及提示词")
    return [cfg.raw_dir / f"{item.id}_{safe_filename(item.title)}.png" for item in prompts]


def generate_originals(prompts, cfg, paths):
    if cfg.skip_generate:
        missing = [p.name for p in paths if not p.is_file()]
        if missing:
            raise ValueError("缺少原图 " + ", ".join(missing))
        return
    if all(p.is_file() for p in paths):
        return
    if not SEEDREAM_SCRIPT.is_file() or not shutil.which("node"):
        raise FileNotFoundError("缺少 Node 或 Seedream generate.js，请核对 SEEDREAM_SCRIPT")
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    for item, dest in zip(prompts, paths):
        if dest.exists():
            print(f"复用 {dest.name}")
            continue
        print(f"生成 {dest.name}")
        src = run_seedream(item.prompt, cfg)
        image = load_static(src)
        if src.resolve() != dest.resolve():
            with dest.open("xb") as handle:
                image.save(handle, "PNG")


def center_crop(img: Image.Image, ratio: float = 1.0) -> Image.Image:
    w, h = img.size
    cur = w / h
    if cur > ratio:
        nw = int(h * ratio)
        left = (w - nw) // 2
        return img.crop((left, 0, left + nw, h))
    if cur < ratio:
        nh = int(w / ratio)
        top = (h - nh) // 2
        return img.crop((0, top, w, top + nh))
    return img


def detect_bg(img: Image.Image) -> tuple[int, int, int]:
    rgb = img.convert("RGB")
    w, h = rgb.size
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    vals = [rgb.getpixel(p) for p in pts]
    return tuple(sorted(channel)[len(channel) // 2] for channel in zip(*vals))


def remove_edge_connected_bg(img):
    # Sample the actual perimeter only. Interior corner samples can hit the subject.
    rgb = img.convert("RGB")
    w, h = rgb.size
    strips = [(0, 0, w, 1), (0, h-1, w, h), (0, 0, 1, h), (w-1, 0, w, h)]
    swatches = Image.new("RGB", (2*w + 2*h, 1))
    offset = 0
    for rect in strips:
        edge = rgb.crop(rect)
        if edge.height > 1:
            edge = edge.transpose(Image.Transpose.ROTATE_90)
        swatches.paste(edge, (offset, 0))
        offset += edge.width
    colors = swatches.quantize(colors=8).convert("RGB").getcolors()
    if any(hi - lo > 85 for lo, hi in swatches.getextrema()):
        raise ValueError("画布四边颜色不一致，请检查触边主体或先分离复杂背景")
    mask = Image.new("L", rgb.size)
    for _, color in colors:
        dr, dg, db = ImageChops.difference(rgb, Image.new("RGB", rgb.size, color)).split()
        distance = ImageChops.lighter(dr, ImageChops.lighter(dg, db))
        mask = ImageChops.lighter(mask, distance.point(lambda x: 255 if x < 32 else 0))
    out = img.copy()
    out.putalpha(ImageChops.invert(edge_connected(mask)))
    return check_alpha(out)


def process_main_stickers(raw_paths: Iterable[Path], cfg: PackConfig) -> list[Path]:
    out_dir = ensure_dir(cfg.project_dir / "主表情240")
    outputs: list[Path] = []
    for src in raw_paths:
        img = load_static(src)
        opaque = img.getchannel("A").getextrema()[0] == 255
        resample = Image.Resampling.NEAREST if cfg.pixel_art else Image.Resampling.LANCZOS
        if cfg.transparent_mode == "keep" and opaque:
            img = center_crop(img, 1.0)
        elif opaque:
            r, g, b = detect_bg(img)
            if max(g - max(r, b), min(r, b) - g) >= 110:
                img = remove_key(img)
            elif cfg.transparent_mode == "remove" or min(r, g, b) > 220:
                img.thumbnail((960, 960), resample)
                img = remove_edge_connected_bg(img)
        img = ImageOps.pad(img, (240, 240), method=resample, color=(0, 0, 0, 0))
        if cfg.transparent_mode == "remove":
            check_alpha(img)
        if not img.getchannel("A").getbbox():
            raise ValueError(f"空白图 {src.name}")
        out = out_dir / src.name
        img.save(out, "PNG", optimize=True)
        outputs.append(out)
        print(f"  ✓ 主表情: {out.name}")
    return outputs


def make_canvas(size: tuple[int, int], color: tuple[int, int, int]) -> Image.Image:
    return Image.new("RGBA", size, color + (255,))


def paste_fit(canvas: Image.Image, img: Image.Image, box: tuple[int, int, int, int]) -> None:
    x, y, w, h = box
    src = img.convert("RGBA")
    src.thumbnail((w, h), Image.Resampling.LANCZOS)
    px = x + (w - src.width) // 2
    py = y + (h - src.height) // 2
    canvas.alpha_composite(src, (px, py))


def draw_centered(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font: ImageFont.ImageFont, fill: tuple[int, int, int], stroke_width: int = 0) -> None:
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    x = xy[0] - (bbox[2] - bbox[0]) // 2
    y = xy[1] - (bbox[3] - bbox[1]) // 2
    draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=(0, 0, 0))


ASSETS = {
    "banner": ("banner_750x400.png", (750, 400)),
    "cover": ("cover_240.png", (240, 240)),
    "icon": ("icon_50.png", (50, 50)),
    "reward_guide": ("reward_guide_750x560.png", (750, 560)),
    "reward_thanks": ("reward_thanks_750x750.png", (750, 750)),
}


def review_art(folder):
    for kind, (name, size) in ASSETS.items():
        path = folder / name
        image = load_static(path)
        with Image.open(path) as raw:
            if raw.format != "PNG" or image.size != size:
                raise ValueError(f"{name} 需要 {size} PNG")
        if path.stat().st_size >= (100000 if kind == "icon" else 500000):
            raise ValueError(f"{name} 文件过大")
        if kind in ("cover", "icon"):
            check_alpha(image)
        elif image.getchannel("A").getextrema() != (255, 255):
            raise ValueError(f"{name} 需要不透明背景")


def make_assets(main_paths: list[Path], cfg: PackConfig) -> dict[str, Path]:
    out_dir = ensure_dir(cfg.project_dir / "配套图")
    if cfg.art_dir:
        result = {}
        for kind, (name, _) in ASSETS.items():
            shutil.copyfile(cfg.art_dir / name, out_dir / name)
            result[kind] = out_dir / name
        return result
    # Local layouts are drafts; they may contain text or opaque cover art.
    imgs = [load_static(p) for p in main_paths]
    if not imgs:
        raise ValueError("没有主表情，无法生成配套图")

    # cover
    cover = Image.new("RGBA", (240, 240), (0, 0, 0, 0))
    paste_fit(cover, imgs[0], (0, 0, 240, 240))
    cover_path = out_dir / "cover_240.png"
    cover.save(cover_path, "PNG", optimize=True)

    # icon
    icon = cover.resize((50, 50), Image.Resampling.LANCZOS)
    icon_path = out_dir / "icon_50.png"
    icon.save(icon_path, "PNG", optimize=True)

    # banner
    banner = make_canvas((750, 400), (38, 18, 86))
    draw = ImageDraw.Draw(banner)
    title_font = load_font(54)
    draw_centered(draw, (375, 58), cfg.album_name, title_font, (0, 255, 238), 3)
    slots = [(25, 115, 135, 220), (165, 135, 120, 190), (295, 105, 160, 245), (470, 135, 120, 190), (600, 115, 135, 220)]
    for slot, img in zip(slots, imgs[:5]):
        paste_fit(banner, img, slot)
    banner_path = out_dir / "banner_750x400.png"
    banner.convert("RGB").save(banner_path, "PNG", optimize=True)

    # reward guide
    guide = make_canvas((750, 560), (255, 105, 180))
    draw = ImageDraw.Draw(guide)
    draw_centered(draw, (375, 72), cfg.tip, load_font(48), (255, 255, 80), 3)
    paste_fit(guide, imgs[0], (210, 130, 330, 330))
    guide_path = out_dir / "reward_guide_750x560.png"
    guide.convert("RGB").save(guide_path, "PNG", optimize=True)

    # reward thanks
    thanks = make_canvas((750, 750), (18, 18, 38))
    draw = ImageDraw.Draw(thanks)
    draw_centered(draw, (375, 72), cfg.thanks, load_font(48), (255, 210, 64), 3)
    grid = [(90, 150, 170, 170), (290, 140, 170, 170), (490, 150, 170, 170), (185, 370, 170, 170), (395, 370, 170, 170)]
    for slot, img in zip(grid, imgs[:5]):
        paste_fit(thanks, img, slot)
    thanks_path = out_dir / "reward_thanks_750x750.png"
    thanks.convert("RGB").save(thanks_path, "PNG", optimize=True)

    return {
        "cover": cover_path,
        "icon": icon_path,
        "banner": banner_path,
        "reward_guide": guide_path,
        "reward_thanks": thanks_path,
    }


# -----------------------------
# Copy and packaging
# -----------------------------

def write_copy(prompts: list[StickerPrompt], cfg: PackConfig) -> list[Path]:
    out_dir = ensure_dir(cfg.project_dir / "文案")
    lines = [
        f"# {cfg.album_name}",
        "",
        f"表情专辑名称：{cfg.album_name}",
        f"表情介绍：{cfg.intro}",
        f"赞赏引导语：{cfg.tip}",
        f"赞赏致谢语：{cfg.thanks}",
        "",
        "## 表情列表",
    ]
    for item in prompts:
        lines.append(f"{item.id}. {item.title}")
    md = out_dir / "album.md"
    txt = out_dir / "文案.txt"
    content = "\n".join(lines) + "\n"
    md.write_text(content, encoding="utf-8")
    txt.write_text(content, encoding="utf-8")
    return [md, txt]


def validate_outputs(cfg: PackConfig, expected_count: int) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": True, "errors": []}
    main_dir = cfg.project_dir / "主表情240"
    main_files = sorted(main_dir.glob("*.png"))
    if len(main_files) != expected_count:
        result["ok"] = False
        result["errors"].append(f"主表情数量 {len(main_files)} != {expected_count}")
    for p in main_files:
        img = Image.open(p)
        if img.size != (240, 240):
            result["ok"] = False
            result["errors"].append(f"{p.name} 尺寸不是 240×240：{img.size}")
    required_assets = [
        ("banner_750x400.png", (750, 400)),
        ("cover_240.png", (240, 240)),
        ("icon_50.png", (50, 50)),
        ("reward_guide_750x560.png", (750, 560)),
        ("reward_thanks_750x750.png", (750, 750)),
    ]
    for name, size in required_assets:
        p = cfg.project_dir / "配套图" / name
        if not p.exists():
            result["ok"] = False
            result["errors"].append(f"缺少配套图 {name}")
            continue
        img = Image.open(p)
        if img.size != size:
            result["ok"] = False
            result["errors"].append(f"{name} 尺寸不是 {size}：{img.size}")
    return result


def package_zip(bundle_dir, zip_path):
    with zipfile.ZipFile(zip_path, "x", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(bundle_dir.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(bundle_dir.parent))
    with zipfile.ZipFile(zip_path) as archive:
        if archive.testzip() is not None:
            raise ValueError("打包校验失败")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seedream 微信表情包全套物料编排")
    parser.add_argument("--prompt-file", required=True, type=Path, help="JSON 或 Markdown 提示词文件")
    parser.add_argument("--project-dir", default=Path.cwd(), type=Path, help="输出所在项目目录，默认当前目录")
    parser.add_argument("--theme", default="微信表情包")
    parser.add_argument("--album-name", default="表情包")
    parser.add_argument("--intro", default="一套风格统一、适合聊天使用的微信表情包。")
    parser.add_argument("--tip", default="喜欢就支持一下")
    parser.add_argument("--thanks", default="谢谢你的喜欢")
    parser.add_argument("--size", default="2K")
    parser.add_argument("--response-format", default="png", choices=["png", "jpeg"])
    parser.add_argument("--optimize", default="true", choices=["true", "false"])
    parser.add_argument("--skip-generate", action="store_true", help="跳过 Seedream，直接处理 原始目录/ 已有图片")
    parser.add_argument("--transparent-mode", default="keep", choices=["keep", "remove", "auto"], help="文字像素图建议 keep，角色图可 remove/auto")
    parser.add_argument("--raw-dir", type=Path, help="已有原图目录，仅限 --skip-generate")
    parser.add_argument("--art-dir", type=Path, help="已完成的五张标准 PNG，原样打包")
    parser.add_argument("--pixel-art", action="store_true")
    parser.add_argument("--generate", action="store_true", help="按当次授权生成缺图")
    parser.add_argument("--max-calls", type=int, help="本次已授权的最大生成调用次数")
    parser.add_argument("--dry-run", action="store_true", help="只列出缺图和计划，不调用生成")
    return parser


def main() -> None:
    args = build_arg_parser().parse_args()
    cfg = PackConfig(
        project_dir=args.project_dir.resolve(),
        prompt_file=args.prompt_file.resolve(),
        theme=args.theme,
        album_name=args.album_name,
        intro=args.intro,
        tip=args.tip,
        thanks=args.thanks,
        size=args.size,
        response_format=args.response_format,
        optimize=args.optimize == "true",
        skip_generate=args.skip_generate,
        transparent_mode=args.transparent_mode,
        raw_dir=(args.raw_dir or args.project_dir / "原始目录").resolve(),
        art_dir=args.art_dir.resolve() if args.art_dir else None,
        pixel_art=args.pixel_art,
    )
    if args.skip_generate and args.generate:
        raise ValueError("不能同时使用 --generate 和 --skip-generate")
    if args.raw_dir and args.generate:
        raise ValueError("外部原图目录只用于离线打包")
    if not 1 <= len(cfg.intro.strip()) <= 80 or not 5 <= len(cfg.tip.strip()) <= 15:
        raise ValueError("请检查专辑介绍和赞赏引导语长度")
    if any(not value.strip() or any(char in value for char in "\r\n\t")
           for value in (cfg.intro, cfg.tip, cfg.album_name)):
        raise ValueError("文案必须为单行")
    prompts = load_prompts(cfg.prompt_file)
    paths = originals(prompts, cfg)
    if cfg.art_dir:
        review_art(cfg.art_dir)
    for path in paths:
        if path.is_symlink():
            raise ValueError(f"请使用独立原图文件 {path}")
        if path.exists():
            load_static(path)
    missing = [path.name for path in paths if not path.is_file()]
    status = dict(total=len(paths), missing=missing, generator_available=bool(
        SEEDREAM_SCRIPT.is_file() and shutil.which("node")), listing="provided" if cfg.art_dir else "draft")
    if args.dry_run or not (args.skip_generate or args.generate):
        print(json.dumps(dict(status, dry_run=True), ensure_ascii=False, indent=2))
        return
    if args.generate and (args.max_calls is None or len(missing) > args.max_calls):
        raise ValueError("需要 --max-calls，缺图数不能超过本次已授权的调用次数")
    name = safe_filename(cfg.album_name)
    bundle = cfg.project_dir / f"{name}_完整物料"
    archive = cfg.project_dir / "打包" / f"{name}_微信表情物料.zip"
    summary_path = archive.parent / "summary.json"
    for output in (bundle, archive, summary_path):
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"请使用新的 --project-dir 保留原版 {output}")
    cfg.project_dir.mkdir(parents=True, exist_ok=True)
    generate_originals(prompts, cfg, paths)
    with TemporaryDirectory(dir=cfg.project_dir) as tmp:
        staging = Path(tmp) / bundle.name
        local = replace(cfg, project_dir=staging)
        main_paths = process_main_stickers(paths, local)
        assets = make_assets(main_paths, local)
        copy_paths = write_copy(prompts, local)
        validation = validate_outputs(local, len(prompts))
        if not validation["ok"]:
            raise ValueError(validation["errors"])
        if cfg.art_dir:
            review_art(staging / "配套图")
        else:
            warning = "配套图为本地排版草稿，可能含字或不透明底，待替换与目视检查。"
            (staging / "文案" / "配图待审.txt").write_text(warning, encoding="utf-8")
            print(warning)
        draft = Path(tmp) / archive.name
        package_zip(staging, draft)
        archive.parent.mkdir(exist_ok=True)
        staging.rename(bundle)
        draft.rename(archive)
    summary = dict(
        success=True, raw_count=len(paths), main_count=len(main_paths), validation=validation,
        project_dir=str(cfg.project_dir), raw_dir=str(cfg.raw_dir), bundle_dir=str(bundle),
        main_dir=str(bundle / "主表情240"), assets_dir=str(bundle / "配套图"),
        copy_dir=str(bundle / "文案"), zip_path=str(archive),
        assets={k: str(bundle / "配套图" / path.name) for k, path in assets.items()},
        copy=[str(bundle / "文案" / path.name) for path in copy_paths],
        listing=status["listing"], visual_review="pending", platform_acceptance="not_checked",
    )
    content = json.dumps(summary, ensure_ascii=False, indent=2)
    summary_path.write_text(content, encoding="utf-8")
    print(content)


if __name__ == "__main__":
    main()
