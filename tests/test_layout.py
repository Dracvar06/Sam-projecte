import numpy as np
import pytest
from conftest import make_block
from shapely import affinity
from shapely.geometry import box

from eixample_map.config import Settings
from eixample_map.diagnostics import Diagnostics
from eixample_map.layout import (
    compute_layout,
    layout_to_dict,
    load_layout,
    save_layout,
    to_screen_geometry,
    to_screen_point,
)
from eixample_map.models import Block


def rotated_grid() -> list[Block]:
    blocks: list[Block] = []
    angle = 45
    cosine = np.cos(np.radians(angle))
    sine = np.sin(np.radians(angle))
    number = 0
    for row in range(4):
        for column in range(5):
            x = column * 133.0
            y = row * 133.0
            rotated_x = cosine * x - sine * y
            rotated_y = sine * x + cosine * y
            geometry = affinity.rotate(
                box(rotated_x - 50, rotated_y - 50, rotated_x + 50, rotated_y + 50),
                angle,
                origin=(rotated_x, rotated_y),
            )
            number += 1
            blocks.append(
                Block(
                    key=str(number),
                    code=str(number).zfill(5),
                    neighborhood="Test",
                    census_row=number,
                    geometry=geometry,
                    centroid=(rotated_x, rotated_y),
                    area_m2=geometry.area,
                )
            )
    return blocks


def test_rotated_grid_preserves_geographic_positions_and_scale(settings: Settings) -> None:
    blocks = rotated_grid()
    diagnostics = Diagnostics()

    layout = compute_layout(settings, blocks, diagnostics)

    assert layout.angle_degrees == pytest.approx(-45, abs=0.01)
    assert layout.metrics["mean_displacement_m"] == 0
    assert layout.metrics["assignment_model"] == "geographic"
    origin_x = float(layout.metrics["origin_x"])
    origin_y = float(layout.metrics["origin_y"])
    grid = float(layout.metrics["grid_meters"])
    for block, item in zip(blocks, layout.blocks, strict=True):
        assert block.geometry is not None
        min_x, min_y, max_x, max_y = to_screen_geometry(block.geometry, layout.angle_degrees).bounds
        assert item.x_units == pytest.approx((min_x - origin_x) / grid)
        assert item.y_units == pytest.approx((min_y - origin_y) / grid)
        assert item.width_units == pytest.approx((max_x - min_x) / grid)
        assert item.height_units == pytest.approx((max_y - min_y) / grid)
    _, sea_y = to_screen_point((1.0, -1.0), layout.angle_degrees)
    _, north_y = to_screen_point((0.0, 1.0), layout.angle_degrees)
    assert sea_y > 0
    assert north_y < 0
    assert not diagnostics.issues


def test_missing_geometry_gets_lateral_tray(settings: Settings) -> None:
    valid = make_block("1", 0, 0)
    missing = make_block("2", 133, 0)
    missing.geometry = None
    missing.centroid = None
    diagnostics = Diagnostics()

    layout = compute_layout(settings, [valid, missing], diagnostics)

    assert len(layout.blocks) == 2
    placeholder = next(item for item in layout.blocks if item.status == "missing_geometry")
    assert placeholder.x_units >= float(layout.metrics["main_width_units"])
    assert any(label.kind == "tray" for label in layout.labels)
    assert any(issue.code == "missing_geometry_placeholder" for issue in diagnostics.issues)


def test_layout_serialization_roundtrip_includes_labels_and_dimensions(settings: Settings) -> None:
    blocks = rotated_grid()[:3]
    layout = compute_layout(settings, blocks, Diagnostics())
    save_layout(settings, layout)

    loaded = load_layout(settings)

    assert layout_to_dict(loaded) == layout_to_dict(layout)
    assert layout_to_dict(loaded)["version"] == 2
    assert loaded.labels == layout.labels
    assert loaded.blocks[0].width_units == layout.blocks[0].width_units
    assert loaded.blocks[0].height_units == layout.blocks[0].height_units


def test_small_blocks_may_share_an_anchor_cell(settings: Settings) -> None:
    blocks = [make_block("1", 0, 0, 10), make_block("2", 20, 0, 10)]

    layout = compute_layout(settings, blocks, Diagnostics())

    assert layout.blocks[0].cell == layout.blocks[1].cell
    assert layout.blocks[0].width_units == pytest.approx(0.1)
    assert layout.blocks[1].width_units == pytest.approx(0.1)
