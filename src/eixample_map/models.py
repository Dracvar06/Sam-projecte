from dataclasses import dataclass, field
from typing import Any

from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry


@dataclass
class Block:
    key: str
    code: str
    neighborhood: str
    census_row: int
    geometry: BaseGeometry | None = None
    centroid: tuple[float, float] | None = None
    area_m2: float | None = None
    issues: list[str] = field(default_factory=list)

    def to_feature(self) -> dict[str, Any]:
        properties: dict[str, Any] = {
            "key": self.key,
            "code": self.code,
            "neighborhood": self.neighborhood,
            "census_row": self.census_row,
            "area_m2": self.area_m2,
            "issues": self.issues,
        }
        geometry = mapping(self.geometry) if self.geometry is not None else None
        return {"type": "Feature", "properties": properties, "geometry": geometry}


@dataclass
class LayoutBlock:
    block_key: str
    lattice_row: int
    lattice_col: int
    row: int
    col: int
    x_units: float
    y_units: float
    displacement_m: float
    status: str = "ok"
    width_units: float = 1.0
    height_units: float = 1.0

    @property
    def cell(self) -> str:
        return f"{column_name(self.col + 1)}{self.row + 1}"


@dataclass
class MapLabel:
    text: str
    x_units: float
    y_units: float
    kind: str = "neighborhood"


@dataclass
class Layout:
    angle_degrees: float
    base_cell_px: int
    blocks: list[LayoutBlock]
    row_count: int
    column_count: int
    width_units: float
    height_units: float
    row_sizes_units: list[float]
    column_sizes_units: list[float]
    metrics: dict[str, float | int | str]
    labels: list[MapLabel] = field(default_factory=list)


def column_name(number: int) -> str:
    if number < 1:
        raise ValueError("Column numbers are one-based")
    result = ""
    value = number
    while value:
        value, remainder = divmod(value - 1, 26)
        result = chr(65 + remainder) + result
    return result
