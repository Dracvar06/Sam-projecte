import zipfile

from conftest import make_block, make_overlay
from openpyxl import load_workbook

from eixample_map.config import Settings
from eixample_map.diagnostics import Diagnostics
from eixample_map.excel import render_excel
from eixample_map.imagery import save_placeholder
from eixample_map.layout import compute_layout


def test_excel_contains_geographic_map_fitxes_and_internal_links(settings: Settings) -> None:
    blocks = [make_block("1", 0, 0), make_block("2", 133, 0)]
    layout = compute_layout(settings, blocks, Diagnostics())
    manifest = {block.key: save_placeholder(settings, block, "test") for block in blocks}
    diagnostics = Diagnostics()
    overlay = make_overlay(settings)

    output = render_excel(settings, blocks, layout, manifest, diagnostics, overlay)

    assert output == settings.dist_dir / "eixample.xlsx"
    assert output.is_file()
    workbook = load_workbook(output, read_only=True)
    assert workbook.sheetnames == ["Mapa", "Fitxes", "Fonts"]
    workbook.close()
    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
        assert not any("vbaProject" in name for name in names)
        media = [name for name in names if name.startswith("xl/media/")]
        assert len(media) >= 3
        xml = "".join(
            archive.read(name).decode("utf-8", errors="ignore")
            for name in names
            if name.endswith((".xml", ".rels"))
        )
        assert "Fitxes" in xml
        assert "hlinkClick" in xml
        assert xml.count("<xdr:pic") == 5
        assert "MAR MEDITERRANI" in xml
        assert "· sud" not in xml
        assert "Nord geogràfic real" in xml
        assert "<f>" not in xml
