import json
import math
import re
import shutil
import subprocess
import zipfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree

from openpyxl import load_workbook
from PIL import Image

from .config import Settings
from .diagnostics import Diagnostics
from .imagery import ImageSet
from .layout import to_screen_geometry
from .models import Block, Layout
from .overlays import load_overlay


def validate_outputs(
    settings: Settings,
    blocks: list[Block],
    layout: Layout,
    manifest: dict[str, ImageSet],
    diagnostics: Diagnostics,
) -> list[str]:
    errors: list[str] = []

    def fail(code: str, message: str) -> None:
        errors.append(message)
        diagnostics.add(code, message, severity="error")

    block_keys = [block.key for block in blocks]
    if len(block_keys) != len(set(block_keys)):
        fail("validation_duplicate_blocks", "Hi ha claus duplicades al cens normalitzat")
    block_by_key = {block.key: block for block in blocks}
    layout_by_key = {item.block_key: item for item in layout.blocks}
    layout_counts = Counter(item.block_key for item in layout.blocks)
    for key in block_keys:
        if layout_counts[key] != 1:
            fail(
                "validation_layout_coverage",
                f"{key} apareix {layout_counts[key]} vegades a la quadrícula",
            )
    if len(layout.row_sizes_units) != layout.row_count:
        fail("validation_row_sizes", "Les mides de files no coincideixen amb el recompte")
    if len(layout.column_sizes_units) != layout.column_count:
        fail("validation_column_sizes", "Les mides de columnes no coincideixen amb el recompte")
    grid = float(layout.metrics["grid_meters"])
    origin_x = float(layout.metrics["origin_x"])
    origin_y = float(layout.metrics["origin_y"])
    for item in layout.blocks:
        if not (0 <= item.row < layout.row_count and 0 <= item.col < layout.column_count):
            fail(
                "validation_cell_bounds",
                f"{item.block_key} queda fora de la quadrícula a {item.cell}",
            )
        values = (item.x_units, item.y_units, item.width_units, item.height_units)
        if not all(math.isfinite(value) for value in values):
            fail("validation_nonfinite_position", f"{item.block_key} té coordenades no finites")
            continue
        if min(item.x_units, item.y_units) < 0 or min(item.width_units, item.height_units) <= 0:
            fail("validation_invalid_dimensions", f"{item.block_key} té posició o mides no vàlides")
        if (
            item.x_units + item.width_units > layout.width_units + 1e-6
            or item.y_units + item.height_units > layout.height_units + 1e-6
        ):
            fail("validation_geographic_bounds", f"{item.block_key} supera els límits del mapa")
        if item.block_key not in manifest:
            fail(
                "validation_missing_manifest",
                f"Falta la imatge de {item.block_key} al manifest",
            )
        block = block_by_key.get(item.block_key)
        if block is None or block.geometry is None:
            continue
        geometry = to_screen_geometry(block.geometry, layout.angle_degrees)
        min_x, min_y, max_x, max_y = geometry.bounds
        expected = (
            (min_x - origin_x) / grid,
            (min_y - origin_y) / grid,
            max(0.01, (max_x - min_x) / grid),
            max(0.01, (max_y - min_y) / grid),
        )
        if not all(
            math.isclose(actual, wanted, rel_tol=1e-9, abs_tol=1e-6)
            for actual, wanted in zip(values, expected, strict=True)
        ):
            fail(
                "validation_geographic_position",
                f"{item.block_key} no conserva la posició i la mida geogràfiques",
            )

    for key, image_set in manifest.items():
        layout_item = layout_by_key.get(key)
        dimensions: dict[Path, tuple[int, int]] = {}
        for path in (
            image_set.thumb_png,
            image_set.large_jpg,
            image_set.thumb_webp,
            image_set.large_webp,
        ):
            if not path.is_file():
                fail("validation_missing_image", f"No existeix {path}")
                continue
            try:
                with Image.open(path) as image:
                    dimensions[path] = image.size
                    image.verify()
            except OSError as error:
                fail("validation_invalid_image", f"{path}: {error}")
        if image_set.thumb_png in dimensions and image_set.thumb_webp in dimensions:
            if dimensions[image_set.thumb_png] != dimensions[image_set.thumb_webp]:
                fail("validation_thumb_mismatch", f"Les miniatures de {key} difereixen")
        if image_set.large_jpg in dimensions and image_set.large_webp in dimensions:
            if dimensions[image_set.large_jpg] != dimensions[image_set.large_webp]:
                fail("validation_large_mismatch", f"Les fitxes de {key} difereixen")
        if layout_item is not None and image_set.status == "ok":
            expected_thumb = (
                max(1, round(layout_item.width_units * settings.cell_px)),
                max(1, round(layout_item.height_units * settings.cell_px)),
            )
            for path in (image_set.thumb_png, image_set.thumb_webp):
                if path in dimensions and dimensions[path] != expected_thumb:
                    fail(
                        "validation_image_size",
                        f"{path} té {dimensions[path]}, s’esperava {expected_thumb}",
                    )
        else:
            expected_thumb = (settings.thumb_px, settings.thumb_px)
            for path in (image_set.thumb_png, image_set.thumb_webp):
                if path in dimensions and dimensions[path] != expected_thumb:
                    fail(
                        "validation_placeholder_size",
                        f"{path} té {dimensions[path]}, s’esperava {expected_thumb}",
                    )
        for path in (image_set.large_jpg, image_set.large_webp):
            if path not in dimensions:
                continue
            size = dimensions[path]
            if max(size) != settings.large_px or min(size) < 1:
                fail(
                    "validation_fitxa_size",
                    f"{path} té {size}; el costat major ha de ser {settings.large_px}",
                )
            if image_set.status != "ok" and size != (settings.large_px, settings.large_px):
                fail("validation_placeholder_fitxa", f"{path} ha de ser quadrat")

    excel_path = settings.dist_dir / "eixample.xlsx"
    if not excel_path.is_file():
        fail("validation_missing_excel", "Falta dist/eixample.xlsx")
    else:
        overlay = load_overlay(settings)
        validate_excel(
            excel_path,
            len(layout.blocks),
            fail,
            expected_overlays=1 if overlay else 0,
        )
    html_path = settings.dist_dir / "eixample.html"
    if not html_path.is_file():
        fail("validation_missing_html", "Falta dist/eixample.html")
    else:
        validate_html(html_path, len(layout.blocks), settings, fail)

    diagnostics.set_metric("validation_errors", len(errors))
    diagnostics.set_metric("validated_blocks", len(blocks))
    report = {
        "errors": errors,
        "error_count": len(errors),
        "blocks": len(blocks),
        "layout_blocks": len(layout.blocks),
        "images": len(manifest),
    }
    settings.dist_dir.mkdir(parents=True, exist_ok=True)
    (settings.dist_dir / "validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return errors


def validate_excel(
    path: Path,
    expected_blocks: int,
    fail: Callable[[str, str], None],
    expected_overlays: int = 0,
) -> None:
    try:
        workbook = load_workbook(path, read_only=True)
        if workbook.sheetnames != ["Mapa", "Fitxes", "Fonts"]:
            fail("validation_excel_sheets", f"Fulls inesperats: {workbook.sheetnames}")
        workbook.close()
    except Exception as error:
        fail("validation_excel_open", f"No s’ha pogut obrir l’Excel: {error}")
        return
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if any("vbaProject" in name for name in names):
            fail("validation_excel_macros", "L’Excel conté macros")
        if any(name.startswith("xl/externalLinks/") for name in names):
            fail("validation_excel_external", "L’Excel conté enllaços externs de llibre")
        picture_count = 0
        hyperlink_count = 0
        for name in names:
            if not name.endswith((".xml", ".rels")):
                continue
            content = archive.read(name)
            text = content.decode("utf-8", errors="ignore")
            hyperlink_count += text.count("hlinkClick")
            if name.startswith("xl/drawings/drawing") and name.endswith(".xml"):
                root = ElementTree.fromstring(content)
                picture_count += len(
                    root.findall(
                        ".//{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}pic"
                    )
                )
            if name.startswith("xl/worksheets/sheet") and re.search(r"<f(?:\s|>)", text):
                fail("validation_excel_formula", f"Fórmula inesperada a {name}")
        expected_pictures = expected_blocks * 2 + expected_overlays
        if picture_count != expected_pictures:
            fail(
                "validation_excel_pictures",
                f"Hi ha {picture_count} imatges; s’esperaven {expected_pictures}",
            )
        if hyperlink_count < expected_blocks:
            fail(
                "validation_excel_links",
                f"Hi ha {hyperlink_count} enllaços d’imatge; s’esperaven almenys {expected_blocks}",
            )


def validate_html(
    path: Path,
    expected_blocks: int,
    settings: Settings,
    fail: Callable[[str, str], None],
) -> None:
    document = path.read_text(encoding="utf-8")
    for placeholder in ("__DATA_JSON__", "__ROTATION__", "__DIAGNOSTICS__", "__SOURCES__"):
        if placeholder in document:
            fail("validation_html_placeholder", f"Queda el marcador {placeholder}")
    match = re.search(r"const DATA = (.*?);\nconst board", document, re.DOTALL)
    if match is None:
        fail("validation_html_data", "No s’ha trobat el payload JSON")
        return
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as error:
        fail("validation_html_json", str(error))
        return
    if payload.get("version") != 2:
        fail("validation_html_version", "El payload HTML no és de versió 2")
    if len(payload.get("blocks", [])) != expected_blocks:
        fail(
            "validation_html_coverage",
            f"L’HTML té {len(payload.get('blocks', []))} illes; s’esperaven {expected_blocks}",
        )
    for block in payload.get("blocks", []):
        for key in ("thumb", "large"):
            if not str(block.get(key, "")).startswith("data:image/webp;base64,"):
                fail(
                    "validation_html_image",
                    f"Imatge {key} no incrustada per a {block.get('key')}",
                )
        try:
            width = float(block["width"])
            height = float(block["height"])
        except (KeyError, TypeError, ValueError):
            fail("validation_html_dimensions", f"Mides absents per a {block.get('key')}")
            continue
        if width <= 0 or height <= 0 or not math.isfinite(width + height):
            fail("validation_html_dimensions", f"Mides no vàlides per a {block.get('key')}")
    overlay = payload.get("overlay")
    if overlay is not None and not str(overlay.get("src", "")).startswith(
        "data:image/webp;base64,"
    ):
        fail("validation_html_overlay", "La retolació no està incrustada")
    if "connect-src 'none'" not in document:
        fail("validation_html_csp", "Falta la restricció CSP de connexió")
    if re.search(r"<script[^>]+src=", document, re.IGNORECASE):
        fail("validation_html_external_script", "Hi ha un script extern")
    if "fetch(" in document or "XMLHttpRequest" in document:
        fail("validation_html_network", "L’HTML conté una crida de xarxa")
    script = re.search(r"<script>(.*?)</script>", document, re.DOTALL)
    node = shutil.which("node")
    if script and node:
        script_path = settings.dist_dir / ".validation-script.js"
        script_path.write_text(script.group(1), encoding="utf-8")
        result = subprocess.run(
            [node, "--check", str(script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        script_path.unlink(missing_ok=True)
        if result.returncode != 0:
            fail("validation_html_javascript", result.stderr.strip())
