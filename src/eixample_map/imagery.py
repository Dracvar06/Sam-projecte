import hashlib
import json
import math
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError
from shapely.geometry.base import BaseGeometry

from .config import Settings
from .diagnostics import Diagnostics
from .http import CachedClient
from .layout import iter_polygons, rotate_point, to_screen_geometry
from .models import Block, Layout, LayoutBlock


@dataclass
class ImageSet:
    key: str
    thumb_png: Path
    large_jpg: Path
    thumb_webp: Path
    large_webp: Path
    status: str

    def to_dict(self, root: Path) -> dict[str, str]:
        return {
            "key": self.key,
            "thumb_png": str(self.thumb_png.relative_to(root)),
            "large_jpg": str(self.large_jpg.relative_to(root)),
            "thumb_webp": str(self.thumb_webp.relative_to(root)),
            "large_webp": str(self.large_webp.relative_to(root)),
            "status": self.status,
        }


def generate_images(
    settings: Settings,
    blocks: list[Block],
    layout: Layout,
    diagnostics: Diagnostics,
) -> dict[str, ImageSet]:
    client = CachedClient(settings, diagnostics)
    manifest: dict[str, ImageSet] = {}
    layout_items = {item.block_key: item for item in layout.blocks}
    for index, block in enumerate(blocks, start=1):
        if block.geometry is None:
            image_set = save_placeholder(settings, block, "missing_geometry")
            diagnostics.add(
                "image_placeholder",
                "S’ha generat un marcador per absència de geometria",
                block_key=block.key,
                severity="error",
            )
        else:
            try:
                image_set = generate_block_image(
                    settings,
                    client,
                    block,
                    layout,
                    layout_items[block.key],
                    diagnostics,
                )
            except (OSError, ValueError, UnidentifiedImageError) as error:
                diagnostics.add(
                    "image_generation_failed",
                    str(error),
                    block_key=block.key,
                    severity="error",
                )
                image_set = save_placeholder(settings, block, "error")
        manifest[block.key] = image_set
        if index % 25 == 0 or index == len(blocks):
            print(f"Imatges: {index}/{len(blocks)}", flush=True)
    save_manifest(settings, manifest)
    client.write_metadata()
    diagnostics.set_metric("images_generated", len(manifest))
    diagnostics.set_metric(
        "image_placeholders", sum(item.status != "ok" for item in manifest.values())
    )
    return manifest


