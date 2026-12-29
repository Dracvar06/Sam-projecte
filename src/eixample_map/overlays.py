import hashlib
import json
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

from PIL import Image, UnidentifiedImageError

from .config import Settings
from .diagnostics import Diagnostics
from .http import CachedClient
from .layout import rotate_point
from .models import Layout


@dataclass
class OverlaySet:
    streets_png: Path
    streets_webp: Path
    width_px: int
    height_px: int

    def to_dict(self, root: Path) -> dict[str, str | int]:
        return {
            "streets_png": str(self.streets_png.relative_to(root)),
            "streets_webp": str(self.streets_webp.relative_to(root)),
            "width_px": self.width_px,
            "height_px": self.height_px,
        }


def generate_overlays(
    settings: Settings, layout: Layout, diagnostics: Diagnostics
) -> OverlaySet | None:
    client = CachedClient(settings, diagnostics)
    overlay = _generate_overlay(settings, client, layout, diagnostics)
    client.write_metadata()
    if overlay is not None:
        save_overlay(settings, overlay)
        diagnostics.set_metric("street_overlay", "generated")
    return overlay


def _generate_overlay(
    settings: Settings,
    client: CachedClient,
    layout: Layout,
    diagnostics: Diagnostics,
) -> OverlaySet | None:
    main_width = float(layout.metrics["main_width_units"])
    land_height = float(layout.metrics["land_height_units"])
    grid = float(layout.metrics["grid_meters"])
    origin_x = float(layout.metrics["origin_x"])
    origin_y = float(layout.metrics["origin_y"])
    rotation = layout.angle_degrees
    maximum = settings.overlay_max_px
    if main_width >= land_height:
        width_px = maximum
        height_px = max(64, round(maximum * land_height / main_width))
    else:
        height_px = maximum
        width_px = max(64, round(maximum * main_width / land_height))

    def output_to_original(px: float, py: float) -> tuple[float, float]:
        x_units = px * main_width / width_px
        y_units = py * land_height / height_px
        screen_x = origin_x + x_units * grid
        screen_y = origin_y + y_units * grid
        return rotate_point((screen_x, -screen_y), -rotation)

    corners = [
        output_to_original(0, 0),
        output_to_original(width_px, 0),
        output_to_original(0, height_px),
        output_to_original(width_px, height_px),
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
    parameters = {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": "Retolació_de_carrers",
        "STYLES": "",
        "CRS": "EPSG:25831",
        "BBOX": (f"{source_min_x:.3f},{source_min_y:.3f},{source_max_x:.3f},{source_max_y:.3f}"),
        "WIDTH": str(width_px),
        "HEIGHT": str(height_px),
        "FORMAT": "image/png",
        "TRANSPARENT": "TRUE",
    }
    url = f"{settings.urls['carrers_wms']}?{urlencode(parameters)}"
    signature = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    cache_path = settings.cache_dir / "carrers" / f"overlay_{signature}.png"
    content = client.get(
        url,
        cache_path,
        "Ajuntament de Barcelona - Retolació de carrers",
        "Condicions d’ús de la cartografia municipal",
    )
    if content is None:
        diagnostics.add(
            "street_overlay_failed",
            "No s’ha pogut obtenir la retolació",
            severity="error",
        )
        return None
    try:
        source = Image.open(BytesIO(content)).convert("RGBA")
    except UnidentifiedImageError as error:
        diagnostics.add("street_overlay_invalid", str(error), severity="error")
        return None
    if source.size != (width_px, height_px):
        source = source.resize((width_px, height_px), Image.Resampling.BICUBIC)

    def output_to_source(px: float, py: float) -> tuple[float, float]:
        original_x, original_y = output_to_original(px, py)
        source_x = (original_x - source_min_x) / (source_max_x - source_min_x)
        source_y = (source_max_y - original_y) / (source_max_y - source_min_y)
        return source_x * width_px, source_y * height_px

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
        (width_px, height_px),
        Image.Transform.AFFINE,
        coefficients,
        resample=Image.Resampling.BICUBIC,
    )
    directory = settings.images_dir / "overlays"
    directory.mkdir(parents=True, exist_ok=True)
    png_path = directory / "carrers.png"
    webp_path = directory / "carrers.webp"
    warped.save(png_path, format="PNG", optimize=True)
    warped.save(
        webp_path,
        format="WEBP",
        quality=90,
        method=4,
        exact=True,
    )
    return OverlaySet(
        streets_png=png_path,
        streets_webp=webp_path,
        width_px=width_px,
        height_px=height_px,
    )


def save_overlay(settings: Settings, overlay: OverlaySet) -> None:
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    (settings.images_dir / "overlays.json").write_text(
        json.dumps(overlay.to_dict(settings.root), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_overlay(settings: Settings) -> OverlaySet | None:
    path = settings.images_dir / "overlays.json"
    if not path.is_file():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return OverlaySet(
        streets_png=settings.root / str(raw["streets_png"]),
        streets_webp=settings.root / str(raw["streets_webp"]),
        width_px=int(raw["width_px"]),
        height_px=int(raw["height_px"]),
    )
