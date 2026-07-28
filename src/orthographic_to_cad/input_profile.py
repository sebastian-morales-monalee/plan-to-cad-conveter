from __future__ import annotations

import hashlib
import json
import re
import string
from pathlib import Path
from typing import Any, Iterable

import fitz
from PIL import Image


PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
SUPPORTED_SUFFIXES = PDF_SUFFIXES | IMAGE_SUFFIXES


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_page_numbers(total: int, selected_pages: Iterable[int] | None) -> list[int]:
    if selected_pages is None:
        return list(range(1, total + 1))
    return sorted({number for number in selected_pages if 1 <= number <= total})


def _text_quality(text: str) -> dict[str, Any]:
    if not text:
        return {
            "score": 0.0,
            "printable_ratio": 0.0,
            "alphabetic_ratio": 0.0,
            "punctuation_ratio": 0.0,
            "semantically_usable": False,
            "replacement_characters": 0,
        }
    printable = sum(character.isprintable() or character.isspace() for character in text)
    replacements = text.count("\ufffd")
    controls = sum(ord(character) < 32 and not character.isspace() for character in text)
    alphabetic_ratio = sum(character.isalpha() for character in text) / len(text)
    punctuation_ratio = sum(character in string.punctuation for character in text) / len(text)
    printable_ratio = printable / len(text)
    semantically_usable = printable_ratio > 0.9 and alphabetic_ratio >= 0.08 and punctuation_ratio < 0.45
    score = max(
        0.0,
        min(1.0, printable_ratio * min(1.0, alphabetic_ratio / 0.15) - replacements / len(text) - controls / len(text)),
    )
    return {
        "score": round(score, 4),
        "printable_ratio": round(printable_ratio, 4),
        "alphabetic_ratio": round(alphabetic_ratio, 4),
        "punctuation_ratio": round(punctuation_ratio, 4),
        "semantically_usable": semantically_usable,
        "replacement_characters": replacements,
    }