def generate_block_image(
    settings: Settings,
    client: CachedClient,
    block: Block,
    layout: Layout,
    item: LayoutBlock,
    diagnostics: Diagnostics,
) -> ImageSet:
    if block.geometry is None:
        raise ValueError(f"Geometria absent per a {block.key}")
    rotation = layout.angle_degrees
    grid_meters = float(layout.metrics["grid_meters"])
    geometry = to_screen_geometry(block.geometry, rotation)
    min_x, min_y, max_x, max_y = geometry.bounds
    width = max_x - min_x
    height = max_y - min_y
    if width <= 0 or height <= 0:
        raise ValueError(f"Geometria sense extensió per a {block.key}")
    scale = settings.large_px / grid_meters
    padding = 0
    canvas_width = math.ceil(width * scale) + 2 * padding
    canvas_height = math.ceil(height * scale) + 2 * padding
    maximum = max(512, settings.overlay_max_px)
    largest_side = max(canvas_width, canvas_height)
    if largest_side > maximum:
        scale *= maximum / largest_side
        canvas_width = math.ceil(width * scale) + 2 * padding
        canvas_height = math.ceil(height * scale) + 2 * padding

    def output_to_screen(px: float, py: float) -> tuple[float, float]:
        return (
            min_x + (px - padding) / scale,
            min_y + (py - padding) / scale,
        )

    def output_to_original(px: float, py: float) -> tuple[float, float]:
        screen_x, screen_y = output_to_screen(px, py)
        return rotate_point((screen_x, -screen_y), -rotation)

    corners = [
        output_to_original(0, 0),
        output_to_original(canvas_width, 0),
        output_to_original(0, canvas_height),
        output_to_original(canvas_width, canvas_height),
    ]
    source_min_x = min(point[0] for point in corners)
    source_max_x = max(point[0] for point in corners)
    source_min_y = min(point[1] for point in corners)
    source_max_y = max(point[1] for point in corners)
    margin = max(source_max_x - source_min_x, source_max_y - source_min_y) * 0.02
    source_min_x -= margin
    source_min_y -= margin
    source_max_x += margin
    source_max_y += margin
    source_width = int(min(2048, max(64, round((source_max_x - source_min_x) * scale))))
    source_height = int(min(2048, max(64, round((source_max_y - source_min_y) * scale))))
    parameters = {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": "orto-local-rgb-vigents",
        "STYLES": "",
        "CRS": "EPSG:25831",
        "BBOX": (f"{source_min_x:.3f},{source_min_y:.3f},{source_max_x:.3f},{source_max_y:.3f}"),
        "WIDTH": str(source_width),
        "HEIGHT": str(source_height),
        "FORMAT": "image/png",
    }
    url = f"{settings.urls['icgc_wms']}?{urlencode(parameters)}"
    signature = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    safe_key = safe_filename(block.key)
    source_path = settings.cache_dir / "icgc" / f"{safe_key}_{signature}.png"
    content = client.get(url, source_path, "ICGC - Ortofoto local", "CC BY 4.0")
    if content is None:
        return save_placeholder(settings, block, "http_error")
    try:
        source = Image.open(BytesIO(content)).convert("RGB")
    except UnidentifiedImageError as error:
        diagnostics.add(
            "invalid_wms_image",
            f"Resposta WMS no és una imatge: {error}",
            block_key=block.key,
            severity="error",
        )
        return save_placeholder(settings, block, "invalid_image")
    if source.size != (source_width, source_height):
        source = source.resize((source_width, source_height), Image.Resampling.BICUBIC)

    def output_to_source(px: float, py: float) -> tuple[float, float]:
        original_x, original_y = output_to_original(px, py)
        source_x = (original_x - source_min_x) / (source_max_x - source_min_x)
        source_y = (source_max_y - original_y) / (source_max_y - source_min_y)
        return source_x * source_width, source_y * source_height

    origin = output_to_source(0, 0)
    unit_x = output_to_source(1, 0)
    unit_y = output_to_source(0, 1)
    coefficients = (
        unit_x[0] - origin[0],
        unit_y[0] - origin[0],
        origin[0],
        unit_x[1] - origin[1],
        unit_y[1] - origin[1],
        origin[1],
    )
    warped = source.transform(
        (canvas_width, canvas_height),
        Image.Transform.AFFINE,
        coefficients,
        resample=Image.Resampling.BICUBIC,
    )
    mask = create_mask(
        geometry,
        (min_x, min_y, max_x, max_y),
        scale,
        padding,
        padding,
        (canvas_width, canvas_height),
    )
    rgba = warped.convert("RGBA")
    rgba.putalpha(mask)
    thumb_size = (
        max(1, round(item.width_units * settings.cell_px)),
        max(1, round(item.height_units * settings.cell_px)),
    )
    return save_derivatives(
        settings,
        block.key,
        rgba,
        "ok",
        thumb_size=thumb_size,
        fitxa_max=settings.large_px,
    )


def create_mask(
    geometry: BaseGeometry,
    bounds: tuple[float, float, float, float],
    scale: float,
    offset_x: float,
    offset_y: float,
    size: tuple[int, int],
) -> Image.Image:
    supersample = 2
    width, height = size
    mask = Image.new("L", (width * supersample, height * supersample), 0)
    draw = ImageDraw.Draw(mask)
    min_x, min_y, _, _ = bounds

    def pixel(point: tuple[float, ...]) -> tuple[float, float]:
        x, y = point[0], point[1]
        return (
            (offset_x + (x - min_x) * scale) * supersample,
            (offset_y + (y - min_y) * scale) * supersample,
        )

    for polygon in iter_polygons(geometry):
        exterior = [pixel(point) for point in polygon.exterior.coords]
        draw.polygon(exterior, fill=255)
        for interior in polygon.interiors:
            draw.polygon([pixel(point) for point in interior.coords], fill=0)
    return mask.resize(size, Image.Resampling.LANCZOS)


