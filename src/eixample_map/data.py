import csv
import json
import unicodedata
from collections import Counter
from io import StringIO
from pathlib import Path
from typing import Any

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.validation import make_valid

from .config import Settings
from .diagnostics import Diagnostics
from .http import CachedClient
from .models import Block


def normalize_code(value: str) -> str:
    stripped = value.strip()
    try:
        number = int(float(stripped))
    except ValueError:
        return stripped.zfill(5)
    return str(number).zfill(5)


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def fetch_all(settings: Settings, diagnostics: Diagnostics) -> list[Block]:
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    client = CachedClient(settings, diagnostics)
    census_content = client.get(
        settings.urls["census"],
        settings.cache_dir / "census.csv",
        "Open Data BCN - Dades urbanístiques de les illes",
        "CC BY 4.0",
    )
    if census_content is None:
        client.write_metadata()
        raise RuntimeError("No s’ha pogut obtenir el cens municipal")

    blocks = parse_census(census_content, settings, diagnostics)
    boundary = fetch_boundary(client, settings, diagnostics)
    geometries = fetch_geometries(client, settings, blocks, diagnostics)
    attach_geometries(blocks, geometries, boundary, diagnostics)
    write_blocks(settings, blocks, boundary)
    client.write_metadata()

    diagnostics.set_metric("census_records", len(blocks))
    diagnostics.set_metric(
        "blocks_with_geometry", sum(block.geometry is not None for block in blocks)
    )
    return blocks


def parse_census(content: bytes, settings: Settings, diagnostics: Diagnostics) -> list[Block]:
    text = content.decode("utf-8-sig")
    reader = csv.DictReader(StringIO(text))
    candidates: dict[tuple[tuple[str, str], ...], tuple[int, str, str, str]] = {}
    mismatches = 0
    duplicate_rows = 0
    for row_number, row in enumerate(reader, start=2):
        district = str(row.get("districte", "")).strip().zfill(2)
        district_name = str(row.get("nom_districte", "")).strip()
        is_eixample = normalize_text(district_name) == "eixample"
        if district == settings.district_code and not is_eixample:
            mismatches += 1
            diagnostics.add(
                "census_district_mismatch",
                f"Fila {row_number}: codi {district} però nom {district_name}",
                severity="warning",
            )
            continue
        if not is_eixample:
            continue
        if district != settings.district_code:
            mismatches += 1
            diagnostics.add(
                "census_district_mismatch",
                f"Fila {row_number}: nom Eixample però codi de districte {district}",
                severity="warning",
            )
        signature = tuple(
            sorted((str(key), str(value)) for key, value in row.items() if key != "districte")
        )
        candidate = (
            row_number,
            district,
            normalize_code(str(row.get("codi_illa", ""))),
            str(row.get("nom_barri", "")).strip(),
        )
        previous = candidates.get(signature)
        if previous is not None:
            duplicate_rows += 1
            diagnostics.add(
                "duplicate_census_row",
                f"Files {previous[0]} i {row_number} descriuen la mateixa illa; "
                "se’n conserva una amb avís explícit",
                severity="warning",
            )
            if previous[1] != settings.district_code and district == settings.district_code:
                candidates[signature] = candidate
        else:
            candidates[signature] = candidate
    if mismatches:
        diagnostics.set_metric("census_district_mismatches", mismatches)
    if duplicate_rows:
        diagnostics.set_metric("duplicate_census_rows", duplicate_rows)

    selected = sorted(
        (row_number, code, neighborhood)
        for row_number, _, code, neighborhood in candidates.values()
    )
    counts = Counter(code for _, code, _ in selected)
    blocks: list[Block] = []
    for row_number, code, neighborhood in selected:
        key = code if counts[code] == 1 else f"{code}-r{row_number}"
        if counts[code] > 1:
            diagnostics.add(
                "duplicate_census_code",
                f"El codi {code} apareix {counts[code]} vegades al cens",
                block_key=key,
            )
        blocks.append(
            Block(
                key=key,
                code=code,
                neighborhood=neighborhood,
                census_row=row_number,
            )
        )
    return blocks


def fetch_boundary(
    client: CachedClient, settings: Settings, diagnostics: Diagnostics
) -> BaseGeometry | None:
    url = (
        f"{settings.urls['geobcn']}/districtes/{settings.district_code}"
        "?geometria=true&extensio=true"
    )
    payload = client.get_json(
        url,
        settings.cache_dir / f"district_{settings.district_code}.json",
        "GeoBCN - límit de districte",
    )
    results = extract_results(payload, diagnostics, "district_boundary")
    if not results:
        return None
    try:
        geometry = shape(results[0]["geometria"])
    except (KeyError, TypeError, ValueError) as error:
        diagnostics.add("invalid_district_geometry", str(error), severity="error")
        return None
    write_geojson(
        settings.data_dir / "district.geojson",
        [geometry],
        {"name": "Eixample", "code": settings.district_code},
    )
    return geometry


