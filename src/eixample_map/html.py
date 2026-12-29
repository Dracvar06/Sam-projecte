import base64
import hashlib
import html
import json
from pathlib import Path
from typing import Any

from .config import Settings
from .diagnostics import Diagnostics
from .imagery import ImageSet, load_manifest, save_placeholder
from .layout import layout_to_dict
from .models import Block, Layout
from .overlays import OverlaySet


def render_html(
    settings: Settings,
    blocks: list[Block],
    layout: Layout,
    manifest: dict[str, ImageSet] | None,
    diagnostics: Diagnostics,
    overlay: OverlaySet | None = None,
) -> Path:
    settings.dist_dir.mkdir(parents=True, exist_ok=True)
    output = settings.dist_dir / "eixample.html"
    images = manifest if manifest is not None else load_manifest(settings)
    block_by_key = {block.key: block for block in blocks}
    layout_bytes = json.dumps(layout_to_dict(layout), ensure_ascii=False).encode("utf-8")
    layout_hash = hashlib.sha256(layout_bytes).hexdigest()[:16]
    payload_blocks: list[dict[str, Any]] = []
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
        payload_blocks.append(
            {
                "key": item.block_key,
                "code": block.code,
                "neighborhood": block.neighborhood,
                "cell": item.cell,
                "row": item.row,
                "col": item.col,
                "x": round(item.x_units * settings.html_cell_px, 3),
                "y": round(item.y_units * settings.html_cell_px, 3),
                "width": round(item.width_units * settings.html_cell_px, 3),
                "height": round(item.height_units * settings.html_cell_px, 3),
                "status": item.status,
                "displacement": round(item.displacement_m, 3),
                "thumb": data_url(image_set.thumb_webp, "image/webp"),
                "large": data_url(image_set.large_webp, "image/webp"),
            }
        )
    cell = settings.html_cell_px
    main_width = float(layout.metrics["main_width_units"]) * cell
    land_height = float(layout.metrics["land_height_units"]) * cell
    sea_y = float(layout.metrics["sea_y_units"]) * cell
    sea_height = float(layout.metrics["sea_height_units"]) * cell
    scale_m = float(layout.metrics["scale_bar_m"])
    grid_m = float(layout.metrics["grid_meters"])
    overlay_payload = None
    if overlay is not None:
        overlay_payload = {
            "src": data_url(overlay.streets_webp, "image/webp"),
            "width": round(main_width, 3),
            "height": round(land_height, 3),
        }
    payload = {
        "version": 2,
        "layoutHash": layout_hash,
        "storageKey": f"eixample-map-{layout_hash}",
        "cellPx": cell,
        "gridMeters": grid_m,
        "width": round(layout.width_units * cell, 3),
        "height": round(layout.height_units * cell, 3),
        "mainWidth": round(main_width, 3),
        "landHeight": round(land_height, 3),
        "rotation": round(layout.angle_degrees, 4),
        "northAngle": round(float(layout.metrics["north_angle"]), 4),
        "sea": {
            "x": 0,
            "y": round(sea_y, 3),
            "width": round(main_width, 3),
            "height": round(sea_height, 3),
        },
        "scaleBar": {
            "meters": scale_m,
            "width": round(scale_m / grid_m * cell, 3),
        },
        "labels": [
            {
                "text": label.text,
                "kind": label.kind,
                "x": round(label.x_units * cell, 3),
                "y": round(label.y_units * cell, 3),
            }
            for label in layout.labels
        ],
        "overlay": overlay_payload,
        "blocks": payload_blocks,
    }
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    data_json = (
        data_json.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    )
    document = HTML_TEMPLATE.replace("__DATA_JSON__", data_json)
    document = document.replace("__ROTATION__", f"{layout.angle_degrees:.2f}")
    document = document.replace("__DIAGNOSTICS__", diagnostics_html(diagnostics, layout))
    document = document.replace("__SOURCES__", sources_html(settings))
    output.write_text(document, encoding="utf-8")
    diagnostics.set_metric("html_bytes", output.stat().st_size)
    diagnostics.set_metric("html_embedded_images", len(payload_blocks) * 2 + (1 if overlay else 0))
    return output


