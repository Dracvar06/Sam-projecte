import json
from pathlib import Path

import pytest
from conftest import make_block, make_overlay

from eixample_map.config import Settings
from eixample_map.diagnostics import Diagnostics
from eixample_map.html import render_html
from eixample_map.imagery import save_placeholder
from eixample_map.layout import compute_layout


def drag_block(page, key: str, dx: float, dy: float):
    element = page.locator(f'.block[data-key="{key}"]')
    element.scroll_into_view_if_needed()
    box = element.bounding_box()
    assert box is not None
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=6)
    page.mouse.up()
    return page.evaluate("key => window.eixampleMap.positions[key]", key)


def drag_between(page, source_key: str, target_key: str) -> None:
    source = page.locator(f'.block[data-key="{source_key}"]')
    target = page.locator(f'.block[data-key="{target_key}"]')
    source.scroll_into_view_if_needed()
    source_box = source.bounding_box()
    target_box = target.bounding_box()
    assert source_box is not None and target_box is not None
    page.mouse.move(
        source_box["x"] + source_box["width"] / 2,
        source_box["y"] + source_box["height"] / 2,
    )
    page.mouse.down()
    page.mouse.move(
        target_box["x"] + target_box["width"] / 2,
        target_box["y"] + target_box["height"] / 2,
        steps=8,
    )
    assert "swap-target" in (target.get_attribute("class") or "")
    page.mouse.up()


def center(position) -> tuple[float, float]:
    return position["x"] + position["width"] / 2, position["y"] + position["height"] / 2


def make_output(settings: Settings, overlay: bool = False) -> Path:
    blocks = [make_block("1", 0, 0), make_block("2", 133, 0)]
    diagnostics = Diagnostics()
    layout = compute_layout(settings, blocks, diagnostics)
    manifest = {block.key: save_placeholder(settings, block, "test") for block in blocks}
    return render_html(
        settings,
        blocks,
        layout,
        manifest,
        diagnostics,
        make_overlay(settings) if overlay else None,
    )


def test_chrome_free_drag_swap_and_restore(settings: Settings) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome.is_file():
        pytest.skip("Chrome no disponible")
    output = make_output(settings, overlay=True)
    errors: list[str] = []

    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=str(chrome),
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(accept_downloads=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(output.as_uri(), wait_until="load")
        page.locator(".block").first.wait_for()
        assert page.locator(".block").count() == 2
        assert page.locator("#snap").count() == 0
        assert "sud" not in page.locator("#sea").text_content().lower()
        original = {
            key: page.evaluate("key => window.eixampleMap.initial[key]", key) for key in ("1", "2")
        }

        visible = page.locator(".map-label.neighborhood:visible").count()
        page.locator("#neighborhoods").click()
        assert page.locator(".map-label.neighborhood:visible").count() == 0
        page.locator("#neighborhoods").click()
        assert page.locator(".map-label.neighborhood:visible").count() == visible

        page.evaluate("window.eixampleMap.setZoom(0.5)")
        box = page.locator("#board-scroll").bounding_box()
        assert box is not None
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.keyboard.down("Control")
        try:
            page.mouse.wheel(0, -120)
        finally:
            page.keyboard.up("Control")
        page.wait_for_timeout(100)
        assert page.evaluate("window.eixampleMap.getZoom()") > 0.5

        page.evaluate("window.eixampleMap.setZoom(1)")
        moved = drag_block(page, "1", -40, -20)
        assert moved["x"] == pytest.approx(original["1"]["x"] - 40)
        assert moved["y"] == pytest.approx(original["1"]["y"] - 20)
        page.locator('.block[data-key="1"]').press("Enter")
        assert page.locator("#fitxa-code").text_content() == "00001"
        page.locator("#fitxa-restore").click()
        assert page.evaluate("key => window.eixampleMap.positions[key]", "1") == original["1"]

        drag_between(page, "1", "2")
        first = page.evaluate("key => window.eixampleMap.positions[key]", "1")
        second = page.evaluate("key => window.eixampleMap.positions[key]", "2")
        assert center(first) == pytest.approx(center(original["2"]))
        assert center(second) == pytest.approx(center(original["1"]))
        assert first["width"] == original["1"]["width"]
        assert second["width"] == original["2"]["width"]
        assert page.locator(".swap-target").count() == 0

        page.locator('.block[data-key="1"]').focus()
        page.locator('.block[data-key="1"]').press("r")
        page.locator('.block[data-key="2"]').focus()
        page.locator('.block[data-key="2"]').press("r")
        assert page.evaluate("key => window.eixampleMap.positions[key]", "1") == original["1"]
        assert page.evaluate("key => window.eixampleMap.positions[key]", "2") == original["2"]

        with page.expect_download() as download_info:
            page.locator("#export").click()
        exported_path = download_info.value.path()
        assert exported_path is not None
        exported = json.loads(Path(exported_path).read_text(encoding="utf-8"))
        assert exported["version"] == 2
        assert errors == []
        browser.close()


def test_firefox_swap_and_restore(settings: Settings) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")
    output = make_output(settings)
    errors: list[str] = []

    with sync_api.sync_playwright() as playwright:
        browser = playwright.firefox.launch(headless=True)
        page = browser.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(output.as_uri(), wait_until="load")
        page.locator(".block").first.wait_for()
        page.evaluate("window.eixampleMap.setZoom(1)")
        original = {
            key: page.evaluate("key => window.eixampleMap.initial[key]", key) for key in ("1", "2")
        }

        drag_between(page, "1", "2")
        first = page.evaluate("key => window.eixampleMap.positions[key]", "1")
        second = page.evaluate("key => window.eixampleMap.positions[key]", "2")
        assert center(first) == pytest.approx(center(original["2"]))
        assert center(second) == pytest.approx(center(original["1"]))
        page.locator('.block[data-key="1"]').focus()
        page.locator('.block[data-key="1"]').press("r")
        page.locator('.block[data-key="2"]').focus()
        page.locator('.block[data-key="2"]').press("r")
        assert page.evaluate("key => window.eixampleMap.positions[key]", "1") == original["1"]
        assert page.evaluate("key => window.eixampleMap.positions[key]", "2") == original["2"]
        assert errors == []
        browser.close()
