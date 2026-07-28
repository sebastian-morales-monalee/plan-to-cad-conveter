from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .analyze import analyze_input
from .cad_export import export_cad_package, render_dxf_preview
from .ifc_export import export_ifc, export_ifc_tessellated, validate_authoring_ifc
from .input_profile import PDF_SUFFIXES, profile_input
from .model import build_model, export_glb, export_glb_normalized, normalize_pieces
from .open_bim_export import (
    validate_freecad_package,
    write_bonsai_package,
    write_freecad_package,
)
from .pdfprep import (
    SELECTED_PAGES,
    create_view_crops,
    make_subset_pdf,
    prepare_raster_input,
    render_selected_pages,
)
from .preview import (
    create_plan_comparison,
    render_generated_plan,
    render_model_views,
    render_normalized_front,
)
from .schema import BuildingSpec
from .validate import write_validation_report


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RUN_TIMEZONE = ZoneInfo("America/Bogota")
BUNDLED_FREECAD_CMD = (
    REPOSITORY_ROOT
    / "tmp"
    / "runtime"
    / "freecad"
    / "squashfs-root"
    / "usr"
    / "bin"
    / "freecadcmd"
)


def create_run_directory(base: Path, timestamp: datetime | None = None) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    moment = timestamp or datetime.now(RUN_TIMEZONE)
    stem = moment.astimezone(RUN_TIMEZONE).strftime("%Y-%m-%d_%H-%M-%S")
    candidate = base / stem
    suffix = 1
    while candidate.exists():
        candidate = base / f"{stem}_{suffix:02d}"
        suffix += 1
    candidate.mkdir()
    return candidate


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reconstruct the selected architectural drawing set as GLB and IFC."
    )
    parser.add_argument(
        "--input",
        "--pdf",
        dest="input_file",
        type=Path,
        default=REPOSITORY_ROOT / "Exhibit-F-Sample-Floor-Plans.pdf",
        help="Source PDF or raster drawing (PDF, JPG, PNG, TIFF or WebP).",
    )
    parser.add_argument(
        "--freecad-cmd",
        type=Path,
        default=BUNDLED_FREECAD_CMD if BUNDLED_FREECAD_CMD.exists() else None,
        help="Optional FreeCADCmd/freecadcmd executable used to build and validate FCStd.",
    )
    parser.add_argument(
        "--env-file", type=Path, default=REPOSITORY_ROOT / ".env", help="Environment file."
    )
    parser.add_argument(
        "--model",
        default=os.getenv("OPENAI_MODEL", "gpt-5.6-sol"),
        help="OpenAI vision-capable model.",
    )
    parser.add_argument(
        "--reasoning-effort",
        choices=("low", "medium", "high", "xhigh", "max"),
        default="high",
    )
    parser.add_argument(
        "--reuse-spec",
        type=Path,
        help="Skip the API call and use an existing BuildingSpec JSON file.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=REPOSITORY_ROOT / "outputs",
        help="Base directory. Each execution creates a timestamped child directory.",
    )
    parser.add_argument(
        "--allow-provisional",
        action="store_true",
        help="Continue when the automated input quality gate is not ready for reconstruction.",
    )
    return parser