def data_url(path: Path, mime: str) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def diagnostics_html(diagnostics: Diagnostics, layout: Layout) -> str:
    metrics = "".join(
        f"<tr><th>{html.escape(str(key))}</th><td>{html.escape(str(value))}</td></tr>"
        for key, value in layout.metrics.items()
    )
    issues = "".join(
        "<tr>"
        f"<td>{html.escape(issue.severity)}</td>"
        f"<td>{html.escape(issue.code)}</td>"
        f"<td>{html.escape(issue.block_key or '')}</td>"
        f"<td>{html.escape(issue.message)}</td>"
        "</tr>"
        for issue in diagnostics.issues
    )
    return f"""<details class="diagnostics">
<summary>Diagnòstics: {len(diagnostics.issues)} incidències</summary>
<p>Les posicions i les mides es calculen automàticament a partir de les geometries oficials, amb una escala comuna i sense correccions manuals.</p>
<table><tbody>{metrics}</tbody></table>
<table><thead><tr><th>Gravetat</th><th>Codi</th><th>Illa</th><th>Missatge</th></tr></thead><tbody>{issues}</tbody></table>
</details>"""


def sources_html(settings: Settings) -> str:
    if not settings.metadata_path.is_file():
        return "<p>Fonts: Ajuntament de Barcelona i ICGC, CC BY 4.0.</p>"
    metadata = json.loads(settings.metadata_path.read_text(encoding="utf-8"))
    items: list[str] = []
    seen: set[tuple[str, str]] = set()
    for item in metadata:
        source = str(item.get("source", ""))
        license_name = str(item.get("license", ""))
        if (source, license_name) in seen:
            continue
        seen.add((source, license_name))
        items.append(f"<li>{html.escape(source)} — {html.escape(license_name)}</li>")
    return "<ul>" + "".join(items) + "</ul>"


