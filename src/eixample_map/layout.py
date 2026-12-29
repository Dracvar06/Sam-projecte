import json
import math
from collections.abc import Iterator
from dataclasses import asdict, dataclass

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from .config import Settings
from .diagnostics import Diagnostics
from .models import Block, Layout, LayoutBlock, MapLabel


@dataclass
class ScreenTransform:
    rotation: float
    origin_x: float
    origin_y: float
    grid_meters: float


def compute_layout(settings: Settings, blocks: list[Block], diagnostics: Diagnostics) -> Layout:
    valid = [block for block in blocks if block.geometry is not None and block.centroid is not None]
    missing = [block for block in blocks if block.geometry is None or block.centroid is None]
    if not valid:
        return placeholder_layout(settings, blocks, diagnostics)

    geometries = [block.geometry for block in valid if block.geometry is not None]
    rotation = choose_rotation(geometries)
    screen_geometries = {
        block.key: to_screen_geometry(block.geometry, rotation)
        for block in valid
        if block.geometry is not None
    }
    bounds = [geometry.bounds for geometry in screen_geometries.values()]
    min_x = min(bound[0] for bound in bounds)
    min_y = min(bound[1] for bound in bounds)
    max_x = max(bound[2] for bound in bounds)
    max_y = max(bound[3] for bound in bounds)
    origin_x = min_x - settings.margin_m
    origin_y = min_y - settings.margin_m
    grid = settings.grid_meters
    main_width_units = (max_x - min_x + 2 * settings.margin_m) / grid
    land_height_units = (max_y - min_y + settings.margin_m + settings.sea_gap_m) / grid
    sea_height_units = settings.sea_band_m / grid
    tray_width_units = 2.0 if missing else 0.0
    total_width_units = main_width_units + tray_width_units
    tray_height_units = 1.0 + 1.25 * len(missing) if missing else 0.0
    total_height_units = max(
        land_height_units + sea_height_units,
        tray_height_units,
    )
    sea_y_units = total_height_units - sea_height_units
    row_count = max(1, math.ceil(total_height_units))
    column_count = max(1, math.ceil(total_width_units))
    layout_blocks: list[LayoutBlock] = []

    for block in valid:
        geometry = screen_geometries[block.key]
        block_min_x, block_min_y, block_max_x, block_max_y = geometry.bounds
        x_units = (block_min_x - origin_x) / grid
        y_units = (block_min_y - origin_y) / grid
        width_units = max(0.01, (block_max_x - block_min_x) / grid)
        height_units = max(0.01, (block_max_y - block_min_y) / grid)
        row = min(row_count - 1, max(0, math.floor(y_units)))
        col = min(column_count - 1, max(0, math.floor(x_units)))
        layout_blocks.append(
            LayoutBlock(
                block_key=block.key,
                lattice_row=row,
                lattice_col=col,
                row=row,
                col=col,
                x_units=x_units,
                y_units=y_units,
                displacement_m=0.0,
                status="ok",
                width_units=width_units,
                height_units=height_units,
            )
        )

    for index, block in enumerate(missing):
        x_units = main_width_units + 0.5
        y_units = 0.75 + index * 1.25
        row = min(row_count - 1, max(0, math.floor(y_units)))
        col = min(column_count - 1, max(0, math.floor(x_units)))
        layout_blocks.append(
            LayoutBlock(
                block_key=block.key,
                lattice_row=row,
                lattice_col=col,
                row=row,
                col=col,
                x_units=x_units,
                y_units=y_units,
                displacement_m=0.0,
                status="missing_geometry",
                width_units=1.0,
                height_units=1.0,
            )
        )
        diagnostics.add(
            "missing_geometry_placeholder",
            "Illa sense geometria collocada en una safata lateral",
            block_key=block.key,
            severity="error",
        )

    labels = neighborhood_labels(
        valid,
        screen_geometries,
        ScreenTransform(rotation, origin_x, origin_y, grid),
    )
    if missing:
        labels.append(
            MapLabel(
                text="Sense geometria",
                x_units=main_width_units + 0.25,
                y_units=0.15,
                kind="tray",
            )
        )
    metrics: dict[str, float | int | str] = {
        "assignment_model": "geographic",
        "assigned_blocks": len(valid),
        "missing_geometry": len(missing),
        "rotation_degrees": rotation,
        "grid_meters": grid,
        "origin_x": origin_x,
        "origin_y": origin_y,
        "main_width_units": main_width_units,
        "land_height_units": land_height_units,
        "sea_y_units": sea_y_units,
        "sea_height_units": sea_height_units,
        "total_width_units": total_width_units,
        "total_height_units": total_height_units,
        "north_angle": north_angle(rotation),
        "scale_bar_m": 500,
        "margin_m": settings.margin_m,
        "sea_band_m": settings.sea_band_m,
        "sea_gap_m": settings.sea_gap_m,
        "mean_displacement_m": 0.0,
        "max_displacement_m": 0.0,
        "distorted_blocks": 0,
    }
    for key, value in metrics.items():
        diagnostics.set_metric(key, value)
    return Layout(
        angle_degrees=rotation,
        base_cell_px=settings.cell_px,
        blocks=layout_blocks,
        row_count=row_count,
        column_count=column_count,
        width_units=total_width_units,
        height_units=total_height_units,
        row_sizes_units=[1.0] * row_count,
        column_sizes_units=[1.0] * column_count,
        metrics=metrics,
        labels=labels,
    )


