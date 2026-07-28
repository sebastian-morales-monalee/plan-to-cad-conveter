from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Callable

import ezdxf
from ezdxf import units
from ezdxf.addons.drawing import matplotlib as ezdxf_matplotlib
from ezdxf.enums import TextEntityAlignment

from .model import _gable_mesh
from .schema import BuildingSpec, Opening, Point2D, WallSegment
from .validate import wall_length


DXF_VERSION = "R2013"
LAYERS = {
    "A-WALL": {"color": 7, "lineweight": 35},
    "A-DOOR": {"color": 30, "lineweight": 25},
    "A-WIND": {"color": 4, "lineweight": 25},
    "A-COLS": {"color": 2, "lineweight": 30},
    "A-ROOF": {"color": 8, "lineweight": 18},
    "A-SPACE": {"color": 3, "lineweight": 13, "linetype": "DASHED"},
    "A-ANNO-TEXT": {"color": 7, "lineweight": 13},
    "A-ANNO-DIMS": {"color": 6, "lineweight": 13},
    "A-SLAB": {"color": 9, "lineweight": 25},
    "A-SECTION": {"color": 1, "lineweight": 35},
}


def _document() -> ezdxf.document.Drawing:
    document = ezdxf.new(DXF_VERSION, setup=True)
    document.units = units.FT
    document.header["$INSUNITS"] = units.FT
    document.header["$MEASUREMENT"] = 0
    for name, attributes in LAYERS.items():
        if name not in document.layers:
            document.layers.add(name, **attributes)
    return document


def _translated(point: tuple[float, float], origin: tuple[float, float]) -> tuple[float, float]:
    return point[0] + origin[0], point[1] + origin[1]


def _add_text(
    layout,
    value: str,
    point: tuple[float, float],
    height: float,
    centered: bool = False,
) -> None:
    entity = layout.add_text(
        value, height=height, dxfattribs={"layer": "A-ANNO-TEXT"}
    )
    entity.set_placement(
        point,
        align=TextEntityAlignment.MIDDLE_CENTER if centered else TextEntityAlignment.LEFT,
    )


def _wall_point(wall: WallSegment, distance: float) -> tuple[float, float]:
    length = wall_length(wall)
    ratio = distance / length
    return (
        wall.start.x_ft + (wall.end.x_ft - wall.start.x_ft) * ratio,
        wall.start.y_ft + (wall.end.y_ft - wall.start.y_ft) * ratio,
    )


def _span_polygon(wall: WallSegment, start_offset: float, end_offset: float):
    start = _wall_point(wall, start_offset)
    end = _wall_point(wall, end_offset)
    length = wall_length(wall)
    ux = (wall.end.x_ft - wall.start.x_ft) / length
    uy = (wall.end.y_ft - wall.start.y_ft) / length
    nx, ny = -uy * wall.thickness_ft / 2.0, ux * wall.thickness_ft / 2.0
    return [
        (start[0] + nx, start[1] + ny),
        (end[0] + nx, end[1] + ny),
        (end[0] - nx, end[1] - ny),
        (start[0] - nx, start[1] - ny),
    ]


def _add_wall_plan(
    layout,
    wall: WallSegment,
    openings: list[Opening],
    origin: tuple[float, float],
) -> None:
    cursor = 0.0
    for opening in sorted(openings, key=lambda item: item.offset_from_wall_start_ft):
        start = max(cursor, opening.offset_from_wall_start_ft)
        if start > cursor + 0.01:
            polygon = [_translated(point, origin) for point in _span_polygon(wall, cursor, start)]
            layout.add_lwpolyline(polygon, close=True, dxfattribs={"layer": "A-WALL"})
        cursor = max(cursor, opening.offset_from_wall_start_ft + opening.width_ft)
    if cursor < wall_length(wall) - 0.01:
        polygon = [_translated(point, origin) for point in _span_polygon(wall, cursor, wall_length(wall))]
        layout.add_lwpolyline(polygon, close=True, dxfattribs={"layer": "A-WALL"})