HTML_TEMPLATE = r"""<!doctype html>
<html lang="ca">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>Mapa geogràfic de l’Eixample illa per illa</title>
<style>
:root{font-family:Arial,Helvetica,sans-serif;color:#17324d;background:#f3f6f8;font-synthesis:none}
*{box-sizing:border-box}
body{margin:0;padding:1rem}
header{max-width:1500px;margin:0 auto 1rem}
h1{font-size:1.55rem;margin:0 0 .35rem}
p{margin:.35rem 0;line-height:1.45}
.toolbar{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center;margin:.8rem 0}
button{font:inherit;border:1px solid #b8c4ce;border-radius:.45rem;background:#fff;color:#17324d;padding:.48rem .75rem;cursor:pointer}
button:hover{background:#eaf0f4}
button:focus-visible,.block:focus-visible{outline:3px solid #1c6e9e;outline-offset:2px}
#status{flex:1;min-width:15rem;color:#52606d;font-size:.9rem}
#zoom-level{display:inline-block;min-width:4rem;text-align:center;font-variant-numeric:tabular-nums;color:#52606d}
#storage-warning{display:none;background:#fff2cc;color:#6b4d00;border:1px solid #e2c56d;padding:.65rem;border-radius:.45rem;margin:.6rem 0}
#board-scroll{width:100%;max-width:1500px;height:min(76vh,860px);min-height:320px;overflow:auto;margin:0 auto;border:1px solid #b8c4ce;background:#e9eef1;box-shadow:0 2px 12px #17324d18}
#board-viewport{position:relative;overflow:visible}
#board{position:absolute;left:0;top:0;transform-origin:top left;background:#f8fafb}
#grid{position:absolute;inset:0;background-image:linear-gradient(to right,#dfe5e9 1px,transparent 1px),linear-gradient(to bottom,#dfe5e9 1px,transparent 1px);pointer-events:none}
#sea{position:absolute;display:flex;align-items:center;justify-content:center;background:#dceef5;color:#2c5f73;border-top:2px solid #9fc4d3;text-align:center;pointer-events:none}
.sea-content{display:flex;flex-direction:column;align-items:center;transform:scale(var(--inverse-zoom,1));transform-origin:center}
#sea strong{font-size:22px;letter-spacing:.18em}
#sea span{font-size:12px;margin-top:4px}
.street-overlay{position:absolute;left:0;top:0;pointer-events:none;user-select:none;opacity:.9}
#objects{position:absolute;inset:0;pointer-events:none}
.block{position:absolute;pointer-events:auto;touch-action:none;user-select:none;cursor:grab;background:transparent}
.block:active{cursor:grabbing}
.block img{display:block;width:100%;height:100%;object-fit:fill;pointer-events:none;filter:drop-shadow(0 1px 1px #17324d22)}
.block:hover img{filter:drop-shadow(0 2px 4px #17324d55)}
.block.swap-target img{outline:3px solid #1c6e9e;outline-offset:3px;filter:drop-shadow(0 0 6px #1c6e9e)}
.block.distorted img{outline:2px solid #d58a1f;outline-offset:-2px}
.block.missing_geometry img,.block.error img,.block.http_error img{outline:2px solid #b94a48;outline-offset:-2px}
.resize-handle{position:absolute;right:-7px;bottom:-7px;width:18px;height:18px;padding:0;border-radius:50%;background:#1c6e9e;border:2px solid #fff;opacity:0;cursor:nwse-resize;touch-action:none}
.block:hover .resize-handle,.block:focus-within .resize-handle{opacity:1}
#labels{position:absolute;inset:0;pointer-events:none}
#labels.hide-neighborhoods .map-label.neighborhood{display:none}
.map-label{position:absolute;transform:translate(-50%,-50%) scale(var(--inverse-zoom,1));transform-origin:center;white-space:nowrap;padding:4px 8px;border-radius:4px;background:#ffffffd9;color:#17324d;font-size:13px;font-weight:bold;letter-spacing:.06em;box-shadow:0 1px 3px #17324d22}
.map-label.tray{background:#fff2cc;color:#6b4d00;font-size:12px;letter-spacing:0}
.reference{position:absolute;z-index:5;pointer-events:none;background:#ffffffdf;color:#17324d;border-radius:5px;box-shadow:0 1px 4px #17324d22}
#north-arrow{width:48px;height:68px;display:flex;align-items:center;justify-content:center;white-space:pre;text-align:center;font-size:18px;font-weight:bold;line-height:1.15;transform-origin:center}
#scale-bar{padding:0;font-size:13px;background:transparent;box-shadow:none}
.scale-line{height:8px;border-left:2px solid #17324d;border-right:2px solid #17324d;border-bottom:2px solid #17324d;background:#ffffffaa}
.scale-caption{position:absolute;top:12px;left:0;white-space:nowrap;padding:2px 4px;background:#ffffffdf;transform:scale(var(--inverse-zoom,1));transform-origin:top left}
.dialog{width:min(680px,92vw);max-height:92vh;border:0;border-radius:.7rem;padding:1.2rem;color:#17324d;box-shadow:0 12px 50px #0005}
.dialog::backdrop{background:#17324d99}
.dialog img{display:block;max-width:100%;max-height:62vh;margin:1rem auto;background:#f3f6f8}
.dialog dl{display:grid;grid-template-columns:max-content 1fr;gap:.35rem 1rem}
.dialog dt{font-weight:bold}
.dialog dd{margin:0}
.dialog-close{float:right}
.details,footer{max-width:1500px;margin:1rem auto}
.diagnostics{background:#fff;border:1px solid #d5dde5;padding:.8rem;border-radius:.45rem}
.diagnostics summary{cursor:pointer;font-weight:bold}
table{border-collapse:collapse;width:100%;margin:.7rem 0;font-size:.85rem}
th,td{border:1px solid #d5dde5;padding:.35rem;text-align:left;vertical-align:top}
th{background:#edf2f5}
footer{color:#52606d;font-size:.85rem;line-height:1.5}
footer ul{margin:.4rem 0;padding-left:1.3rem}
#import-file{display:none}
@media(max-width:600px){body{padding:.55rem}h1{font-size:1.25rem}#board-scroll{height:70vh;min-height:280px}.toolbar button{padding:.42rem .55rem}#status{flex-basis:100%}}
</style>
</head>
<body>
<header>
<h1>Mapa geogràfic de l’Eixample illa per illa</h1>
<p>La forma, la posició i la mida de cada peça conserven l’escala real. Arrossega lliurement una illa; deixa-la sobre una altra per intercanviar-les. Prem R o utilitza la fitxa per recuperar la posició original. Fes zoom amb +/− o Ctrl/⌘ + rodeta.</p>
<div class="toolbar">
<button id="reset" type="button">Restableix el mapa</button>
<button id="zoom-out" type="button" aria-label="Redueix el zoom">−</button>
<button id="zoom-fit" type="button">Ajusta a la finestra</button>
<button id="zoom-in" type="button" aria-label="Augmenta el zoom">+</button>
<span id="zoom-level" aria-live="polite">100 %</span>
<button id="neighborhoods" type="button" aria-pressed="true" title="Mostra o amaga els noms dels barris">Barris: visibles</button>
<button id="export" type="button">Exporta disposició</button>
<button id="import" type="button">Importa disposició</button>
<input id="import-file" type="file" accept="application/json,.json">
<span id="status" role="status" aria-live="polite">Carregant el mapa…</span>
</div>
<div id="storage-warning" role="alert">Aquest navegador bloqueja el desat automàtic per a fitxers locals. Fes servir Exporta i Importa disposició per conservar els canvis.</div>
</header>
<main id="board-scroll" tabindex="0" aria-label="Mapa geogràfic desplaçable de l’Eixample">
<div id="board-viewport">
<div id="board">
<div id="grid" aria-hidden="true"></div>
<div id="sea" aria-hidden="true"></div>
<div id="objects"></div>
<div id="labels" aria-hidden="true"></div>
</div>
</div>
</main>
<section class="details">
__DIAGNOSTICS__
</section>
<footer>
<p>Gir aplicat: __ROTATION__°. El mar és una banda orientativa horitzontal a la part inferior; l’Eixample no arriba al litoral. La fletxa indica el nord geogràfic real i la quadrícula representa 100 m.</p>
__SOURCES__
<p>Ortofoto aèria, no imatge de satèl·lit. Fitxer autocontingut: no fa peticions de xarxa ni envia dades enlloc.</p>
</footer>
<dialog id="fitxa" class="dialog" aria-labelledby="fitxa-title">
<button id="fitxa-close" class="dialog-close" type="button">Tanca</button>
<h2 id="fitxa-title">Fitxa de l’illa</h2>
<img id="fitxa-image" alt="">
<dl>
<dt>Codi</dt><dd id="fitxa-code"></dd>
<dt>Barri</dt><dd id="fitxa-neighborhood"></dd>
<dt>Cel·la d’ancoratge</dt><dd id="fitxa-cell"></dd>
<dt>Estat</dt><dd id="fitxa-status"></dd>
<dt>Desplaçament automàtic</dt><dd id="fitxa-displacement"></dd>
<dt>Posició actual</dt><dd id="fitxa-position"></dd>
</dl>
<button id="fitxa-restore" type="button">Torna a la posició original</button>
</dialog>
<script>
"use strict";
const DATA = __DATA_JSON__;
const board = document.getElementById("board");
const boardViewport = document.getElementById("board-viewport");
const boardScroll = document.getElementById("board-scroll");
const grid = document.getElementById("grid");
const objects = document.getElementById("objects");
const statusNode = document.getElementById("status");
const warningNode = document.getElementById("storage-warning");
const dialog = document.getElementById("fitxa");
const fitxaImage = document.getElementById("fitxa-image");
const elements = new Map();
const blocks = new Map(DATA.blocks.map(block => [block.key, block]));
const initial = {};
const positions = {};
let storageAvailable = true;
let saveTimer = null;
let interaction = null;
let zoom = 1;
let autoFit = true;
let fitxaKey = null;
let neighborhoodsVisible = true;

board.style.width = `${DATA.width}px`;
board.style.height = `${DATA.height}px`;
buildGrid();
buildSea();
buildOverlay();
buildBlocks();
buildLabels();
buildReferences();
restoreState();
fitMap();
setStatus(storageAvailable ? "Mapa llest. Els canvis es desen automàticament en aquest navegador." : "Mapa llest. Cal exportar la disposició per conservar els canvis.");

function buildGrid() {
  grid.style.backgroundSize = `${DATA.cellPx}px ${DATA.cellPx}px`;
}

function buildSea() {
  const sea = document.getElementById("sea");
  sea.style.left = `${DATA.sea.x}px`;
  sea.style.top = `${DATA.sea.y}px`;
  sea.style.width = `${DATA.sea.width}px`;
  sea.style.height = `${DATA.sea.height}px`;
  const title = document.createElement("strong");
  title.textContent = "MAR MEDITERRANI";
  const note = document.createElement("span");
  note.textContent = "Banda orientativa";
  const content = document.createElement("div");
  content.className = "sea-content";
  content.append(title, note);
  sea.appendChild(content);
}

function buildOverlay() {
  if (!DATA.overlay) return;
  const image = document.createElement("img");
  image.id = "streets";
  image.className = "street-overlay";
  image.src = DATA.overlay.src;
  image.alt = "";
  image.draggable = false;
  image.style.width = `${DATA.overlay.width}px`;
  image.style.height = `${DATA.overlay.height}px`;
  board.insertBefore(image, objects);
}

function buildBlocks() {
  const fragment = document.createDocumentFragment();
  for (const block of DATA.blocks) {
    initial[block.key] = {x: block.x, y: block.y, width: block.width, height: block.height};
    positions[block.key] = {...initial[block.key]};
    const element = document.createElement("div");
    element.className = `block ${block.status}`;
    element.dataset.key = block.key;
    element.tabIndex = 0;
    element.setAttribute("role", "button");
    element.setAttribute("aria-label", `Illa ${block.code}, ${block.neighborhood}. Enter per obrir la fitxa.`);
    const image = document.createElement("img");
    image.src = block.thumb;
    image.alt = `Illa ${block.code}, ${block.neighborhood}`;
    image.draggable = false;
    image.loading = "lazy";
    image.decoding = "async";
    const handle = document.createElement("button");
    handle.type = "button";
    handle.className = "resize-handle";
    handle.tabIndex = -1;
    handle.setAttribute("aria-label", `Redimensiona l’illa ${block.code}`);
    element.append(image, handle);
    element.addEventListener("pointerdown", event => startInteraction(event, block.key, "drag"));
    handle.addEventListener("pointerdown", event => startInteraction(event, block.key, "resize"));
    element.addEventListener("keydown", event => keyboardAction(event, block.key));
    elements.set(block.key, element);
    fragment.appendChild(element);
  }
  objects.appendChild(fragment);
  for (const key of Object.keys(positions)) applyPosition(key);
}

function buildLabels() {
  const layer = document.getElementById("labels");
  for (const label of DATA.labels) {
    const element = document.createElement("div");
    element.className = `map-label ${label.kind}`;
    element.textContent = label.kind === "neighborhood" ? label.text.toUpperCase() : label.text;
    element.style.left = `${label.x}px`;
    element.style.top = `${label.y}px`;
    layer.appendChild(element);
  }
}

function buildReferences() {
  const north = document.createElement("div");
  north.id = "north-arrow";
  north.className = "reference";
  north.textContent = "N\n↑";
  north.title = `Nord real: ${DATA.northAngle.toFixed(1)}°`;
  north.style.left = `${Math.max(8, DATA.mainWidth - 148)}px`;
  north.style.top = "16px";
  north.style.transform = `rotate(${DATA.northAngle}deg) scale(var(--inverse-zoom,1))`;
  const scale = document.createElement("div");
  scale.id = "scale-bar";
  scale.className = "reference";
  scale.style.left = "16px";
  scale.style.top = `${Math.max(8, DATA.sea.y - 58)}px`;
  const line = document.createElement("div");
  line.className = "scale-line";
  line.style.width = `${DATA.scaleBar.width}px`;
  const caption = document.createElement("div");
  caption.className = "scale-caption";
  caption.textContent = `0 — ${DATA.scaleBar.meters.toFixed(0)} m`;
  scale.append(line, caption);
  board.append(north, scale);
}

function applyPosition(key) {
  const element = elements.get(key);
  const position = positions[key];
  if (!element || !position) return;
  element.style.left = `${position.x}px`;
  element.style.top = `${position.y}px`;
  element.style.width = `${position.width}px`;
  element.style.height = `${position.height}px`;
}

function startInteraction(event, key, mode) {
  if (event.button !== 0 || interaction) return;
  event.preventDefault();
  event.stopPropagation();
  const position = positions[key];
  interaction = {
    key,
    mode,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    x: position.x,
    y: position.y,
    width: position.width,
    height: position.height,
    moved: false,
    targetKey: null
  };
  const element = elements.get(key);
  element.setPointerCapture(event.pointerId);
  element.addEventListener("pointermove", moveInteraction);
  element.addEventListener("pointerup", endInteraction, {once: true});
  element.addEventListener("pointercancel", cancelInteraction, {once: true});
}

function clearSwapTarget(key) {
  if (!key) return;
  const element = elements.get(key);
  if (element) element.classList.remove("swap-target");
}

function updateSwapTarget() {
  if (!interaction || interaction.mode !== "drag") return;
  const source = positions[interaction.key];
  const centerX = source.x + source.width / 2;
  const centerY = source.y + source.height / 2;
  let targetKey = null;
  let bestDistance = Infinity;
  for (const [key, candidate] of Object.entries(positions)) {
    if (key === interaction.key) continue;
    if (centerX < candidate.x || centerX > candidate.x + candidate.width || centerY < candidate.y || centerY > candidate.y + candidate.height) continue;
    const dx = centerX - candidate.x - candidate.width / 2;
    const dy = centerY - candidate.y - candidate.height / 2;
    const distance = dx * dx + dy * dy;
    if (distance < bestDistance) {
      bestDistance = distance;
      targetKey = key;
    }
  }
  if (interaction.targetKey === targetKey) return;
  clearSwapTarget(interaction.targetKey);
  interaction.targetKey = targetKey;
  if (targetKey) elements.get(targetKey).classList.add("swap-target");
}

function moveInteraction(event) {
  if (!interaction || event.pointerId !== interaction.pointerId) return;
  const clientDx = event.clientX - interaction.startX;
  const clientDy = event.clientY - interaction.startY;
  const dx = clientDx / zoom;
  const dy = clientDy / zoom;
  if (Math.hypot(clientDx, clientDy) > 4) interaction.moved = true;
  if (!interaction.moved) return;
  const position = positions[interaction.key];
  if (interaction.mode === "drag") {
    position.x = interaction.x + dx;
    position.y = interaction.y + dy;
  } else {
    const factor = Math.max(0.1, Math.min(4, 1 + (dx / interaction.width + dy / interaction.height) / 2));
    position.width = clampDimension(interaction.width * factor, initial[interaction.key].width);
    position.height = clampDimension(interaction.height * factor, initial[interaction.key].height);
  }
  applyPosition(interaction.key);
  updateSwapTarget();
}

function swapBlockCenters(firstKey, secondKey, firstCenter) {
  const first = positions[firstKey];
  const second = positions[secondKey];
  const secondCenter = {x: second.x + second.width / 2, y: second.y + second.height / 2};
  first.x = secondCenter.x - first.width / 2;
  first.y = secondCenter.y - first.height / 2;
  second.x = firstCenter.x - second.width / 2;
  second.y = firstCenter.y - second.height / 2;
  applyPosition(firstKey);
  applyPosition(secondKey);
  setStatus(`Illes ${blocks.get(firstKey).code} i ${blocks.get(secondKey).code} intercanviades.`);
}

function endInteraction(event) {
  if (!interaction || event.pointerId !== interaction.pointerId) return;
  const current = interaction;
  const element = elements.get(current.key);
  const shouldSwap = current.mode === "drag" && current.moved && current.targetKey;
  const firstCenter = {x: current.x + current.width / 2, y: current.y + current.height / 2};
  element.removeEventListener("pointermove", moveInteraction);
  element.removeEventListener("pointercancel", cancelInteraction);
  clearSwapTarget(current.targetKey);
  if (element.hasPointerCapture(event.pointerId)) element.releasePointerCapture(event.pointerId);
  interaction = null;
  if (current.mode === "drag" && !current.moved) openFitxa(current.key);
  else {
    if (shouldSwap) swapBlockCenters(current.key, current.targetKey, firstCenter);
    scheduleSave();
  }
}

function cancelInteraction() {
  if (!interaction) return;
  const current = interaction;
  const key = current.key;
  const element = elements.get(key);
  element.removeEventListener("pointermove", moveInteraction);
  element.removeEventListener("pointerup", endInteraction);
  clearSwapTarget(current.targetKey);
  positions[key] = {x: current.x, y: current.y, width: current.width, height: current.height};
  applyPosition(key);
  interaction = null;
}

function clampDimension(value, original) {
  return Math.max(Math.max(4, original * 0.1), Math.min(Math.max(DATA.cellPx * 4, original * 4), value));
}

function resizeBlock(key, factor) {
  const position = positions[key];
  position.width = clampDimension(position.width * factor, initial[key].width);
  position.height = clampDimension(position.height * factor, initial[key].height);
  applyPosition(key);
  scheduleSave();
}

function restoreBlock(key) {
  if (!initial[key]) return;
  positions[key] = {...initial[key]};
  applyPosition(key);
  scheduleSave();
  setStatus(`Illa ${blocks.get(key).code} restituïda a la posició original.`);
}

function keyboardAction(event, key) {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    openFitxa(key);
    return;
  }
  if (event.key === "r" || event.key === "R") {
    event.preventDefault();
    restoreBlock(key);
    return;
  }
  const step = (event.shiftKey ? DATA.cellPx : 8) / zoom;
  const position = positions[key];
  if (event.key === "ArrowLeft") position.x -= step;
  else if (event.key === "ArrowRight") position.x += step;
  else if (event.key === "ArrowUp") position.y -= step;
  else if (event.key === "ArrowDown") position.y += step;
  else if (event.key === "+" || event.key === "=") {
    event.preventDefault();
    resizeBlock(key, (position.width + 8) / position.width);
    return;
  } else if (event.key === "-") {
    event.preventDefault();
    resizeBlock(key, Math.max(0.1, (position.width - 8) / position.width));
    return;
  } else return;
  event.preventDefault();
  applyPosition(key);
  scheduleSave();
}

function openFitxa(key) {
  const block = blocks.get(key);
  const position = positions[key];
  if (!block || !position) return;
  fitxaKey = key;
  document.getElementById("fitxa-code").textContent = block.code;
  document.getElementById("fitxa-neighborhood").textContent = block.neighborhood;
  document.getElementById("fitxa-cell").textContent = block.cell;
  document.getElementById("fitxa-status").textContent = block.status;
  document.getElementById("fitxa-displacement").textContent = `${block.displacement.toFixed(1)} m`;
  document.getElementById("fitxa-position").textContent = `x ${Math.round(position.x)} px, y ${Math.round(position.y)} px, ${Math.round(position.width)} × ${Math.round(position.height)} px`;
  fitxaImage.src = block.large;
  fitxaImage.alt = `Foto ampliada de l’illa ${block.code}`;
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open", "");
}

function closeFitxa() {
  if (typeof dialog.close === "function") dialog.close();
  else dialog.removeAttribute("open");
  fitxaImage.removeAttribute("src");
  fitxaKey = null;
}

function setZoom(value, fit = false) {
  zoom = Math.max(0.05, Math.min(4, value));
  autoFit = fit;
  board.style.transform = `scale(${zoom})`;
  board.style.setProperty("--inverse-zoom", `${1 / zoom}`);
  boardViewport.style.width = `${DATA.width * zoom}px`;
  boardViewport.style.height = `${DATA.height * zoom}px`;
  const north = document.getElementById("north-arrow");
  if (north) {
    north.style.left = `${DATA.mainWidth - 124 / zoom - 24}px`;
    north.style.top = `${50 / zoom - 34}px`;
  }
  document.getElementById("zoom-level").textContent = `${Math.round(zoom * 100)} %`;
}

function zoomAt(clientX, clientY, factor) {
  const nextZoom = Math.max(0.05, Math.min(4, zoom * factor));
  if (nextZoom === zoom) return;
  const rect = boardScroll.getBoundingClientRect();
  const offsetX = clientX - rect.left - boardScroll.clientLeft;
  const offsetY = clientY - rect.top - boardScroll.clientTop;
  const mapX = (boardScroll.scrollLeft + offsetX) / zoom;
  const mapY = (boardScroll.scrollTop + offsetY) / zoom;
  setZoom(nextZoom);
  boardScroll.scrollLeft = mapX * zoom - offsetX;
  boardScroll.scrollTop = mapY * zoom - offsetY;
}

function fitMap() {
  const availableWidth = Math.max(1, boardScroll.clientWidth - 4);
  const availableHeight = Math.max(1, boardScroll.clientHeight - 4);
  setZoom(Math.min(1, availableWidth / DATA.width, availableHeight / DATA.height), true);
}

function scheduleSave() {
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(saveState, 250);
}

function saveState() {
  if (!storageAvailable) return;
  try {
    localStorage.setItem(DATA.storageKey, JSON.stringify({version: 2, layoutHash: DATA.layoutHash, positions}));
    setStatus("Disposició desada localment.");
  } catch (error) {
    storageFailed();
  }
}

function restoreState() {
  try {
    const testKey = `${DATA.storageKey}-test`;
    localStorage.setItem(testKey, "1");
    localStorage.removeItem(testKey);
    const stored = localStorage.getItem(DATA.storageKey);
    if (!stored) return;
    const parsed = JSON.parse(stored);
    if (parsed.version !== 2 || parsed.layoutHash !== DATA.layoutHash) return;
    applyImportedPositions(parsed.positions);
  } catch (error) {
    storageAvailable = false;
    warningNode.style.display = "block";
  }
}

function storageFailed() {
  storageAvailable = false;
  warningNode.style.display = "block";
  setStatus("No s’ha pogut desar automàticament. Exporta la disposició.");
}

function applyImportedPositions(candidate) {
  if (!candidate || typeof candidate !== "object") throw new Error("Disposició no vàlida");
  let count = 0;
  for (const [key, value] of Object.entries(candidate)) {
    if (!blocks.has(key) || !value || typeof value !== "object") continue;
    const x = Number(value.x);
    const y = Number(value.y);
    const width = Number(value.width);
    const height = Number(value.height);
    if (![x, y, width, height].every(Number.isFinite) || width <= 0 || height <= 0) continue;
    positions[key] = {
      x,
      y,
      width: clampDimension(width, initial[key].width),
      height: clampDimension(height, initial[key].height)
    };
    applyPosition(key);
    count += 1;
  }
  return count;
}

function resetMap() {
  for (const key of Object.keys(initial)) {
    positions[key] = {...initial[key]};
    applyPosition(key);
  }
  try { localStorage.removeItem(DATA.storageKey); } catch (error) { storageFailed(); }
  if (dialog.open) closeFitxa();
  else fitxaImage.removeAttribute("src");
  fitMap();
  setStatus("Mapa restablert a la disposició original.");
}

function exportState() {
  const payload = {version: 2, layoutHash: DATA.layoutHash, exportedAt: new Date().toISOString(), positions};
  const blob = new Blob([JSON.stringify(payload, null, 2)], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "eixample-disposicio.json";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  setStatus("Disposició exportada.");
}

function importState(event) {
  const file = event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.addEventListener("load", () => {
    try {
      const parsed = JSON.parse(String(reader.result));
      if (parsed.version !== 2 || parsed.layoutHash !== DATA.layoutHash) throw new Error("La disposició correspon a un altre mapa");
      const count = applyImportedPositions(parsed.positions);
      saveState();
      setStatus(`Disposició importada: ${count} illes actualitzades.`);
    } catch (error) {
      setStatus(`No s’ha pogut importar: ${error.message}`);
    }
    event.target.value = "";
  });
  reader.readAsText(file);
}

function setStatus(message) {
  statusNode.textContent = message;
}

function toggleNeighborhoods() {
  neighborhoodsVisible = !neighborhoodsVisible;
  const button = document.getElementById("neighborhoods");
  button.setAttribute("aria-pressed", String(neighborhoodsVisible));
  button.textContent = neighborhoodsVisible ? "Barris: visibles" : "Barris: ocults";
  document.getElementById("labels").classList.toggle("hide-neighborhoods", !neighborhoodsVisible);
  setStatus(neighborhoodsVisible ? "Noms dels barris visibles." : "Noms dels barris ocults.");
}

document.getElementById("reset").addEventListener("click", resetMap);
document.getElementById("zoom-out").addEventListener("click", () => setZoom(zoom / 1.25));
document.getElementById("zoom-fit").addEventListener("click", fitMap);
document.getElementById("zoom-in").addEventListener("click", () => setZoom(zoom * 1.25));
document.getElementById("neighborhoods").addEventListener("click", toggleNeighborhoods);
boardScroll.addEventListener("wheel", event => {
  if (!event.ctrlKey && !event.metaKey) return;
  event.preventDefault();
  const factor = Math.max(0.5, Math.min(2, Math.exp(-event.deltaY * 0.002)));
  zoomAt(event.clientX, event.clientY, factor);
}, {passive: false});
document.getElementById("export").addEventListener("click", exportState);
document.getElementById("import").addEventListener("click", () => document.getElementById("import-file").click());
document.getElementById("import-file").addEventListener("change", importState);
document.getElementById("fitxa-close").addEventListener("click", closeFitxa);
document.getElementById("fitxa-restore").addEventListener("click", () => {
  if (!fitxaKey) return;
  restoreBlock(fitxaKey);
  closeFitxa();
});
dialog.addEventListener("close", () => {
  fitxaImage.removeAttribute("src");
  fitxaKey = null;
});
dialog.addEventListener("click", event => { if (event.target === dialog) closeFitxa(); });
window.addEventListener("resize", () => { if (autoFit) fitMap(); });
window.eixampleMap = {DATA, positions, initial, openFitxa, resetMap, restoreBlock, swapBlockCenters, exportState, applyImportedPositions, setZoom, fitMap, zoomAt, toggleNeighborhoods, getZoom: () => zoom, getNeighborhoods: () => neighborhoodsVisible};
</script>
</body>
</html>
"""