def choose_rotation(geometries: list[BaseGeometry]) -> float:
    base = estimate_rotation(geometries)
    candidates = [base, base + 180.0]

    def sea_score(angle: float) -> float:
        _, world_y = rotate_point((1.0, -1.0), angle)
        return -world_y

    rotation = max(candidates, key=sea_score)
    return (rotation + 180.0) % 360.0 - 180.0


def north_angle(rotation: float) -> float:
    north_x, north_y = rotate_point((0.0, 1.0), rotation)
    return math.degrees(math.atan2(north_x, north_y))


def to_screen_geometry(geometry: BaseGeometry, rotation: float) -> BaseGeometry:
    rotated = affinity.rotate(geometry, rotation, origin=(0, 0))
    return affinity.scale(rotated, xfact=1.0, yfact=-1.0, origin=(0, 0))


def to_screen_point(point: tuple[float, float], rotation: float) -> tuple[float, float]:
    x, y = rotate_point(point, rotation)
    return x, -y


def rotate_point(point: tuple[float, float], angle_degrees: float) -> tuple[float, float]:
    angle = math.radians(angle_degrees)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    x, y = point
    return cosine * x - sine * y, sine * x + cosine * y


def neighborhood_labels(
    blocks: list[Block],
    geometries: dict[str, BaseGeometry],
    transform: ScreenTransform,
) -> list[MapLabel]:
    groups: dict[str, list[Block]] = {}
    for block in blocks:
        groups.setdefault(block.neighborhood, []).append(block)
    labels: list[MapLabel] = []
    for neighborhood, group in sorted(groups.items()):
        total_area = sum(block.area_m2 or 0.0 for block in group)
        if total_area <= 0:
            continue
        center_x = 0.0
        center_y = 0.0
        for block in group:
            geometry = geometries[block.key]
            point = geometry.centroid
            weight = (block.area_m2 or 0.0) / total_area
            center_x += point.x * weight
            center_y += point.y * weight
        labels.append(
            MapLabel(
                text=neighborhood,
                x_units=(center_x - transform.origin_x) / transform.grid_meters,
                y_units=(center_y - transform.origin_y) / transform.grid_meters,
                kind="neighborhood",
            )
        )
    return labels


def estimate_rotation(geometries: list[BaseGeometry]) -> float:
    angles: list[float] = []
    weights: list[float] = []
    for geometry in geometries:
        for polygon in iter_polygons(geometry):
            coordinates = np.asarray(polygon.exterior.coords, dtype=np.float64)
            if len(coordinates) < 2:
                continue
            deltas = np.diff(coordinates, axis=0)
            lengths = np.linalg.norm(deltas, axis=1)
            for delta, length in zip(deltas, lengths, strict=True):
                if length < 3:
                    continue
                angle = float(np.degrees(np.arctan2(delta[1], delta[0])) % 90.0)
                angles.append(angle)
                weights.append(float(length))
    if not angles:
        return 0.0
    values = np.asarray(angles)
    weights_array = np.asarray(weights)
    bins = np.linspace(0, 90, 181)
    histogram, _ = np.histogram(values, bins=bins, weights=weights_array)
    smoothed = sum(np.roll(histogram, shift) for shift in range(-2, 3))
    peak_index = int(np.argmax(smoothed))
    peak = float((bins[peak_index] + bins[peak_index + 1]) / 2)
    deltas = (values - peak + 45) % 90 - 45
    mask = np.abs(deltas) <= 7.5
    if mask.any():
        peak += float(np.average(deltas[mask], weights=weights_array[mask]))
    rotation = -peak
    return float((rotation + 45) % 90 - 45)


