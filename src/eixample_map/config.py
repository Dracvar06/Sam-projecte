from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Settings:
    root: Path
    district_code: str
    cell_px: int
    html_cell_px: int
    master_px: int
    thumb_px: int
    large_px: int
    grid_meters: float
    margin_m: float
    sea_band_m: float
    sea_gap_m: float
    overlay_max_px: int
    webp_quality: int
    jpeg_quality: int
    min_street_px: int
    max_street_px: int
    request_timeout_seconds: float
    request_retries: int
    request_delay_seconds: float
    urls: dict[str, str]

    @classmethod
    def load(cls, root: Path, config_path: Path) -> "Settings":
        raw: dict[str, Any] = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        urls = {str(key): str(value) for key, value in raw["urls"].items()}
        return cls(
            root=root.resolve(),
            district_code=str(raw["district_code"]).zfill(2),
            cell_px=int(raw["cell_px"]),
            html_cell_px=int(raw["html_cell_px"]),
            master_px=int(raw["master_px"]),
            thumb_px=int(raw["thumb_px"]),
            large_px=int(raw["large_px"]),
            grid_meters=float(raw["grid_meters"]),
            margin_m=float(raw["margin_m"]),
            sea_band_m=float(raw["sea_band_m"]),
            sea_gap_m=float(raw["sea_gap_m"]),
            overlay_max_px=int(raw["overlay_max_px"]),
            webp_quality=int(raw["webp_quality"]),
            jpeg_quality=int(raw["jpeg_quality"]),
            min_street_px=int(raw["min_street_px"]),
            max_street_px=int(raw["max_street_px"]),
            request_timeout_seconds=float(raw["request_timeout_seconds"]),
            request_retries=int(raw["request_retries"]),
            request_delay_seconds=float(raw["request_delay_seconds"]),
            urls=urls,
        )

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def dist_dir(self) -> Path:
        return self.root / "dist"

    @property
    def blocks_csv(self) -> Path:
        return self.data_dir / "blocks.csv"

    @property
    def blocks_geojson(self) -> Path:
        return self.data_dir / "blocks.geojson"

    @property
    def layout_path(self) -> Path:
        return self.data_dir / "layout.json"

    @property
    def metadata_path(self) -> Path:
        return self.data_dir / "source_metadata.json"
