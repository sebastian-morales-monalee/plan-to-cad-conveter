from __future__ import annotations

from pathlib import Path

import fitz
from PIL import Image
from pypdf import PdfReader, PdfWriter


SELECTED_PAGES = (3, 4, 5, 6)

# Fractions are left, top, right, bottom in the rendered page coordinate system.
CROPS: dict[int, dict[str, tuple[float, float, float, float]]] = {
    3: {
        "floor_plan": (0.05, 0.03, 0.47, 0.78),
        "roof_plan": (0.44, 0.03, 0.88, 0.78),
    },
    4: {
        "front_elevation": (0.05, 0.02, 0.48, 0.35),
        "front_elevation_alternate": (0.46, 0.02, 0.89, 0.35),
        "right_elevation": (0.05, 0.29, 0.49, 0.65),
        "rear_elevation": (0.47, 0.29, 0.89, 0.65),
        "left_elevation": (0.05, 0.61, 0.49, 0.93),
    },
    5: {
        "transverse_section": (0.05, 0.02, 0.55, 0.44),
        "wall_section": (0.05, 0.40, 0.31, 0.95),
    },
    6: {
        "door_window_schedules": (0.05, 0.01, 0.89, 0.31),
        "door_window_details": (0.05, 0.27, 0.89, 0.96),
    },
}


def make_subset_pdf(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    reader = PdfReader(source)
    writer = PdfWriter()
    for page_number in SELECTED_PAGES:
        writer.add_page(reader.pages[page_number - 1])
    writer.add_metadata(
        {
            "/Title": "2 Bedroom / 2 Bath Wide Slab - selected architectural sheets",
            "/Subject": "Pages 3-6 extracted for orthographic-to-CAD analysis",
        }
    )
    with destination.open("wb") as stream:
        writer.write(stream)
    return destination


def render_selected_pages(source: Path, output_dir: Path, dpi: int = 180) -> dict[int, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    document = fitz.open(source)
    rendered: dict[int, Path] = {}
    scale = dpi / 72.0
    for page_number in SELECTED_PAGES:
        page = document[page_number - 1]
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        target = output_dir / f"page_{page_number:02d}.png"
        pixmap.save(target)
        rendered[page_number] = target
    document.close()
    return rendered


def create_view_crops(rendered_pages: dict[int, Path], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Path] = {}
    for page_number, page_path in rendered_pages.items():
        with Image.open(page_path) as page:
            width, height = page.size
            for name, fractions in CROPS.get(page_number, {}).items():
                left, top, right, bottom = fractions
                box = (
                    round(left * width),
                    round(top * height),
                    round(right * width),
                    round(bottom * height),
                )
                target = output_dir / f"page_{page_number:02d}_{name}.png"
                page.crop(box).save(target, optimize=True)
                results[name] = target
    return results


def prepare_raster_input(source: Path, pages_dir: Path, crops_dir: Path) -> tuple[dict[int, Path], dict[str, Path]]:
    """Normalize a single raster drawing so it follows the PDF artifact layout."""
    pages_dir.mkdir(parents=True, exist_ok=True)
    crops_dir.mkdir(parents=True, exist_ok=True)
    page_target = pages_dir / "page_01.png"
    crop_target = crops_dir / "page_01_floor_plan.png"
    with Image.open(source) as image:
        normalized = image.convert("RGB")
        normalized.save(page_target, optimize=True)
        normalized.save(crop_target, optimize=True)
    return {1: page_target}, {"floor_plan": crop_target}