def _add_opening_plan(
    layout,
    wall: WallSegment,
    opening: Opening,
    origin: tuple[float, float],
) -> None:
    length = wall_length(wall)
    ux = (wall.end.x_ft - wall.start.x_ft) / length
    uy = (wall.end.y_ft - wall.start.y_ft) / length
    nx, ny = -uy, ux
    start = _wall_point(wall, opening.offset_from_wall_start_ft)
    end = _wall_point(wall, opening.offset_from_wall_start_ft + opening.width_ft)
    if opening.kind == "window":
        for factor in (-0.25, 0.0, 0.25):
            offset = wall.thickness_ft * factor
            a = _translated((start[0] + nx * offset, start[1] + ny * offset), origin)
            b = _translated((end[0] + nx * offset, end[1] + ny * offset), origin)
            layout.add_line(a, b, dxfattribs={"layer": "A-WIND"})
        return
    if opening.kind == "open_passage":
        return
    hinge = _translated(start, origin)
    closed = _translated(end, origin)
    opened = _translated(
        (start[0] + nx * opening.width_ft, start[1] + ny * opening.width_ft), origin
    )
    layout.add_line(hinge, closed, dxfattribs={"layer": "A-DOOR"})
    layout.add_line(hinge, opened, dxfattribs={"layer": "A-DOOR"})
    wall_angle = math.degrees(math.atan2(uy, ux))
    layout.add_arc(
        center=hinge,
        radius=opening.width_ft,
        start_angle=wall_angle,
        end_angle=wall_angle + 90.0,
        dxfattribs={"layer": "A-DOOR"},
    )


def _add_simple_dimension(
    layout,
    start: tuple[float, float],
    end: tuple[float, float],
    offset: tuple[float, float],
    text: str,
) -> None:
    a = (start[0] + offset[0], start[1] + offset[1])
    b = (end[0] + offset[0], end[1] + offset[1])
    layout.add_line(start, a, dxfattribs={"layer": "A-ANNO-DIMS"})
    layout.add_line(end, b, dxfattribs={"layer": "A-ANNO-DIMS"})
    layout.add_line(a, b, dxfattribs={"layer": "A-ANNO-DIMS"})
    for point in (a, b):
        layout.add_line(
            (point[0] - 0.18, point[1] - 0.18),
            (point[0] + 0.18, point[1] + 0.18),
            dxfattribs={"layer": "A-ANNO-DIMS"},
        )
    midpoint = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    entity = layout.add_text(text, height=0.45, dxfattribs={"layer": "A-ANNO-DIMS"})
    entity.set_placement(midpoint, align=TextEntityAlignment.MIDDLE_CENTER)


def add_floor_plan(
    layout,
    spec: BuildingSpec,
    origin: tuple[float, float] = (0.0, 0.0),
    include_title: bool = True,
) -> None:
    openings_by_wall: dict[str, list[Opening]] = {}
    for opening in spec.openings:
        openings_by_wall.setdefault(opening.wall_id, []).append(opening)
    wall_map = {wall.id: wall for wall in spec.walls}
    for wall in spec.walls:
        _add_wall_plan(layout, wall, openings_by_wall.get(wall.id, []), origin)
    for opening in spec.openings:
        _add_opening_plan(layout, wall_map[opening.wall_id], opening, origin)
    for column in spec.columns:
        x = column.center.x_ft - column.width_ft / 2.0 + origin[0]
        y = column.center.y_ft - column.depth_ft / 2.0 + origin[1]
        layout.add_lwpolyline(
            [(x, y), (x + column.width_ft, y), (x + column.width_ft, y + column.depth_ft), (x, y + column.depth_ft)],
            close=True,
            dxfattribs={"layer": "A-COLS"},
        )
    for room in spec.rooms:
        if len(room.polygon) < 3:
            continue
        polygon = [(point.x_ft + origin[0], point.y_ft + origin[1]) for point in room.polygon]
        layout.add_lwpolyline(polygon, close=True, dxfattribs={"layer": "A-SPACE"})
        center = (
            sum(point[0] for point in polygon) / len(polygon),
            sum(point[1] for point in polygon) / len(polygon),
        )
        _add_text(layout, room.name, center, 0.5, centered=True)
    for roof in spec.roofs:
        rectangle = [
            (roof.x_min_ft + origin[0], roof.y_min_ft + origin[1]),
            (roof.x_max_ft + origin[0], roof.y_min_ft + origin[1]),
            (roof.x_max_ft + origin[0], roof.y_max_ft + origin[1]),
            (roof.x_min_ft + origin[0], roof.y_max_ft + origin[1]),
        ]
        layout.add_lwpolyline(rectangle, close=True, dxfattribs={"layer": "A-ROOF"})
    _add_simple_dimension(
        layout,
        (origin[0], origin[1]),
        (origin[0] + spec.overall_width_ft, origin[1]),
        (0.0, -2.0),
        f"{spec.overall_width_ft:.3f} ft",
    )
    _add_simple_dimension(
        layout,
        (origin[0], origin[1]),
        (origin[0], origin[1] + spec.overall_depth_ft),
        (-2.0, 0.0),
        f"{spec.overall_depth_ft:.3f} ft",
    )
    if include_title:
        _add_text(
            layout,
            "FLOOR PLAN - EDITABLE RECONSTRUCTION",
            (origin[0], origin[1] - 4.0),
            0.8,
        )