def _dimension_candidates(text: str, limit: int = 50) -> list[str]:
    # This intentionally records evidence only. It does not treat extracted text as
    # authoritative until dimensions are coordinated with geometry and other views.
    patterns = (
        r"\b\d{1,3}\s*['\u2032]\s*-?\s*\d{1,2}(?:\s+\d+/\d+)?\s*[\"\u2033]",
        r"\b\d{1,3}(?:\.\d+)?\s*(?:ft|feet|m|mm|cm)\b",
        r"\b\d{1,2}\s*[:/]\s*12\b",
    )
    found: list[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            value = " ".join(match.group(0).split())
            if value not in found:
                found.append(value)
            if len(found) >= limit:
                return found
    return found


def _profile_pdf(path: Path, selected_pages: Iterable[int] | None) -> dict[str, Any]:
    document = fitz.open(path)
    document_page_count = len(document)
    page_numbers = _safe_page_numbers(document_page_count, selected_pages)
    page_profiles: list[dict[str, Any]] = []
    all_text: list[str] = []

    for page_number in page_numbers:
        page = document[page_number - 1]
        drawings = page.get_drawings()
        text = page.get_text("text")
        words = page.get_text("words")
        images = page.get_images(full=True)
        page_area = max(page.rect.get_area(), 1.0)
        image_rectangles = []
        for image in images:
            for rectangle in page.get_image_rects(image[0]):
                image_rectangles.append(rectangle.get_area() / page_area)
        page_profiles.append(
            {
                "page": page_number,
                "width_points": round(page.rect.width, 3),
                "height_points": round(page.rect.height, 3),
                "vector_path_count": len(drawings),
                "vector_item_count": sum(len(path_item.get("items", [])) for path_item in drawings),
                "extractable_text_characters": len(text),
                "extractable_word_count": len(words),
                "text_quality": _text_quality(text),
                "embedded_image_count": len(images),
                "largest_embedded_image_page_ratio": round(max(image_rectangles, default=0.0), 4),
            }
        )
        all_text.append(text)

    document.close()
    total_paths = sum(page["vector_path_count"] for page in page_profiles)
    total_items = sum(page["vector_item_count"] for page in page_profiles)
    total_words = sum(page["extractable_word_count"] for page in page_profiles)
    total_images = sum(page["embedded_image_count"] for page in page_profiles)
    largest_image_ratio = max(
        (page["largest_embedded_image_page_ratio"] for page in page_profiles), default=0.0
    )
    vector_geometry = total_paths >= max(20, len(page_profiles) * 10) or total_items >= max(
        20, len(page_profiles) * 20
    )
    extractable_text = total_words >= max(10, len(page_profiles) * 3)
    text_semantically_usable = any(
        page["text_quality"]["semantically_usable"] for page in page_profiles
    )
    raster_dominant = largest_image_ratio >= 0.35 and total_paths < 100

    if vector_geometry and text_semantically_usable and not raster_dominant:
        classification = "vector_pdf"
        strategy = "vector_geometry_plus_text_with_raster_cross_check"
        confidence = 0.98 if total_items > 1000 else 0.85
    elif vector_geometry:
        classification = "vector_pdf"
        strategy = "vector_geometry_plus_ocr_with_raster_cross_check"
        confidence = 0.95 if total_items > 1000 else 0.8
    else:
        classification = "raster_pdf"
        strategy = "image_detection_plus_ocr_and_dimension_calibration"
        confidence = 0.65 if total_images else 0.35

    joined_text = "\n".join(all_text)
    return {
        "classification": classification,
        "recommended_strategy": strategy,
        "geometric_signal_confidence": round(confidence, 2),
        "document_page_count": document_page_count,
        "analyzed_pages": page_numbers,
        "vector_geometry": vector_geometry,
        "extractable_text": extractable_text,
        "text_semantically_usable": text_semantically_usable,
        "embedded_raster_images": total_images > 0,
        "metrics": {
            "vector_path_count": total_paths,
            "vector_item_count": total_items,
            "extractable_word_count": total_words,
            "semantically_usable_text": text_semantically_usable,
            "embedded_image_count": total_images,
            "largest_embedded_image_page_ratio": round(largest_image_ratio, 4),
        },
        "dimension_text_candidates": _dimension_candidates(joined_text),
        "pages": page_profiles,
    }


def _profile_image(path: Path) -> dict[str, Any]:
    with Image.open(path) as image:
        width, height = image.size
        dpi = image.info.get("dpi")
        profile = {
            "classification": "raster_image",
            "recommended_strategy": "image_detection_plus_ocr_and_dimension_calibration",
            "geometric_signal_confidence": 0.55 if width * height >= 2_000_000 else 0.35,
            "document_page_count": 1,
            "analyzed_pages": [1],
            "vector_geometry": False,
            "extractable_text": False,
            "text_semantically_usable": False,
            "embedded_raster_images": True,
            "metrics": {
                "width_pixels": width,
                "height_pixels": height,
                "megapixels": round(width * height / 1_000_000, 3),
                "mode": image.mode,
                "dpi": list(dpi) if dpi else None,
            },
            "dimension_text_candidates": [],
            "pages": [],
        }
    return profile


def profile_input(
    source: Path,
    destination: Path | None = None,
    selected_pages: Iterable[int] | None = None,
) -> dict[str, Any]:
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        supported = ", ".join(sorted(SUPPORTED_SUFFIXES))
        raise ValueError(f"Unsupported input type {suffix!r}. Supported extensions: {supported}")
    if not source.exists():
        raise FileNotFoundError(source)

    technical = (
        _profile_pdf(source, selected_pages)
        if suffix in PDF_SUFFIXES
        else _profile_image(source)
    )
    warnings: list[str] = []
    if not technical["vector_geometry"]:
        warnings.append("No reusable vector geometry was detected; scale must be calibrated from dimensions or a known reference.")
    if not technical["extractable_text"]:
        warnings.append("No directly extractable text was detected; OCR is required for dimensions and labels.")
    elif not technical["text_semantically_usable"]:
        warnings.append("Text objects exist, but their character encoding is not semantically reliable; OCR is required for dimensions and labels.")
    requires_scale_confirmation = not bool(technical["dimension_text_candidates"])
    if requires_scale_confirmation:
        warnings.append("No reliable scale or dimension string was decoded during profiling; reconstruction must confirm scale visually or by OCR.")
    if technical["geometric_signal_confidence"] < 0.5:
        warnings.append("The input has a weak geometric signal and should be reviewed before definitive IFC export.")

    profile = {
        "schema_version": "1.0",
        "source": {
            "filename": source.name,
            "extension": suffix,
            "size_bytes": source.stat().st_size,
            "sha256": _sha256(source),
        },
        **technical,
        "quality_gate": {
            "ready_for_reconstruction": technical["geometric_signal_confidence"] >= 0.5,
            "requires_scale_confirmation": requires_scale_confirmation,
            "requires_ocr": not technical["text_semantically_usable"],
            "warnings": warnings,
        },
    }
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return profile
