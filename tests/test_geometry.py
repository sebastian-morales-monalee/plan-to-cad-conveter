from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
import trimesh
import fitz
import ifcopenshell
import ezdxf

from orthographic_to_cad.cad_export import export_cad_package
from orthographic_to_cad.ifc_export import export_ifc, validate_authoring_ifc
from orthographic_to_cad.input_profile import profile_input
from orthographic_to_cad.open_bim_export import write_bonsai_package, write_freecad_package
from orthographic_to_cad.model import build_model, export_glb, export_glb_normalized
from orthographic_to_cad.pipeline import create_run_directory
from orthographic_to_cad.schema import BuildingSpec
from orthographic_to_cad.validate import validate_spec


def sample_spec() -> BuildingSpec:
    evidence = [{"sheet": "A1.11", "view": "floor plan", "observation": "test fixture"}]
    walls = [
        {
            "id": "front", "label": "Front", "kind": "exterior",
            "start": {"x_ft": 0, "y_ft": 0}, "end": {"x_ft": 20, "y_ft": 0},
            "thickness_ft": 0.5, "bottom_elevation_ft": 0, "height_ft": 9,
            "confidence": 1, "evidence": evidence,
        },
        {
            "id": "right", "label": "Right", "kind": "exterior",
            "start": {"x_ft": 20, "y_ft": 0}, "end": {"x_ft": 20, "y_ft": 12},
            "thickness_ft": 0.5, "bottom_elevation_ft": 0, "height_ft": 9,
            "confidence": 1, "evidence": evidence,
        },
        {
            "id": "rear", "label": "Rear", "kind": "exterior",
            "start": {"x_ft": 20, "y_ft": 12}, "end": {"x_ft": 0, "y_ft": 12},
            "thickness_ft": 0.5, "bottom_elevation_ft": 0, "height_ft": 9,
            "confidence": 1, "evidence": evidence,
        },
        {
            "id": "left", "label": "Left", "kind": "exterior",
            "start": {"x_ft": 0, "y_ft": 12}, "end": {"x_ft": 0, "y_ft": 0},
            "thickness_ft": 0.5, "bottom_elevation_ft": 0, "height_ft": 9,
            "confidence": 1, "evidence": evidence,
        },
    ]
    return BuildingSpec.model_validate(
        {
            "schema_version": "1.0", "project_name": "Test house", "units": "feet",
            "coordinate_reference": "origin front-left", "source_sheets": ["A1.11"],
            "gross_area_sqft": 240, "overall_width_ft": 20, "overall_depth_ft": 12,
            "floor_elevation_ft": 0, "slab_thickness_ft": 0.33, "exterior_wall_height_ft": 9,
            "walls": walls,
            "openings": [
                {
                    "id": "front_door", "label": "Front door", "kind": "door",
                    "wall_id": "front", "offset_from_wall_start_ft": 8.5,
                    "width_ft": 3, "height_ft": 6.67, "sill_height_ft": 0,
                    "confidence": 1, "evidence": evidence,
                }
            ] + [
                {
                    "id": f"window_{index}", "label": "Window", "kind": "window",
                    "wall_id": wall_id, "offset_from_wall_start_ft": 3,
                    "width_ft": 3, "height_ft": 5, "sill_height_ft": 2,
                    "confidence": 1, "evidence": evidence,
                }
                for index, wall_id in enumerate(("front", "right", "rear", "left"), start=1)
            ],
            "columns": [],
            "roofs": [
                {
                    "id": "main_roof", "label": "Main roof", "kind": "main_gable",
                    "x_min_ft": -1, "y_min_ft": -1, "x_max_ft": 21, "y_max_ft": 13,
                    "ridge_axis": "x", "eave_height_ft": 9, "slope_rise_per_12": 6,
                    "overhang_ft": 1, "confidence": 1, "evidence": evidence,
                }
            ],
            "rooms": [], "assumptions": [], "conflicts": [], "notes": [],
        }
    )


def test_spec_builds_valid_glb(tmp_path: Path) -> None:
    spec = sample_spec()
    report = validate_spec(spec)
    assert report["valid"], report
    pieces = build_model(spec)
    destination = export_glb(pieces, tmp_path / "model.glb")
    assert destination.stat().st_size > 1000
    loaded = trimesh.load(destination)
    assert len(loaded.geometry) >= 10


