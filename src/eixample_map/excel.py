import json
from pathlib import Path
from typing import Any

import xlsxwriter
from PIL import Image
from xlsxwriter.workbook import Workbook
from xlsxwriter.worksheet import Worksheet

from .config import Settings
from .diagnostics import Diagnostics
from .imagery import ImageSet, load_manifest, save_placeholder
from .models import Block, Layout, LayoutBlock
from .overlays import OverlaySet


def render_excel(
    settings: Settings,
    blocks: list[Block],
    layout: Layout,
    manifest: dict[str, ImageSet] | None,
    diagnostics: Diagnostics,
    overlay: OverlaySet | None = None,
) -> Path:
    settings.dist_dir.mkdir(parents=True, exist_ok=True)
    output = settings.dist_dir / "eixample.xlsx"
    images = manifest if manifest is not None else load_manifest(settings)
    block_by_key = {block.key: block for block in blocks}
    workbook = xlsxwriter.Workbook(str(output))
    workbook.set_properties(
        {
            "title": "Mapa de l’Eixample illa per illa",
            "subject": "Retalls d’ortofoto amb posició, forma i escala geogràfiques",
            "author": "eixample-map",
            "comments": "Fonts: Ajuntament de Barcelona i ICGC, CC BY 4.0",
        }
    )
    formats = create_formats(workbook)
    map_sheet = workbook.add_worksheet("Mapa")
    fits_sheet = workbook.add_worksheet("Fitxes")
    sources_sheet = workbook.add_worksheet("Fonts")
    fitxa_rows = {item.block_key: index + 1 for index, item in enumerate(layout.blocks)}

    configure_map(map_sheet, layout, settings)
    configure_fitxes(fits_sheet, settings, formats)
    insert_map_background(map_sheet, layout, settings, overlay)
    for item in layout.blocks:
        block = block_by_key[item.block_key]
        image_set = images.get(item.block_key)
        if image_set is None:
            diagnostics.add(
                "missing_image_manifest",
                "No hi ha imatge al manifest; s’ha creat un marcador",
                block_key=item.block_key,
                severity="error",
            )
            image_set = save_placeholder(settings, block, "missing_manifest")
        fitxa_row = fitxa_rows[item.block_key]
        with Image.open(image_set.thumb_png) as source_image:
            source_width, source_height = source_image.size
        desired_width = item.width_units * settings.cell_px
        desired_height = item.height_units * settings.cell_px
        tooltip = f"Illa {block.code} · {block.neighborhood} · clic per obrir la fitxa"
        if item.status != "ok":
            tooltip += f" · {item.status}"
        map_sheet.insert_image(
            item.row,
            item.col,
            str(image_set.thumb_png),
            {
                "x_offset": (item.x_units - item.col) * settings.cell_px,
                "y_offset": (item.y_units - item.row) * settings.cell_px,
                "x_scale": desired_width / source_width,
                "y_scale": desired_height / source_height,
                "object_position": 2,
                "description": f"Illa {block.code}, {block.neighborhood}",
                "url": f"internal:'Fitxes'!A{fitxa_row + 1}",
                "tip": tooltip,
            },
        )
        write_fitxa(
            fits_sheet,
            fitxa_row,
            block,
            item,
            image_set,
            settings,
            formats,
        )

    insert_map_annotations(map_sheet, layout, settings)
    write_sources(sources_sheet, settings, layout, diagnostics, formats)
    map_sheet.activate()
    map_sheet.set_selection(0, 0, 0, 0)
    workbook.close()
    diagnostics.set_metric("excel_bytes", output.stat().st_size)
    diagnostics.set_metric("excel_images", len(layout.blocks) * 2 + (1 if overlay else 0))
    return output


def insert_map_background(
    sheet: Worksheet,
    layout: Layout,
    settings: Settings,
    overlay: OverlaySet | None,
) -> None:
    cell = settings.cell_px
    sea_y = float(layout.metrics["sea_y_units"]) * cell
    sea_height = float(layout.metrics["sea_height_units"]) * cell
    main_width = float(layout.metrics["main_width_units"]) * cell
    sheet.insert_textbox(
        0,
        0,
        "MAR MEDITERRANI\nBanda orientativa",
        {
            "y_offset": sea_y,
            "width": max(1, round(main_width)),
            "height": max(1, round(sea_height)),
            "object_position": 2,
            "fill": {"color": "#DCEEF5"},
            "line": {"none": True},
            "font": {"name": "Arial", "size": 16, "bold": True, "color": "#2C5F73"},
            "align": {"vertical": "middle", "horizontal": "center", "text": "center"},
            "description": "Mar Mediterrani a la part inferior, com a referència d’orientació",
        },
    )
    if overlay is None:
        return
    land_width = main_width
    land_height = float(layout.metrics["land_height_units"]) * cell
    sheet.insert_image(
        0,
        0,
        str(overlay.streets_png),
        {
            "x_scale": land_width / overlay.width_px,
            "y_scale": land_height / overlay.height_px,
            "object_position": 2,
            "description": "Retolació oficial dels carrers de Barcelona",
        },
    )


