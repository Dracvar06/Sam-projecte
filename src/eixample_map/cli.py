import argparse
import json
from collections.abc import Callable
from pathlib import Path

from .config import Settings
from .data import fetch_all, load_blocks
from .diagnostics import Diagnostics
from .excel import render_excel
from .html import render_html
from .imagery import generate_images, load_manifest
from .layout import compute_layout, load_layout, save_layout
from .overlays import generate_overlays, load_overlay
from .validation import validate_outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eixample-map")
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    subparsers = parser.add_subparsers(dest="command", required=True)
    commands: dict[str, Callable[[Settings], int]] = {
        "fetch": command_fetch,
        "layout": command_layout,
        "images": command_images,
        "render": command_render,
        "validate": command_validate,
        "all": command_all,
    }
    for name, handler in commands.items():
        subparser = subparsers.add_parser(name)
        subparser.set_defaults(handler=handler)
    args = parser.parse_args(argv)
    root = args.project_root.resolve()
    config_path = args.config if args.config.is_absolute() else root / args.config
    settings = Settings.load(root, config_path)
    try:
        return int(args.handler(settings))
    except (FileNotFoundError, RuntimeError, ValueError) as error:
        print(f"Error: {error}")
        return 2


def command_fetch(settings: Settings) -> int:
    diagnostics = load_stage_diagnostics(settings)
    blocks = fetch_all(settings, diagnostics)
    write_stage_diagnostics(settings, diagnostics)
    print(f"Cens: {len(blocks)} illes; incidències: {len(diagnostics.issues)}")
    return 0


def command_layout(settings: Settings) -> int:
    diagnostics = load_stage_diagnostics(settings)
    blocks = load_blocks(settings)
    layout = compute_layout(settings, blocks, diagnostics)
    save_layout(settings, layout)
    write_stage_diagnostics(settings, diagnostics)
    print(
        f"Quadrícula: {len(layout.blocks)} illes, "
        f"{layout.row_count} files x {layout.column_count} columnes"
    )
    return 0


def command_images(settings: Settings) -> int:
    diagnostics = load_stage_diagnostics(settings)
    blocks = load_blocks(settings)
    layout = load_layout(settings)
    manifest = generate_images(settings, blocks, layout, diagnostics)
    generate_overlays(settings, layout, diagnostics)
    write_stage_diagnostics(settings, diagnostics)
    print(f"Imatges: {len(manifest)} conjunts")
    return 0


def command_render(settings: Settings) -> int:
    diagnostics = load_stage_diagnostics(settings)
    blocks = load_blocks(settings)
    layout = load_layout(settings)
    manifest = load_manifest(settings)
    overlay = load_overlay(settings)
    excel = render_excel(settings, blocks, layout, manifest, diagnostics, overlay)
    html = render_html(settings, blocks, layout, manifest, diagnostics, overlay)
    write_final_diagnostics(settings, diagnostics)
    print(f"Excel: {excel}")
    print(f"HTML: {html}")
    return 0


def command_validate(settings: Settings) -> int:
    diagnostics = load_stage_diagnostics(settings)
    blocks = load_blocks(settings)
    layout = load_layout(settings)
    manifest = load_manifest(settings)
    errors = validate_outputs(settings, blocks, layout, manifest, diagnostics)
    write_final_diagnostics(settings, diagnostics)
    print(f"Errors de validació: {len(errors)}")
    for error in errors:
        print(f"- {error}")
    return 1 if errors else 0


def command_all(settings: Settings) -> int:
    diagnostics = Diagnostics()
    blocks = fetch_all(settings, diagnostics)
    write_stage_diagnostics(settings, diagnostics)
    layout = compute_layout(settings, blocks, diagnostics)
    save_layout(settings, layout)
    write_stage_diagnostics(settings, diagnostics)
    manifest = generate_images(settings, blocks, layout, diagnostics)
    overlay = generate_overlays(settings, layout, diagnostics)
    write_stage_diagnostics(settings, diagnostics)
    excel = render_excel(settings, blocks, layout, manifest, diagnostics, overlay)
    html = render_html(settings, blocks, layout, manifest, diagnostics, overlay)
    errors = validate_outputs(settings, blocks, layout, manifest, diagnostics)
    write_final_diagnostics(settings, diagnostics)
    print(f"Excel: {excel}")
    print(f"HTML: {html}")
    print(f"Incidències documentades: {len(diagnostics.issues)}")
    print(f"Errors de validació: {len(errors)}")
    return 1 if errors else 0


def load_stage_diagnostics(settings: Settings) -> Diagnostics:
    path = settings.data_dir / "diagnostics.json"
    if not path.is_file():
        return Diagnostics()
    payload = json.loads(path.read_text(encoding="utf-8"))
    return Diagnostics.from_dict(payload)


def write_stage_diagnostics(settings: Settings, diagnostics: Diagnostics) -> None:
    diagnostics.write_json(settings.data_dir / "diagnostics.json")
    diagnostics.write_html(settings.data_dir / "diagnostics.html")


def write_final_diagnostics(settings: Settings, diagnostics: Diagnostics) -> None:
    settings.dist_dir.mkdir(parents=True, exist_ok=True)
    diagnostics.write_json(settings.dist_dir / "eixample_diagnostics.json")
    diagnostics.write_html(settings.dist_dir / "eixample_diagnostics.html")
    write_stage_diagnostics(settings, diagnostics)