def _exterior_walls(spec: BuildingSpec) -> dict[str, WallSegment]:
    walls = [wall for wall in spec.walls if wall.kind == "exterior"]
    horizontal = [wall for wall in walls if abs(wall.end.x_ft - wall.start.x_ft) >= abs(wall.end.y_ft - wall.start.y_ft)]
    vertical = [wall for wall in walls if wall not in horizontal]
    return {
        "front": min(horizontal, key=lambda wall: (wall.start.y_ft + wall.end.y_ft) / 2.0),
        "rear": max(horizontal, key=lambda wall: (wall.start.y_ft + wall.end.y_ft) / 2.0),
        "left": min(vertical, key=lambda wall: (wall.start.x_ft + wall.end.x_ft) / 2.0),
        "right": max(vertical, key=lambda wall: (wall.start.x_ft + wall.end.x_ft) / 2.0),
    }


def _roof_projector(view: str) -> Callable[[tuple[float, float, float]], tuple[float, float]]:
    if view == "front":
        return lambda point: (point[0], point[2])
    if view == "rear":
        return lambda point: (-point[0], point[2])
    if view == "left":
        return lambda point: (point[1], point[2])
    return lambda point: (-point[1], point[2])


def _convex_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(unique) <= 2:
        return unique

    def cross(origin, first, second):
        return (first[0] - origin[0]) * (second[1] - origin[1]) - (
            first[1] - origin[1]
        ) * (second[0] - origin[0])

    lower = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def add_elevation(
    layout,
    spec: BuildingSpec,
    view: str,
    origin: tuple[float, float] = (0.0, 0.0),
) -> None:
    wall = _exterior_walls(spec)[view]
    length = wall_length(wall)
    layout.add_lwpolyline(
        [origin, (origin[0] + length, origin[1]), (origin[0] + length, origin[1] + wall.height_ft), (origin[0], origin[1] + wall.height_ft)],
        close=True,
        dxfattribs={"layer": "A-WALL"},
    )
    for opening in sorted(
        (item for item in spec.openings if item.wall_id == wall.id),
        key=lambda item: item.offset_from_wall_start_ft,
    ):
        x = origin[0] + opening.offset_from_wall_start_ft
        y = origin[1] + opening.sill_height_ft
        layer = "A-WIND" if opening.kind == "window" else "A-DOOR"
        layout.add_lwpolyline(
            [(x, y), (x + opening.width_ft, y), (x + opening.width_ft, y + opening.height_ft), (x, y + opening.height_ft)],
            close=True,
            dxfattribs={"layer": layer},
        )
    projector = _roof_projector(view)
    for roof in spec.roofs:
        mesh = _gable_mesh(
            roof.x_min_ft,
            roof.y_min_ft,
            roof.x_max_ft,
            roof.y_max_ft,
            roof.ridge_axis,
            roof.eave_height_ft,
            roof.slope_rise_per_12,
        )
        hull = _convex_hull([projector(tuple(vertex)) for vertex in mesh.vertices])
        if len(hull) >= 2:
            layout.add_lwpolyline(
                [_translated(point, origin) for point in hull],
                close=len(hull) >= 3,
                dxfattribs={"layer": "A-ROOF"},
            )
    layout.add_line(
        (origin[0] - 1.0, origin[1]),
        (origin[0] + length + 1.0, origin[1]),
        dxfattribs={"layer": "A-ANNO-DIMS"},
    )
    _add_text(layout, f"{view.upper()} ELEVATION", (origin[0], origin[1] - 2.0), 0.7)


def add_section(
    layout,
    spec: BuildingSpec,
    direction: str,
    origin: tuple[float, float] = (0.0, 0.0),
) -> None:
    span = spec.overall_depth_ft if direction == "transverse" else spec.overall_width_ft
    wall_height = spec.exterior_wall_height_ft
    slab = spec.slab_thickness_ft
    layout.add_lwpolyline(
        [(origin[0], origin[1] - slab), (origin[0] + span, origin[1] - slab), (origin[0] + span, origin[1]), (origin[0], origin[1])],
        close=True,
        dxfattribs={"layer": "A-SLAB"},
    )
    for x in (origin[0], origin[0] + span - 0.5):
        layout.add_lwpolyline(
            [(x, origin[1]), (x + 0.5, origin[1]), (x + 0.5, origin[1] + wall_height), (x, origin[1] + wall_height)],
            close=True,
            dxfattribs={"layer": "A-SECTION"},
        )
    main_roof = next((roof for roof in spec.roofs if roof.kind == "main_gable"), spec.roofs[0])
    rise = span / 2.0 * main_roof.slope_rise_per_12 / 12.0
    if direction == "transverse" and main_roof.ridge_axis == "x" or direction == "longitudinal" and main_roof.ridge_axis == "y":
        roof_points = [
            (origin[0] - main_roof.overhang_ft, origin[1] + main_roof.eave_height_ft),
            (origin[0] + span / 2.0, origin[1] + main_roof.eave_height_ft + rise),
            (origin[0] + span + main_roof.overhang_ft, origin[1] + main_roof.eave_height_ft),
        ]
    else:
        roof_points = [
            (origin[0] - main_roof.overhang_ft, origin[1] + main_roof.eave_height_ft),
            (origin[0] + span + main_roof.overhang_ft, origin[1] + main_roof.eave_height_ft),
        ]
    layout.add_lwpolyline(roof_points, dxfattribs={"layer": "A-ROOF"})
    _add_text(
        layout,
        f"{direction.upper()} BUILDING SECTION",
        (origin[0], origin[1] - 2.0),
        0.7,
    )