def insert_map_annotations(sheet: Worksheet, layout: Layout, settings: Settings) -> None:
    cell = settings.cell_px
    for label in layout.labels:
        row = max(0, int(label.y_units))
        col = max(0, int(label.x_units))
        is_neighborhood = label.kind == "neighborhood"
        sheet.insert_textbox(
            row,
            col,
            label.text.upper() if is_neighborhood else label.text,
            {
                "x_offset": max(0, (label.x_units - col) * cell - 70),
                "y_offset": max(0, (label.y_units - row) * cell - 12),
                "width": 180 if is_neighborhood else 140,
                "height": 30,
                "object_position": 2,
                "fill": {"color": "#FFFFFF", "transparency": 25},
                "line": {"none": True},
                "font": {
                    "name": "Arial",
                    "size": 10 if is_neighborhood else 9,
                    "bold": True,
                    "color": "#17324D",
                },
                "align": {"vertical": "middle", "horizontal": "center"},
            },
        )
    main_width = float(layout.metrics["main_width_units"]) * cell
    sea_y = float(layout.metrics["sea_y_units"]) * cell
    north_angle = float(layout.metrics["north_angle"]) % 360
    arrows = ("↑", "↗", "→", "↘", "↓", "↙", "←", "↖")
    arrow = arrows[round(north_angle / 45) % 8]
    sheet.insert_textbox(
        0,
        0,
        f"N\n{arrow}\n{north_angle:.1f}°",
        {
            "x_offset": max(0, main_width - 180),
            "y_offset": 16,
            "width": 74,
            "height": 100,
            "object_position": 2,
            "fill": {"color": "#FFFFFF", "transparency": 15},
            "line": {"none": True},
            "font": {"name": "Arial", "size": 16, "bold": True, "color": "#17324D"},
            "align": {"vertical": "middle", "horizontal": "center", "text": "center"},
            "description": f"Nord geogràfic real: {north_angle:.1f}° des de dalt en sentit horari",
        },
    )
    scale_m = float(layout.metrics["scale_bar_m"])
    grid = float(layout.metrics["grid_meters"])
    scale_width = scale_m / grid * cell
    sheet.insert_textbox(
        0,
        0,
        f"0 ─── {scale_m:.0f} m",
        {
            "x_offset": 16,
            "y_offset": max(0, sea_y - 46),
            "width": max(80, round(scale_width + 100)),
            "height": 34,
            "object_position": 2,
            "fill": {"color": "#FFFFFF", "transparency": 20},
            "line": {"none": True},
            "font": {"name": "Arial", "size": 10, "color": "#17324D"},
            "align": {"vertical": "middle", "horizontal": "left"},
            "description": f"Escala gràfica: {scale_m:.0f} metres",
        },
    )


def create_formats(workbook: Workbook) -> dict[str, Any]:
    return {
        "title": workbook.add_format(
            {"font_name": "Arial", "font_size": 18, "bold": True, "font_color": "#17324D"}
        ),
        "header": workbook.add_format(
            {
                "font_name": "Arial",
                "font_size": 10,
                "bold": True,
                "font_color": "#FFFFFF",
                "bg_color": "#17324D",
                "border": 1,
                "border_color": "#D5DDE5",
                "valign": "vcenter",
            }
        ),
        "text": workbook.add_format({"font_name": "Arial", "font_size": 10, "valign": "top"}),
        "wrap": workbook.add_format(
            {"font_name": "Arial", "font_size": 10, "text_wrap": True, "valign": "top"}
        ),
        "small": workbook.add_format(
            {"font_name": "Arial", "font_size": 9, "font_color": "#5B6570"}
        ),
        "number": workbook.add_format({"font_name": "Arial", "font_size": 10, "num_format": "0.0"}),
        "link": workbook.add_format(
            {
                "font_name": "Arial",
                "font_size": 10,
                "font_color": "#0563C1",
                "underline": True,
            }
        ),
        "warning": workbook.add_format(
            {
                "font_name": "Arial",
                "font_size": 10,
                "bg_color": "#FFF2CC",
                "font_color": "#7F6000",
            }
        ),
    }


def configure_map(sheet: Worksheet, layout: Layout, settings: Settings) -> None:
    sheet.hide_gridlines(2)
    width_px = layout.width_units * settings.cell_px
    height_px = layout.height_units * settings.cell_px
    zoom = max(10, min(100, round(min(1200 / width_px, 760 / height_px) * 100)))
    sheet.set_zoom(zoom)
    sheet.set_tab_color("#17324D")
    for index, size in enumerate(layout.column_sizes_units):
        sheet.set_column_pixels(index, index, max(1, round(size * settings.cell_px)))
    for index, size in enumerate(layout.row_sizes_units):
        sheet.set_row_pixels(index, max(1, round(size * settings.cell_px)))