def save_derivatives(
    settings: Settings,
    key: str,
    master: Image.Image,
    status: str,
    *,
    thumb_size: tuple[int, int] | None = None,
    fitxa_max: int | None = None,
) -> ImageSet:
    safe_key = safe_filename(key)
    master_dir = settings.images_dir / "master"
    thumb_dir = settings.images_dir / "thumbs"
    large_dir = settings.images_dir / "large"
    webp_dir = settings.images_dir / "webp"
    for directory in (master_dir, thumb_dir, large_dir, webp_dir):
        directory.mkdir(parents=True, exist_ok=True)
    master_path = master_dir / f"{safe_key}.png"
    thumb_png = thumb_dir / f"{safe_key}.png"
    large_jpg = large_dir / f"{safe_key}.jpg"
    thumb_webp = webp_dir / f"{safe_key}_thumb.webp"
    large_webp = webp_dir / f"{safe_key}_large.webp"
    if thumb_size is None:
        thumb_size = (settings.thumb_px, settings.thumb_px)
    if fitxa_max is None:
        fitxa_max = settings.large_px
    fitxa_scale = fitxa_max / max(master.width, master.height)
    large_size = (
        max(1, round(master.width * fitxa_scale)),
        max(1, round(master.height * fitxa_scale)),
    )
    master.save(master_path, format="PNG", optimize=True)
    thumb = master.resize(thumb_size, Image.Resampling.LANCZOS)
    large = master.resize(large_size, Image.Resampling.LANCZOS)
    thumb.save(thumb_png, format="PNG", optimize=True)
    large_background = Image.new("RGB", large.size, "white")
    large_background.paste(large, mask=large.getchannel("A"))
    large_background.save(
        large_jpg,
        format="JPEG",
        quality=settings.jpeg_quality,
        optimize=True,
        progressive=True,
    )
    thumb.save(
        thumb_webp,
        format="WEBP",
        quality=settings.webp_quality,
        method=4,
        exact=True,
    )
    large.save(
        large_webp,
        format="WEBP",
        quality=settings.webp_quality,
        method=4,
        exact=True,
    )
    return ImageSet(
        key=key,
        thumb_png=thumb_png,
        large_jpg=large_jpg,
        thumb_webp=thumb_webp,
        large_webp=large_webp,
        status=status,
    )


def save_placeholder(settings: Settings, block: Block, status: str) -> ImageSet:
    size = settings.master_px
    image = Image.new("RGBA", (size, size), (238, 241, 245, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((2, 2, size - 3, size - 3), outline=(120, 130, 140, 255), width=3)
    font = ImageFont.load_default(size=max(18, size // 12))
    text = block.code
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(
        ((size - (box[2] - box[0])) / 2, (size - (box[3] - box[1])) / 2),
        text,
        fill=(50, 60, 70, 255),
        font=font,
    )
    return save_derivatives(settings, block.key, image, status)


def save_manifest(settings: Settings, manifest: dict[str, ImageSet]) -> None:
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    payload = [item.to_dict(settings.root) for item in manifest.values()]
    (settings.images_dir / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_manifest(settings: Settings) -> dict[str, ImageSet]:
    payload = json.loads((settings.images_dir / "manifest.json").read_text(encoding="utf-8"))
    return {
        str(item["key"]): ImageSet(
            key=str(item["key"]),
            thumb_png=settings.root / str(item["thumb_png"]),
            large_jpg=settings.root / str(item["large_jpg"]),
            thumb_webp=settings.root / str(item["thumb_webp"]),
            large_webp=settings.root / str(item["large_webp"]),
            status=str(item["status"]),
        )
        for item in payload
    }


def safe_filename(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", key)
