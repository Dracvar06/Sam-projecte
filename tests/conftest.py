from pathlib import Path

import pytest
from PIL import Image
from shapely.geometry import box

from eixample_map.config import Settings
from eixample_map.models import Block
from eixample_map.overlays import OverlaySet


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        root=tmp_path,
        district_code="02",
        cell_px=64,
        html_cell_px=48,
        master_px=64,
        thumb_px=64,
        large_px=64,
        grid_meters=100.0,
        margin_m=10.0,
        sea_band_m=40.0,
        sea_gap_m=5.0,
        overlay_max_px=256,
        webp_quality=80,
        jpeg_quality=85,
        min_street_px=4,
        max_street_px=16,
        request_timeout_seconds=1,
        request_retries=1,
        request_delay_seconds=0,
        urls={
            "census": "https://example.test/census.csv",
            "geobcn": "https://example.test/geobcn",
            "icgc_wms": "https://example.test/wms",
            "carrers_wms": "https://example.test/carrers",
        },
    )


def make_block(key: str, x: float, y: float, size: float = 100) -> Block:
    geometry = box(x - size / 2, y - size / 2, x + size / 2, y + size / 2)
    return Block(
        key=key,
        code=key.zfill(5),
        neighborhood="Barri de prova",
        census_row=int(key) if key.isdigit() else 1,
        geometry=geometry,
        centroid=(x, y),
        area_m2=geometry.area,
    )


def make_overlay(settings: Settings) -> OverlaySet:
    directory = settings.images_dir / "overlays"
    directory.mkdir(parents=True, exist_ok=True)
    png_path = directory / "carrers.png"
    webp_path = directory / "carrers.webp"
    image = Image.new("RGBA", (64, 32), (255, 255, 255, 0))
    image.save(png_path, format="PNG")
    image.save(webp_path, format="WEBP")
    return OverlaySet(
        streets_png=png_path,
        streets_webp=webp_path,
        width_px=64,
        height_px=32,
    )
