from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import ifcopenshell

from .schema import BuildingSpec


FREECAD_GENERATOR = r'''from __future__ import annotations

import json
import math
import re
from pathlib import Path

import FreeCAD as App
import Part


FT_TO_MM = 304.8
HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "building_spec.json"
OUTPUT_PATH = HERE / "house_2br_2ba.FCStd"
REPORT_PATH = HERE / "freecad_validation_report.json"


def mm(value):
    return float(value) * FT_TO_MM


def safe_name(value):
    name = re.sub(r"[^A-Za-z0-9_]", "_", value)
    if not name or name[0].isdigit():
        name = "Object_" + name
    return name


def add_property(obj, property_type, name, value, group="Orthographic Reconstruction"):
    if name not in obj.PropertiesList:
        obj.addProperty(property_type, name, group)
    setattr(obj, name, value)


def oriented_box(doc, name, label, length, width, height, start_x, start_y, bottom, angle_deg):
    box = doc.addObject("Part::Box", safe_name(name))
    box.Label = label
    box.Length = length
    box.Width = width
    box.Height = height
    angle = math.radians(angle_deg)
    ux, uy = math.cos(angle), math.sin(angle)
    base_x = start_x + uy * width / 2.0
    base_y = start_y - ux * width / 2.0
    box.Placement = App.Placement(
        App.Vector(base_x, base_y, bottom),
        App.Rotation(App.Vector(0, 0, 1), angle_deg),
    )
    return box


spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
doc = App.newDocument("Orthographic2CAD")

groups = {}
for name, label in (
    ("Slabs", "Slabs"),
    ("Walls", "Walls - edit source boxes and opening tools"),
    ("Openings", "Opening tools"),
    ("Doors", "Doors"),
    ("Windows", "Windows"),
    ("Columns", "Columns"),
    ("Roofs", "Roofs"),
    ("Spaces", "Spaces"),
):
    group = doc.addObject("App::DocumentObjectGroup", name)
    group.Label = label
    groups[name] = group

metadata = doc.addObject("App::FeaturePython", "ProjectMetadata")
metadata.Label = spec["project_name"]
add_property(metadata, "App::PropertyString", "SourceSchemaVersion", spec["schema_version"])
add_property(metadata, "App::PropertyString", "SourceUnits", spec["units"])
add_property(metadata, "App::PropertyArea", "GrossArea", f"{spec['gross_area_sqft']} ft^2")
add_property(metadata, "App::PropertyString", "CoordinateReference", spec["coordinate_reference"])

slab = doc.addObject("Part::Box", "FloorSlab")
slab.Label = "Floor Slab"
slab.Length = mm(spec["overall_width_ft"])
slab.Width = mm(spec["overall_depth_ft"])
slab.Height = mm(spec["slab_thickness_ft"])
slab.Placement.Base = App.Vector(0, 0, mm(spec["floor_elevation_ft"] - spec["slab_thickness_ft"]))
add_property(slab, "App::PropertyString", "IfcClass", "IfcSlab")
add_property(slab, "App::PropertyString", "PredefinedType", "FLOOR")
groups["Slabs"].addObject(slab)

openings_by_wall = {}
for opening in spec["openings"]:
    openings_by_wall.setdefault(opening["wall_id"], []).append(opening)

wall_objects = {}
for wall in spec["walls"]:
    dx = wall["end"]["x_ft"] - wall["start"]["x_ft"]
    dy = wall["end"]["y_ft"] - wall["start"]["y_ft"]
    length_ft = math.hypot(dx, dy)
    angle_deg = math.degrees(math.atan2(dy, dx))
    wall_openings = sorted(
        openings_by_wall.get(wall["id"], []),
        key=lambda item: item["offset_from_wall_start_ft"],
    )
    source_name = wall["id"] + ("_Source" if wall_openings else "")
    source = oriented_box(
        doc,
        source_name,
        wall["label"] + (" - source solid" if wall_openings else ""),
        mm(length_ft),
        mm(wall["thickness_ft"]),
        mm(wall["height_ft"]),
        mm(wall["start"]["x_ft"]),
        mm(wall["start"]["y_ft"]),
        mm(wall["bottom_elevation_ft"]),
        angle_deg,
    )
    current = source
    for index, opening in enumerate(wall_openings, start=1):
        ux, uy = dx / length_ft, dy / length_ft
        opening_start_x = wall["start"]["x_ft"] + ux * opening["offset_from_wall_start_ft"]
        opening_start_y = wall["start"]["y_ft"] + uy * opening["offset_from_wall_start_ft"]
        tool = oriented_box(
            doc,
            "OpeningTool_" + opening["id"],
            "Opening tool: " + opening["label"],
            mm(opening["width_ft"]),
            mm(wall["thickness_ft"]) + 20.0,
            mm(opening["height_ft"]),
            mm(opening_start_x),
            mm(opening_start_y),
            mm(wall["bottom_elevation_ft"] + opening["sill_height_ft"]),
            angle_deg,
        )
        add_property(tool, "App::PropertyString", "OpeningId", opening["id"])
        add_property(tool, "App::PropertyString", "HostWallId", wall["id"])
        groups["Openings"].addObject(tool)
        cut_name = wall["id"] if index == len(wall_openings) else f"{wall['id']}_Cut_{index:02d}"
        cut = doc.addObject("Part::Cut", safe_name(cut_name))
        cut.Base = current
        cut.Tool = tool
        current = cut
    current.Label = wall["label"]
    add_property(current, "App::PropertyString", "IfcClass", "IfcWall")
    add_property(current, "App::PropertyString", "SourceWallId", wall["id"])
    add_property(current, "App::PropertyString", "WallKind", wall["kind"])
    add_property(current, "App::PropertyFloat", "SourceConfidence", float(wall["confidence"]))
    add_property(current, "App::PropertyLength", "LogicalLength", mm(length_ft))
    add_property(current, "App::PropertyLength", "LogicalThickness", mm(wall["thickness_ft"]))
    add_property(current, "App::PropertyLength", "LogicalHeight", mm(wall["height_ft"]))
    groups["Walls"].addObject(current)
    wall_objects[wall["id"]] = (wall, angle_deg, dx / length_ft, dy / length_ft)

for opening in spec["openings"]:
    if opening["kind"] == "open_passage":
        continue
    wall, angle_deg, ux, uy = wall_objects[opening["wall_id"]]
    start_x = wall["start"]["x_ft"] + ux * opening["offset_from_wall_start_ft"]
    start_y = wall["start"]["y_ft"] + uy * opening["offset_from_wall_start_ft"]
    thickness = max(0.08, wall["thickness_ft"] * 0.32)
    element = oriented_box(
        doc,
        opening["id"],
        opening["label"],
        mm(opening["width_ft"]),
        mm(thickness),
        mm(opening["height_ft"]),
        mm(start_x),
        mm(start_y),
        mm(wall["bottom_elevation_ft"] + opening["sill_height_ft"]),
        angle_deg,
    )
    ifc_class = "IfcWindow" if opening["kind"] == "window" else "IfcDoor"
    add_property(element, "App::PropertyString", "IfcClass", ifc_class)
    add_property(element, "App::PropertyString", "HostWallId", opening["wall_id"])
    add_property(element, "App::PropertyFloat", "SourceConfidence", float(opening["confidence"]))
    groups["Windows" if opening["kind"] == "window" else "Doors"].addObject(element)

for column in spec["columns"]:
    item = doc.addObject("Part::Box", safe_name(column["id"]))
    item.Label = column["label"]
    item.Length = mm(column["width_ft"])
    item.Width = mm(column["depth_ft"])
    item.Height = mm(column["height_ft"])
    item.Placement.Base = App.Vector(
        mm(column["center"]["x_ft"] - column["width_ft"] / 2.0),
        mm(column["center"]["y_ft"] - column["depth_ft"] / 2.0),
        mm(column["bottom_elevation_ft"]),
    )
    add_property(item, "App::PropertyString", "IfcClass", "IfcColumn")
    add_property(item, "App::PropertyFloat", "SourceConfidence", float(column["confidence"]))
    groups["Columns"].addObject(item)

for roof in spec["roofs"]:
    x_min, x_max = mm(roof["x_min_ft"]), mm(roof["x_max_ft"])
    y_min, y_max = mm(roof["y_min_ft"]), mm(roof["y_max_ft"])
    eave = mm(roof["eave_height_ft"])
    if roof["ridge_axis"] == "x":
        middle = (y_min + y_max) / 2.0
        ridge = eave + (y_max - y_min) / 2.0 * roof["slope_rise_per_12"] / 12.0
        wire = Part.makePolygon([
            App.Vector(x_min, y_min, eave),
            App.Vector(x_min, middle, ridge),
            App.Vector(x_min, y_max, eave),
            App.Vector(x_min, y_min, eave),
        ])
        shape = Part.Face(wire).extrude(App.Vector(x_max - x_min, 0, 0))
    else:
        middle = (x_min + x_max) / 2.0
        ridge = eave + (x_max - x_min) / 2.0 * roof["slope_rise_per_12"] / 12.0
        wire = Part.makePolygon([
            App.Vector(x_min, y_min, eave),
            App.Vector(middle, y_min, ridge),
            App.Vector(x_max, y_min, eave),
            App.Vector(x_min, y_min, eave),
        ])
        shape = Part.Face(wire).extrude(App.Vector(0, y_max - y_min, 0))
    item = doc.addObject("Part::Feature", safe_name(roof["id"]))
    item.Label = roof["label"]
    item.Shape = shape
    add_property(item, "App::PropertyString", "IfcClass", "IfcRoof")
    add_property(item, "App::PropertyString", "RoofKind", roof["kind"])
    add_property(item, "App::PropertyFloat", "SlopeRisePer12", float(roof["slope_rise_per_12"]))
    add_property(item, "App::PropertyString", "EditNote", "Regenerate after changing roof source parameters in BuildingSpec.")
    groups["Roofs"].addObject(item)

for room in spec["rooms"]:
    if len(room["polygon"]) < 3:
        continue
    points = [App.Vector(mm(point["x_ft"]), mm(point["y_ft"]), 0.0) for point in room["polygon"]]
    points.append(points[0])
    wire = Part.makePolygon(points)
    item = doc.addObject("Part::Feature", safe_name(room["id"]))
    item.Label = room["name"]
    item.Shape = Part.Face(wire).extrude(App.Vector(0, 0, 25.0))
    add_property(item, "App::PropertyString", "IfcClass", "IfcSpace")
    add_property(item, "App::PropertyFloat", "SourceConfidence", float(room["confidence"]))
    groups["Spaces"].addObject(item)

doc.recompute()
doc.saveAs(str(OUTPUT_PATH))
App.closeDocument(doc.Name)
doc = App.openDocument(str(OUTPUT_PATH))
doc.recompute()

type_counts = {}
ifc_counts = {}
invalid_shapes = []
for obj in doc.Objects:
    type_counts[obj.TypeId] = type_counts.get(obj.TypeId, 0) + 1
    if "IfcClass" in obj.PropertiesList:
        value = obj.IfcClass
        ifc_counts[value] = ifc_counts.get(value, 0) + 1
    if hasattr(obj, "Shape") and not obj.Shape.isNull() and not obj.Shape.isValid():
        invalid_shapes.append(obj.Name)

report = {
    "valid": OUTPUT_PATH.exists() and OUTPUT_PATH.stat().st_size > 1000 and not invalid_shapes,
    "freecad_version": ".".join(str(value) for value in App.Version()[:3]),
    "document_name": doc.Name,
    "object_count": len(doc.Objects),
    "type_counts": dict(sorted(type_counts.items())),
    "ifc_semantic_counts": dict(sorted(ifc_counts.items())),
    "parametric_primitives": type_counts.get("Part::Box", 0),
    "parametric_boolean_cuts": type_counts.get("Part::Cut", 0),
    "invalid_shapes": invalid_shapes,
    "reopen_validation": True,
    "output": OUTPUT_PATH.name,
}
REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
'''


