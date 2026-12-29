from conftest import make_block, make_overlay

from eixample_map.config import Settings
from eixample_map.diagnostics import Diagnostics
from eixample_map.excel import render_excel
from eixample_map.html import render_html
from eixample_map.imagery import save_placeholder
from eixample_map.layout import compute_layout
from eixample_map.overlays import save_overlay
from eixample_map.validation import validate_outputs


def test_integral_validation_accepts_consistent_geographic_outputs(settings: Settings) -> None:
    blocks = [make_block("1", 0, 0), make_block("2", 133, 0)]
    diagnostics = Diagnostics()
    layout = compute_layout(settings, blocks, diagnostics)
    manifest = {block.key: save_placeholder(settings, block, "test") for block in blocks}
    overlay = make_overlay(settings)
    save_overlay(settings, overlay)
    render_excel(settings, blocks, layout, manifest, diagnostics, overlay)
    render_html(settings, blocks, layout, manifest, diagnostics, overlay)

    errors = validate_outputs(settings, blocks, layout, manifest, diagnostics)

    assert errors == []
    assert (settings.dist_dir / "validation.json").is_file()


def test_integral_validation_allows_shared_anchor_cells(settings: Settings) -> None:
    blocks = [make_block("1", 0, 0, 10), make_block("2", 20, 0, 10)]
    diagnostics = Diagnostics()
    layout = compute_layout(settings, blocks, diagnostics)
    manifest = {block.key: save_placeholder(settings, block, "test") for block in blocks}
    render_excel(settings, blocks, layout, manifest, diagnostics)
    render_html(settings, blocks, layout, manifest, diagnostics)

    errors = validate_outputs(settings, blocks, layout, manifest, diagnostics)

    assert layout.blocks[0].cell == layout.blocks[1].cell
    assert errors == []