def fetch_geometries(
    client: CachedClient,
    settings: Settings,
    blocks: list[Block],
    diagnostics: Diagnostics,
) -> dict[str, BaseGeometry]:
    geometries: dict[str, BaseGeometry] = {}
    for code in sorted({block.code for block in blocks}):
        url = f"{settings.urls['geobcn']}/illes/{code}?geometria=true&extensio=true"
        payload = client.get_json(
            url,
            settings.cache_dir / "geobcn" / "illes" / f"{code}.json",
            "GeoBCN - geometria d’illa",
        )
        results = extract_results(payload, diagnostics, f"block_{code}")
        matching = [
            result
            for result in results
            if str(result.get("districteId", "")).zfill(2) == settings.district_code
        ]
        if not matching:
            diagnostics.add(
                "geometry_not_found",
                f"No hi ha geometria del districte {settings.district_code} per al codi {code}",
                block_key=code,
                severity="error",
            )
            continue
        portions: list[BaseGeometry] = []
        for result in matching:
            try:
                geometry = shape(result["geometria"])
            except (KeyError, TypeError, ValueError) as error:
                diagnostics.add(
                    "invalid_block_geometry",
                    f"{code}: {error}",
                    block_key=code,
                    severity="error",
                )
                continue
            if not geometry.is_valid:
                geometry = make_valid(geometry)
                diagnostics.add(
                    "repaired_geometry",
                    f"Geometria reparada automàticament per al codi {code}",
                    block_key=code,
                )
            if not geometry.is_empty and geometry.area > 0:
                portions.append(geometry)
        if portions:
            geometries[code] = unary_union(portions)
            if len(portions) > 1:
                diagnostics.add(
                    "merged_portions",
                    f"S’han unit {len(portions)} porcions del codi {code}",
                    block_key=code,
                )
    return geometries


def attach_geometries(
    blocks: list[Block],
    geometries: dict[str, BaseGeometry],
    boundary: BaseGeometry | None,
    diagnostics: Diagnostics,
) -> None:
    for block in blocks:
        geometry = geometries.get(block.code)
        if geometry is None:
            block.issues.append("Geometria no disponible")
            continue
        block.geometry = geometry
        block.area_m2 = geometry.area
        point = geometry.centroid
        block.centroid = (point.x, point.y)
        if boundary is not None and not boundary.buffer(1).covers(geometry):
            message = "La geometria supera el límit del districte amb tolerància d’1 m"
            block.issues.append(message)
            diagnostics.add("outside_district", message, block_key=block.key, severity="warning")


def write_blocks(settings: Settings, blocks: list[Block], boundary: BaseGeometry | None) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    features = [block.to_feature() for block in blocks]
    collection = {
        "type": "FeatureCollection",
        "name": "Eixample",
        "crs": {"type": "name", "properties": {"name": "EPSG:25831"}},
        "features": features,
    }
    settings.blocks_geojson.write_text(json.dumps(collection, ensure_ascii=False), encoding="utf-8")
    with settings.blocks_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "key",
                "code",
                "neighborhood",
                "census_row",
                "area_m2",
                "centroid_x",
                "centroid_y",
                "issues",
            ]
        )
        for block in blocks:
            writer.writerow(
                [
                    block.key,
                    block.code,
                    block.neighborhood,
                    block.census_row,
                    block.area_m2,
                    block.centroid[0] if block.centroid else "",
                    block.centroid[1] if block.centroid else "",
                    " | ".join(block.issues),
                ]
            )


def load_blocks(settings: Settings) -> list[Block]:
    collection = json.loads(settings.blocks_geojson.read_text(encoding="utf-8"))
    blocks: list[Block] = []
    for feature in collection["features"]:
        properties = feature["properties"]
        geometry_data = feature.get("geometry")
        geometry = shape(geometry_data) if geometry_data is not None else None
        centroid = None
        if geometry is not None:
            point = geometry.centroid
            centroid = (point.x, point.y)
        blocks.append(
            Block(
                key=str(properties["key"]),
                code=str(properties["code"]),
                neighborhood=str(properties["neighborhood"]),
                census_row=int(properties["census_row"]),
                geometry=geometry,
                centroid=centroid,
                area_m2=(
                    float(properties["area_m2"]) if properties.get("area_m2") is not None else None
                ),
                issues=list(properties.get("issues", [])),
            )
        )
    return blocks


def extract_results(payload: Any, diagnostics: Diagnostics, context: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("estat") != "OK":
        diagnostics.add(
            "invalid_geobcn_response",
            f"Resposta no vàlida per a {context}",
            severity="error",
        )
        return []
    results = payload.get("resultats", [])
    if not isinstance(results, list):
        diagnostics.add(
            "invalid_geobcn_results", f"Resultats no vàlids per a {context}", severity="error"
        )
        return []
    return [result for result in results if isinstance(result, dict)]


def write_geojson(path: Path, geometries: list[BaseGeometry], properties: dict[str, Any]) -> None:
    from shapely.geometry import mapping

    path.parent.mkdir(parents=True, exist_ok=True)
    collection = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:25831"}},
        "features": [
            {
                "type": "Feature",
                "properties": properties,
                "geometry": mapping(geometry),
            }
            for geometry in geometries
        ],
    }
    path.write_text(json.dumps(collection, ensure_ascii=False), encoding="utf-8")