def configure_fitxes(sheet: Worksheet, settings: Settings, formats: dict[str, Any]) -> None:
    sheet.hide_gridlines(2)
    sheet.set_tab_color("#4E7A96")
    sheet.freeze_panes(1, 0)
    sheet.set_column("A:A", 14)
    sheet.set_column("B:B", 30)
    sheet.set_column("C:C", 12)
    sheet.set_column("D:D", 20)
    sheet.set_column("E:E", 18)
    sheet.set_column_pixels(5, 5, settings.large_px + 16)
    sheet.set_column("G:G", 20)
    headers = ["Codi", "Barri", "Ancoratge", "Estat", "Mides (cel·les)", "Foto", "Mapa"]
    for column, header in enumerate(headers):
        sheet.write(0, column, header, formats["header"])
    sheet.set_row_pixels(0, 26)


def write_fitxa(
    sheet: Worksheet,
    row: int,
    block: Block,
    item: LayoutBlock,
    image_set: ImageSet,
    settings: Settings,
    formats: dict[str, Any],
) -> None:
    sheet.set_row_pixels(row, min(settings.large_px + 8, 540))
    sheet.write_string(row, 0, block.code, formats["text"])
    sheet.write_string(row, 1, block.neighborhood, formats["text"])
    sheet.write_string(row, 2, item.cell, formats["text"])
    status_format = formats["warning"] if item.status != "ok" else formats["text"]
    sheet.write_string(row, 3, item.status, status_format)
    sheet.write_string(row, 4, f"{item.width_units:.2f} × {item.height_units:.2f}", formats["text"])
    sheet.insert_image(
        row,
        5,
        str(image_set.large_jpg),
        {
            "x_offset": 8,
            "y_offset": 4,
            "object_position": 2,
            "description": f"Foto ampliada de l’illa {block.code}",
        },
    )
    sheet.write_url(
        row,
        6,
        f"internal:'Mapa'!{item.cell}",
        formats["link"],
        string="Torna al mapa",
    )


def write_sources(
    sheet: Worksheet,
    settings: Settings,
    layout: Layout,
    diagnostics: Diagnostics,
    formats: dict[str, Any],
) -> None:
    sheet.hide_gridlines(2)
    sheet.set_column("A:A", 28)
    sheet.set_column("B:B", 95)
    sheet.set_column("C:C", 22)
    sheet.write("A1", "Fonts i notes del mapa", formats["title"])
    sheet.write("A3", "Ús", formats["header"])
    sheet.write(
        "B3",
        "Fes clic a una illa per obrir la fitxa. Arrossega la imatge per moure-la "
        "i utilitza els controls d’Excel per redimensionar-la.",
        formats["wrap"],
    )
    sheet.write("A4", "Important", formats["header"])
    sheet.write(
        "B4",
        "Les peces conserven la posició, la forma i l’escala reals; poden ocupar "
        "fraccions o diverses cel·les. Les fitxes usen JPEG optimitzat i el mapa "
        "PNG amb transparència.",
        formats["wrap"],
    )
    sheet.write("A5", "Gir aplicat", formats["header"])
    sheet.write_number("B5", layout.angle_degrees, formats["number"])
    sheet.write("A6", "Mida de cel·la (px)", formats["header"])
    sheet.write_number("B6", settings.cell_px, formats["number"])
    sheet.write("A7", "Mar i escala", formats["header"])
    sheet.write(
        "B7",
        "El mar és una banda orientativa a la part inferior; l’Eixample no arriba al litoral. "
        f"Una cel·la representa {settings.grid_meters:.0f} m i la fletxa indica el nord real.",
        formats["wrap"],
    )
    sheet.write("A8", "Font", formats["header"])
    sheet.write("B8", "URL", formats["header"])
    sheet.write("C8", "Llicència", formats["header"])
    metadata = load_metadata(settings)
    for row, item in enumerate(metadata, start=8):
        sheet.write(row, 0, str(item.get("source", "")), formats["wrap"])
        url = str(item.get("url", ""))
        if url:
            sheet.write_url(row, 1, url, formats["link"], string=url)
        sheet.write(row, 2, str(item.get("license", "")), formats["text"])
    metrics_row = 10 + len(metadata)
    sheet.write(metrics_row, 0, "Mètrica", formats["header"])
    sheet.write(metrics_row, 1, "Valor", formats["header"])
    for row, (key, value) in enumerate(layout.metrics.items(), start=metrics_row + 1):
        sheet.write(row, 0, key, formats["text"])
        if isinstance(value, (int, float)):
            sheet.write_number(row, 1, value, formats["number"])
        else:
            sheet.write(row, 1, str(value), formats["text"])
    diagnostics_row = metrics_row + len(layout.metrics) + 2
    sheet.write(diagnostics_row, 0, "Incidències", formats["header"])
    sheet.write_number(diagnostics_row, 1, len(diagnostics.issues), formats["number"])
    sheet.write(
        diagnostics_row + 1,
        0,
        "Consulta dist/eixample_diagnostics.html per al detall.",
        formats["small"],
    )


def load_metadata(settings: Settings) -> list[dict[str, Any]]:
    if not settings.metadata_path.is_file():
        return []
    payload = json.loads(settings.metadata_path.read_text(encoding="utf-8"))
    return [item for item in payload if isinstance(item, dict)]