def test_normalized_glb_is_y_up_centered_and_grounded(tmp_path: Path) -> None:
    pieces = build_model(sample_spec())
    source_vertices = np.vstack([piece.mesh.vertices for piece in pieces])
    source_extents = source_vertices.max(axis=0) - source_vertices.min(axis=0)
    destination, metadata = export_glb_normalized(
        pieces, tmp_path / "model_normalized.glb"
    )
    normalized = trimesh.load(destination, force="scene")
    normalized_extents = normalized.bounds[1] - normalized.bounds[0]

    assert normalized.bounds[0, 1] == pytest.approx(0.0, abs=1.0e-5)
    assert normalized.bounds[:, 0].mean() == pytest.approx(0.0, abs=1.0e-5)
    assert normalized.bounds[:, 2].mean() == pytest.approx(0.0, abs=1.0e-5)
    assert normalized_extents[0] == pytest.approx(source_extents[0], rel=1.0e-5)
    assert normalized_extents[1] == pytest.approx(source_extents[2], rel=1.0e-5)
    assert normalized_extents[2] == pytest.approx(source_extents[1], rel=1.0e-5)
    assert normalized.has_camera
    assert metadata["normalized_coordinate_system"]["up_axis"] == "+Y"
    assert metadata["normalized_coordinate_system"]["front_axis"] == "+Z"


def test_timestamped_run_directories_are_unique(tmp_path: Path) -> None:
    timestamp = datetime(2026, 7, 27, 14, 35, 42, tzinfo=ZoneInfo("America/Bogota"))
    first = create_run_directory(tmp_path, timestamp)
    second = create_run_directory(tmp_path, timestamp)
    assert first.name == "2026-07-27_14-35-42"
    assert second.name == "2026-07-27_14-35-42_01"


def test_vector_pdf_is_profiled_before_reconstruction(tmp_path: Path) -> None:
    source = tmp_path / "vector_plan.pdf"
    document = fitz.open()
    page = document.new_page(width=600, height=400)
    shape = page.new_shape()
    shape.draw_rect(fitz.Rect(50, 50, 550, 350))
    for offset in range(0, 200, 10):
        shape.draw_line(fitz.Point(100 + offset, 100), fitz.Point(100 + offset, 300))
    shape.finish(width=1)
    shape.commit()
    page.insert_text((80, 40), "FLOOR PLAN 20 ft x 12 ft")
    document.save(source)
    document.close()

    destination = tmp_path / "input_profile.json"
    profile = profile_input(source, destination)

    assert profile["classification"] == "vector_pdf"
    assert profile["vector_geometry"] is True
    assert profile["text_semantically_usable"] is True
    assert profile["quality_gate"]["ready_for_reconstruction"] is True
    assert destination.exists()


def test_authoring_ifc_uses_logical_walls_voids_fills_and_swept_solids(tmp_path: Path) -> None:
    spec = sample_spec()
    destination = export_ifc(spec, tmp_path / "authoring.ifc")
    report = validate_authoring_ifc(destination, spec)
    model = ifcopenshell.open(destination)

    assert report["valid"] is True
    assert len(model.by_type("IfcWallStandardCase")) == len(spec.walls)
    assert len(model.by_type("IfcOpeningElement")) == len(spec.openings)
    assert len(model.by_type("IfcRelVoidsElement")) == len(spec.openings)
    assert len(model.by_type("IfcRelFillsElement")) == len(spec.openings)
    assert len(model.by_type("IfcExtrudedAreaSolid")) > 0
    assert len(model.by_type("IfcTriangulatedFaceSet")) == 0
    assert len(model.by_type("IfcPropertySet")) > 0
    assert len(model.by_type("IfcElementQuantity")) > 0


def test_neutral_dxf_package_is_editable_and_auditable(tmp_path: Path) -> None:
    spec = sample_spec()
    report = export_cad_package(spec, tmp_path / "cad")

    assert report["valid"] is True
    assert set(report["files"]) == {
        "floor_plan",
        "exterior_elevations",
        "building_sections",
        "complete_architectural_set",
    }
    for file_report in report["files"].values():
        source = tmp_path / "cad" / file_report["filename"]
        drawing = ezdxf.readfile(source)
        assert drawing.units == ezdxf.units.FT
        assert len(drawing.modelspace()) > 0
        assert file_report["audit_error_count"] == 0


def test_open_bim_packages_include_freecad_generator_and_bonsai_ifc(tmp_path: Path) -> None:
    spec = sample_spec()
    freecad = tmp_path / "freecad"
    result = write_freecad_package(spec, freecad)
    assert (freecad / "generate_freecad_model.py").exists()
    assert (freecad / "building_spec.json").exists()
    assert result["fcstd_created"] is False

    source_ifc = export_ifc(spec, tmp_path / "source.ifc")
    report = write_bonsai_package(source_ifc, tmp_path / "bonsai", spec)
    assert report["valid"] is True
    assert (tmp_path / "bonsai" / "house_2br_2ba_bonsai.ifc").exists()
    assert report["counts"]["walls"] == len(spec.walls)