def _write_summary(
    output_root: Path,
    spec: BuildingSpec,
    validation: dict,
    metadata: dict,
    orientation: dict,
    input_profile: dict,
    platform_exports: dict,
    elapsed_seconds: float,
) -> None:
    summary = {
        "project": spec.project_name,
        "elapsed_seconds": round(elapsed_seconds, 2),
        "api": metadata,
        "validation": validation,
        "artifacts": {
            "spec": "spec/building_spec.json",
            "validation": "reports/validation_report.json",
            "ifc_validation": "reports/ifc_validation_report.json",
            "glb": "models/house_2br_2ba.glb",
            "normalized_glb": "models/house_2br_2ba_normalized.glb",
            "ifc": "models/house_2br_2ba.ifc",
            "legacy_tessellated_ifc": "models/house_2br_2ba_tessellated.ifc",
            "input_profile": "reports/input_profile.json",
            "orientation": "orientation.json",
            "model_views": "previews/model_views.png",
            "normalized_front": "previews/normalized_front.png",
            "generated_plan": "previews/generated_plan.png",
            "plan_comparison": "previews/plan_comparison.png",
            "cad_floor_plan": "cad/floor_plan.dxf",
            "cad_elevations": "cad/exterior_elevations.dxf",
            "cad_sections": "cad/building_sections.dxf",
            "cad_complete_set": "cad/complete_architectural_set.dxf",
            "freecad": "freecad/house_2br_2ba.FCStd",
            "freecad_generator": "freecad/generate_freecad_model.py",
            "bonsai_ifc": "bonsai/house_2br_2ba_bonsai.ifc",
            "cad_preview": "previews/cad_complete_set.png",
        },
        "orientation": orientation,
        "input_profile": {
            "classification": input_profile["classification"],
            "recommended_strategy": input_profile["recommended_strategy"],
            "quality_gate": input_profile["quality_gate"],
        },
        "platform_exports": platform_exports,
    }
    (output_root / "run_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    usage = metadata.get("usage", {})
    markdown = f"""# Reconstruction run summary

- Project: {spec.project_name}
- Source sheets: {', '.join(spec.source_sheets)}
- Model: {metadata.get('model', 'reused specification')}
- Response ID: {metadata.get('response_id', 'not applicable')}
- Elapsed time: {elapsed_seconds:.1f} seconds
- Input tokens: {usage.get('input_tokens', 'not reported')}
- Output tokens: {usage.get('output_tokens', 'not reported')}
- Validation: {'PASS' if validation['valid'] else 'FAIL'}
- Input classification: {input_profile['classification']}
- Input strategy: {input_profile['recommended_strategy']}
- Walls/openings/roofs: {len(spec.walls)} / {len(spec.openings)} / {len(spec.roofs)}
- Original GLB: CAD axes (Z-up), preserved for compatibility
- Normalized GLB: Y-up, front toward +Z, grounded at Y=0
- IFC: logical BIM elements with swept solids, openings/fills, types, materials, properties, quantities and spaces
- Comparison IFC: legacy tessellated export retained in this run
- CAD: neutral R2013 DXF in feet with editable plan, elevations and sections
- FreeCAD: native FCStd with parametric primitives and boolean opening cuts
- Bonsai: authoring IFC package; IFC remains the native source of truth

## Important limitations

This is an auditable proof of concept reconstructed from sample estimating drawings. It is not approved for construction, permitting, fabrication, quantity takeoff, or life-safety decisions. Review `spec/building_spec.json`, `reports/validation_report.json`, and the comparison images before relying on any dimension.
"""
    (output_root / "RUN_SUMMARY.md").write_text(markdown, encoding="utf-8")


def run(args: argparse.Namespace) -> Path:
    started = time.monotonic()
    output_root = create_run_directory(args.output_root)
    run_id = output_root.name
    inputs_pages = output_root / "inputs" / "pages"
    inputs_crops = output_root / "inputs" / "crops"
    spec_dir = output_root / "spec"
    reports_dir = output_root / "reports"
    models_dir = output_root / "models"
    previews_dir = output_root / "previews"
    subset = REPOSITORY_ROOT / "tmp" / "pdfs" / f"{run_id}_house_2br_2ba_pages_3_6.pdf"

    if not args.input_file.exists():
        raise FileNotFoundError(args.input_file)

    selected_pages = SELECTED_PAGES if args.input_file.suffix.lower() in PDF_SUFFIXES else (1,)
    input_diagnosis = profile_input(
        args.input_file,
        reports_dir / "input_profile.json",
        selected_pages=selected_pages,
    )
    if not input_diagnosis["quality_gate"]["ready_for_reconstruction"] and not args.allow_provisional:
        raise ValueError(
            "Input quality gate is not ready for reconstruction. Review reports/input_profile.json "
            "or rerun with --allow-provisional to create explicitly provisional outputs."
        )

    if args.input_file.suffix.lower() in PDF_SUFFIXES:
        make_subset_pdf(args.input_file, subset)
        pages = render_selected_pages(args.input_file, inputs_pages)
        crops = create_view_crops(pages, inputs_crops)
        analysis_source = subset
    else:
        pages, crops = prepare_raster_input(args.input_file, inputs_pages, inputs_crops)
        analysis_source = args.input_file

    metadata: dict = {}
    if args.reuse_spec:
        spec = BuildingSpec.model_validate_json(args.reuse_spec.read_text(encoding="utf-8"))
        spec_dir.mkdir(parents=True, exist_ok=True)
        (spec_dir / "building_spec.json").write_text(
            spec.model_dump_json(indent=2), encoding="utf-8"
        )
        metadata = {
            "source": str(args.reuse_spec),
            "model": "reused specification",
            "api_call_performed": False,
        }
    else:
        spec, metadata = analyze_input(
            analysis_source,
            spec_dir,
            args.env_file,
            args.model,
            args.reasoning_effort,
            input_profile=input_diagnosis,
        )

    validation = write_validation_report(spec, reports_dir / "validation_report.json")
    pieces = build_model(spec)
    export_glb(pieces, models_dir / "house_2br_2ba.glb")
    _, orientation = export_glb_normalized(
        pieces, models_dir / "house_2br_2ba_normalized.glb"
    )
    export_ifc(spec, models_dir / "house_2br_2ba.ifc")
    validate_authoring_ifc(
        models_dir / "house_2br_2ba.ifc",
        spec,
        reports_dir / "ifc_validation_report.json",
    )
    export_ifc_tessellated(
        pieces, models_dir / "house_2br_2ba_tessellated.ifc", spec.project_name
    )
    cad_report = export_cad_package(spec, output_root / "cad")
    render_dxf_preview(
        output_root / "cad" / "floor_plan.dxf",
        previews_dir / "cad_floor_plan.png",
    )
    render_dxf_preview(
        output_root / "cad" / "complete_architectural_set.dxf",
        previews_dir / "cad_complete_set.png",
    )
    freecad_result = write_freecad_package(
        spec, output_root / "freecad", args.freecad_cmd
    )
    freecad_validation = validate_freecad_package(output_root / "freecad")
    bonsai_report = write_bonsai_package(
        models_dir / "house_2br_2ba.ifc", output_root / "bonsai", spec
    )
    platform_exports = {
        "cad": cad_report,
        "freecad": freecad_validation,
        "bonsai": bonsai_report,
    }
    render_model_views(pieces, previews_dir / "model_views.png")
    normalized_pieces, _ = normalize_pieces(pieces)
    render_normalized_front(normalized_pieces, previews_dir / "normalized_front.png")
    generated_plan = render_generated_plan(spec, previews_dir / "generated_plan.png")
    create_plan_comparison(
        crops["floor_plan"], generated_plan, previews_dir / "plan_comparison.png"
    )

    elapsed = time.monotonic() - started
    orientation["run_id"] = run_id
    orientation["timezone"] = str(RUN_TIMEZONE)
    (output_root / "orientation.json").write_text(
        json.dumps(orientation, indent=2), encoding="utf-8"
    )
    _write_summary(
        output_root,
        spec,
        validation,
        metadata,
        orientation,
        input_diagnosis,
        platform_exports,
        elapsed,
    )
    if subset.exists():
        subset.unlink()
    return output_root


def main() -> None:
    args = _parser().parse_args()
    output = run(args)
    print(f"Pipeline completed. Artifacts: {output}")


if __name__ == "__main__":
    main()
