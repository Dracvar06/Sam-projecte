from io import BytesIO

from conftest import make_block
from PIL import Image
from shapely.geometry import Polygon

from eixample_map.config import Settings
from eixample_map.diagnostics import Diagnostics
from eixample_map.imagery import create_mask, generate_block_image, save_derivatives
from eixample_map.layout import compute_layout


def test_mask_preserves_chamfer_and_transparency(settings: Settings) -> None:
    geometry = Polygon([(0, 0), (100, 0), (100, 75), (75, 100), (0, 100)])
    size = (settings.master_px, settings.master_px)
    scale = settings.master_px / 100

    mask = create_mask(geometry, geometry.bounds, scale, 0, 0, size)

    assert mask.getpixel((settings.master_px // 2, settings.master_px // 2)) == 255
    assert mask.getpixel((settings.master_px - 1, settings.master_px - 1)) == 0


def test_derivatives_have_expected_formats_and_variable_sizes(settings: Settings) -> None:
    image = Image.new("RGBA", (120, 80), (255, 0, 0, 255))

    result = save_derivatives(
        settings,
        "1",
        image,
        "ok",
        thumb_size=(60, 40),
        fitxa_max=100,
    )

    for path, expected in (
        (result.thumb_png, (60, 40)),
        (result.large_jpg, (100, 67)),
        (result.thumb_webp, (60, 40)),
        (result.large_webp, (100, 67)),
        (settings.images_dir / "master" / "1.png", (120, 80)),
    ):
        with Image.open(path) as derived:
            assert derived.size == expected


def test_wms_crop_aligns_image_and_mask_at_common_scale(settings: Settings) -> None:
    class FakeClient:
        def get(self, url, cache_path, source, license_name):
            assert "CRS=EPSG%3A25831" in url
            assert "BBOX=" in url
            buffer = BytesIO()
            Image.new("RGB", (256, 256), (255, 0, 0)).save(buffer, format="PNG")
            return buffer.getvalue()

    block = make_block("1", 50, 50, 100)
    block.geometry = Polygon([(0, 0), (100, 0), (100, 75), (75, 100), (0, 100)])
    block.centroid = (50, 50)
    diagnostics = Diagnostics()
    layout = compute_layout(settings, [block], diagnostics)
    item = layout.blocks[0]

    result = generate_block_image(
        settings,
        FakeClient(),
        block,
        layout,
        item,
        diagnostics,
    )

    expected_size = (
        max(1, round(item.width_units * settings.cell_px)),
        max(1, round(item.height_units * settings.cell_px)),
    )
    with Image.open(result.thumb_png) as image:
        rgba = image.convert("RGBA")
        assert rgba.size == expected_size
        assert rgba.getpixel((rgba.width // 2, rgba.height // 2)) == (255, 0, 0, 255)
        corners = (
            (0, 0),
            (rgba.width - 1, 0),
            (0, rgba.height - 1),
            (rgba.width - 1, rgba.height - 1),
        )
        assert any(rgba.getpixel(point)[3] == 0 for point in corners)