def iter_polygons(geometry: BaseGeometry) -> Iterator[Polygon]:
    if isinstance(geometry, Polygon):
        yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from iter_polygons(part)


def placeholder_layout(settings: Settings, blocks: list[Block], diagnostics: Diagnostics) -> Layout:
    layout_blocks: list[LayoutBlock] = []
    for index, block in enumerate(blocks):
        row = index // 10
        col = index % 10
        layout_blocks.append(
            LayoutBlock(
                block_key=block.key,
                lattice_row=row,
                lattice_col=col,
                row=row * 2,
                col=col * 2,
                x_units=col * 1.2,
                y_units=row * 1.2,
                displacement_m=0.0,
                status="missing_geometry",
            )
        )
        diagnostics.add(
            "missing_geometry_placeholder",
            "No hi ha geometria disponible",
            block_key=block.key,
            severity="error",
        )
    rows = max(7, (len(blocks) + 9) // 10 * 2 + 5)
    columns = max(12, min(10, len(blocks)) * 2 + 2)
    metrics: dict[str, float | int | str] = {
        "assignment_model": "geographic",
        "assigned_blocks": 0,
        "missing_geometry": len(blocks),
        "rotation_degrees": 0.0,
        "grid_meters": settings.grid_meters,
        "origin_x": 0.0,
        "origin_y": 0.0,
        "main_width_units": 10.0,
        "land_height_units": 5.0,
        "sea_y_units": rows - 2.0,
        "sea_height_units": 2.0,
        "total_width_units": float(columns),
        "total_height_units": float(rows),
        "north_angle": 0.0,
        "scale_bar_m": 500,
    }
    return Layout(
        angle_degrees=0.0,
        base_cell_px=settings.cell_px,
        blocks=layout_blocks,
        row_count=rows,
        column_count=columns,
        width_units=float(columns),
        height_units=float(rows),
        row_sizes_units=[1.0] * rows,
        column_sizes_units=[1.0] * columns,
        metrics=metrics,
        labels=[MapLabel("Sense geometria", 10.2, 0.2, "tray")],
    )


def layout_to_dict(layout: Layout) -> dict[str, object]:
    return {
        "version": 2,
        "angle_degrees": layout.angle_degrees,
        "base_cell_px": layout.base_cell_px,
        "row_count": layout.row_count,
        "column_count": layout.column_count,
        "width_units": layout.width_units,
        "height_units": layout.height_units,
        "row_sizes_units": layout.row_sizes_units,
        "column_sizes_units": layout.column_sizes_units,
        "metrics": layout.metrics,
        "labels": [asdict(label) for label in layout.labels],
        "blocks": [{**asdict(block), "cell": block.cell} for block in layout.blocks],
    }


def save_layout(settings: Settings, layout: Layout) -> None:
    settings.layout_path.parent.mkdir(parents=True, exist_ok=True)
    settings.layout_path.write_text(
        json.dumps(layout_to_dict(layout), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_layout(settings: Settings) -> Layout:
    raw = json.loads(settings.layout_path.read_text(encoding="utf-8"))
    return Layout(
        angle_degrees=float(raw["angle_degrees"]),
        base_cell_px=int(raw["base_cell_px"]),
        blocks=[
            LayoutBlock(
                block_key=str(item["block_key"]),
                lattice_row=int(item["lattice_row"]),
                lattice_col=int(item["lattice_col"]),
                row=int(item["row"]),
                col=int(item["col"]),
                x_units=float(item["x_units"]),
                y_units=float(item["y_units"]),
                displacement_m=float(item["displacement_m"]),
                status=str(item["status"]),
                width_units=float(item.get("width_units", 1.0)),
                height_units=float(item.get("height_units", 1.0)),
            )
            for item in raw["blocks"]
        ],
        row_count=int(raw["row_count"]),
        column_count=int(raw["column_count"]),
        width_units=float(raw["width_units"]),
        height_units=float(raw["height_units"]),
        row_sizes_units=[float(value) for value in raw["row_sizes_units"]],
        column_sizes_units=[float(value) for value in raw["column_sizes_units"]],
        metrics={
            key: float(value) if isinstance(value, (int, float)) else str(value)
            for key, value in raw["metrics"].items()
        },
        labels=[
            MapLabel(
                text=str(item["text"]),
                x_units=float(item["x_units"]),
                y_units=float(item["y_units"]),
                kind=str(item.get("kind", "neighborhood")),
            )
            for item in raw.get("labels", [])
        ],
    )
