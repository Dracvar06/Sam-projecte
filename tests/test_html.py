import json
import re
import shutil
import subprocess

from conftest import make_block, make_overlay

from eixample_map.config import Settings
from eixample_map.diagnostics import Diagnostics
from eixample_map.html import render_html
from eixample_map.imagery import save_placeholder
from eixample_map.layout import compute_layout


def test_html_is_self_contained_and_has_valid_javascript(settings: Settings, tmp_path) -> None:
    blocks = [make_block("1", 0, 0), make_block("2", 133, 0)]
    diagnostics = Diagnostics()
    layout = compute_layout(settings, blocks, diagnostics)
    manifest = {block.key: save_placeholder(settings, block, "test") for block in blocks}
    overlay = make_overlay(settings)

    output = render_html(settings, blocks, layout, manifest, diagnostics, overlay)
    document = output.read_text(encoding="utf-8")

    assert output == settings.dist_dir / "eixample.html"
    assert "__DATA_JSON__" not in document
    assert "__ROTATION__" not in document
    assert "data:image/webp;base64," in document
    assert "pointerdown" in document
    assert "localStorage" in document
    assert "exportState" in document
    assert "importState" in document
    assert 'id="zoom-fit"' in document
    assert 'id="neighborhoods"' in document
    assert 'id="fitxa-restore"' in document
    assert 'id="snap"' not in document
    assert "function updateSwapTarget()" in document
    assert "function restoreBlock(key)" in document
    assert "function snapCoordinate" not in document
    assert "function zoomAt(clientX, clientY, factor)" in document
    assert "Banda orientativa · sud" not in document
    assert 'north.id = "north-arrow"' in document
    match = re.search(r"const DATA = (.*?);\nconst board", document, re.DOTALL)
    assert match is not None
    payload = json.loads(match.group(1))
    assert payload["version"] == 2
    assert len(payload["blocks"]) == 2
    assert all("row" in block and "col" in block for block in payload["blocks"])
    assert all(block["width"] > 0 and block["height"] > 0 for block in payload["blocks"])
    assert all(block["thumb"].startswith("data:image/webp") for block in payload["blocks"])
    assert payload["overlay"]["src"].startswith("data:image/webp;base64,")
    assert payload["sea"]["y"] >= payload["landHeight"]
    assert payload["labels"]
    script = re.search(r"<script>(.*?)</script>", document, re.DOTALL)
    assert script is not None
    node = shutil.which("node")
    if node:
        script_path = tmp_path / "eixample.js"
        script_path.write_text(script.group(1), encoding="utf-8")
        result = subprocess.run(
            [node, "--check", str(script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