def _freecad_executable(explicit: Path | None = None) -> Path | None:
    if explicit and explicit.exists():
        return explicit
    configured = os.getenv("FREECAD_CMD")
    if configured and Path(configured).exists():
        return Path(configured)
    for name in ("FreeCADCmd", "freecadcmd"):
        discovered = shutil.which(name)
        if discovered:
            return Path(discovered)
    return None


def write_freecad_package(
    spec: BuildingSpec,
    destination: Path,
    freecad_cmd: Path | None = None,
) -> dict[str, Any]:
    destination.mkdir(parents=True, exist_ok=True)
    script = destination / "generate_freecad_model.py"
    script.write_text(FREECAD_GENERATOR, encoding="utf-8")
    (destination / "building_spec.json").write_text(
        spec.model_dump_json(indent=2), encoding="utf-8"
    )
    mapping = {
        "source_of_truth": "../spec/building_spec.json",
        "portable_generator_input": "building_spec.json",
        "native_document": "house_2br_2ba.FCStd",
        "groups": ["Slabs", "Walls", "Openings", "Doors", "Windows", "Columns", "Roofs", "Spaces"],
        "editable_strategy": {
            "walls": "Part::Box source solids plus parametric Part::Cut opening operations",
            "doors_windows_columns_slab": "Editable Part::Box primitives",
            "roofs_spaces": "Native Part::Feature solids regenerated from BuildingSpec",
        },
        "units": "FreeCAD internal millimetres; source BuildingSpec feet are converted by 304.8",
        "source_counts": {
            "walls": len(spec.walls),
            "openings": len(spec.openings),
            "rooms": len(spec.rooms),
            "roofs": len(spec.roofs),
        },
    }
    (destination / "freecad_mapping.json").write_text(
        json.dumps(mapping, indent=2), encoding="utf-8"
    )
    executable = _freecad_executable(freecad_cmd)
    result = {
        "generator_script": script.name,
        "freecad_runtime_found": executable is not None,
        "freecad_executable": str(executable) if executable else None,
        "fcstd_created": False,
    }
    if executable:
        completed = subprocess.run(
            [str(executable.resolve()), str(script.resolve())],
            cwd=destination.resolve(),
            text=True,
            capture_output=True,
            timeout=300,
            check=False,
        )
        result.update(
            {
                "return_code": completed.returncode,
                "stdout": completed.stdout[-4000:],
                "stderr": completed.stderr[-4000:],
                "fcstd_created": (destination / "house_2br_2ba.FCStd").exists(),
            }
        )
        if completed.returncode != 0 or not result["fcstd_created"]:
            raise RuntimeError(
                "FreeCAD generation failed. "
                f"Return code: {completed.returncode}. stderr: {completed.stderr[-2000:]}"
            )
    (destination / "freecad_generation_report.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    return result


def validate_freecad_package(destination: Path) -> dict[str, Any]:
    validation_path = destination / "freecad_validation_report.json"
    generation_path = destination / "freecad_generation_report.json"
    generation = json.loads(generation_path.read_text(encoding="utf-8"))
    validation = (
        json.loads(validation_path.read_text(encoding="utf-8"))
        if validation_path.exists()
        else {"valid": False, "reason": "FreeCAD runtime was unavailable; generator script was created but FCStd was not validated."}
    )
    return {"generation": generation, "validation": validation}


def write_bonsai_package(
    source_ifc: Path,
    destination: Path,
    spec: BuildingSpec,
) -> dict[str, Any]:
    destination.mkdir(parents=True, exist_ok=True)
    target_ifc = destination / "house_2br_2ba_bonsai.ifc"
    shutil.copy2(source_ifc, target_ifc)
    model = ifcopenshell.open(target_ifc)
    report = {
        "valid": True,
        "authoring_mode": "Native OpenBIM: IFC is the source of truth; no .blend conversion is required.",
        "schema": model.schema,
        "ifc_file": target_ifc.name,
        "counts": {
            "walls": len(model.by_type("IfcWall")),
            "doors": len(model.by_type("IfcDoor")),
            "windows": len(model.by_type("IfcWindow")),
            "spaces": len(model.by_type("IfcSpace")),
            "opening_relations": len(model.by_type("IfcRelVoidsElement")),
            "fill_relations": len(model.by_type("IfcRelFillsElement")),
            "property_sets": len(model.by_type("IfcPropertySet")),
            "quantity_sets": len(model.by_type("IfcElementQuantity")),
        },
        "expected": {
            "walls": len(spec.walls),
            "spaces": sum(len(room.polygon) >= 3 for room in spec.rooms),
        },
        "open_instructions": [
            "Start a fresh Blender session with a compatible Bonsai installation.",
            "Use File > Open IFC Project, not Blender's standard Open command.",
            f"Select {target_ifc.name} and save edits with File > Save IFC Project.",
        ],
    }
    report["valid"] = (
        report["counts"]["walls"] == report["expected"]["walls"]
        and report["counts"]["spaces"] == report["expected"]["spaces"]
    )
    (destination / "bonsai_project.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    readme = f"""# Bonsai native OpenBIM project

Open `{target_ifc.name}` from a fresh compatible Blender/Bonsai session using **File > Open IFC Project**.

The IFC file is the editable project and source of truth. A `.blend` file is intentionally not supplied because Bonsai authors IFC natively; Blender's standard Open/Save commands do not replace Bonsai's IFC project commands.

The model contains {report['counts']['walls']} walls, {report['counts']['doors']} doors, {report['counts']['windows']} windows, {report['counts']['spaces']} spaces, properties and quantities.
"""
    (destination / "README.md").write_text(readme, encoding="utf-8")
    return report