def _save(document: ezdxf.document.Drawing, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    document.saveas(destination)
    return destination


def _validate_dxf(path: Path) -> dict:
    document = ezdxf.readfile(path)
    auditor = document.audit()
    modelspace = document.modelspace()
    return {
        "filename": path.name,
        "dxf_version": document.acad_release,
        "units": "feet" if document.units == units.FT else str(document.units),
        "entity_count": len(modelspace),
        "entity_types": dict(sorted(Counter(entity.dxftype() for entity in modelspace).items())),
        "layer_count": len(document.layers),
        "audit_error_count": len(auditor.errors),
        "audit_fix_count": len(auditor.fixes),
    }


def export_cad_package(spec: BuildingSpec, destination: Path) -> dict:
    destination.mkdir(parents=True, exist_ok=True)
    outputs = {}

    floor_document = _document()
    add_floor_plan(floor_document.modelspace(), spec)
    outputs["floor_plan"] = _save(floor_document, destination / "floor_plan.dxf")

    elevations_document = _document()
    elevations = elevations_document.modelspace()
    add_elevation(elevations, spec, "front", (0.0, 0.0))
    add_elevation(elevations, spec, "rear", (55.0, 0.0))
    add_elevation(elevations, spec, "left", (0.0, -25.0))
    add_elevation(elevations, spec, "right", (55.0, -25.0))
    outputs["exterior_elevations"] = _save(
        elevations_document, destination / "exterior_elevations.dxf"
    )

    sections_document = _document()
    sections = sections_document.modelspace()
    add_section(sections, spec, "transverse", (0.0, 0.0))
    add_section(sections, spec, "longitudinal", (45.0, 0.0))
    outputs["building_sections"] = _save(
        sections_document, destination / "building_sections.dxf"
    )

    complete_document = _document()
    complete = complete_document.modelspace()
    add_floor_plan(complete, spec, (0.0, 0.0))
    add_elevation(complete, spec, "front", (55.0, 0.0))
    add_elevation(complete, spec, "rear", (105.0, 0.0))
    add_elevation(complete, spec, "left", (55.0, -25.0))
    add_elevation(complete, spec, "right", (105.0, -25.0))
    add_section(complete, spec, "transverse", (0.0, -45.0))
    add_section(complete, spec, "longitudinal", (45.0, -45.0))
    outputs["complete_architectural_set"] = _save(
        complete_document, destination / "complete_architectural_set.dxf"
    )

    layer_manifest = {
        "drawing_units": "feet",
        "dxf_version": DXF_VERSION,
        "layers": LAYERS,
        "compatibility_policy": "Neutral entities only: LINE, LWPOLYLINE, ARC and TEXT.",
    }
    (destination / "cad_layers.json").write_text(
        json.dumps(layer_manifest, indent=2), encoding="utf-8"
    )
    validation = {name: _validate_dxf(path) for name, path in outputs.items()}
    report = {
        "valid": all(item["audit_error_count"] == 0 for item in validation.values()),
        "files": validation,
        "source_counts": {
            "walls": len(spec.walls),
            "openings": len(spec.openings),
            "rooms": len(spec.rooms),
            "roofs": len(spec.roofs),
        },
        "limitations": [
            "DXF entities are editable CAD linework, not native BIM objects.",
            "Elevations and sections are deterministic reconstructions from BuildingSpec and require design review.",
        ],
    }
    (destination / "cad_export_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return report


def render_dxf_preview(source: Path, destination: Path) -> Path:
    document = ezdxf.readfile(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ezdxf_matplotlib.qsave(document.modelspace(), destination, bg="#f7f5ef", fg="#202020", dpi=180)
    return destination
