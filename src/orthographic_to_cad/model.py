from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from trimesh.scene.cameras import Camera

from .schema import BuildingSpec, Opening, Point2D, WallSegment
from .validate import wall_length


COLORS: dict[str, tuple[int, int, int, int]] = {
    "slab": (170, 170, 170, 255),
    "wall": (224, 216, 197, 255),
    "column": (239, 239, 232, 255),
    "roof": (88, 63, 50, 255),
    "door": (126, 76, 48, 255),
    "window": (83, 160, 190, 190),
}


@dataclass
class ModelPiece:
    name: str
    kind: str
    mesh: trimesh.Trimesh


def _color(mesh: trimesh.Trimesh, kind: str) -> trimesh.Trimesh:
    mesh.visual.vertex_colors = np.tile(COLORS[kind], (len(mesh.vertices), 1))
    return mesh


def _oriented_box(
    start: Point2D,
    end: Point2D,
    thickness: float,
    bottom: float,
    height: float,
) -> trimesh.Trimesh:
    dx = end.x_ft - start.x_ft
    dy = end.y_ft - start.y_ft
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    mesh = trimesh.creation.box(extents=(length, thickness, height))
    transform = np.eye(4)
    transform[:3, :3] = np.array(
        [[ux, -uy, 0.0], [uy, ux, 0.0], [0.0, 0.0, 1.0]], dtype=float
    )
    transform[:3, 3] = np.array(
        [
            (start.x_ft + end.x_ft) / 2,
            (start.y_ft + end.y_ft) / 2,
            bottom + height / 2,
        ]
    )
    mesh.apply_transform(transform)
    return mesh


def _point_along(wall: WallSegment, distance: float) -> Point2D:
    length = wall_length(wall)
    ratio = distance / length
    return Point2D(
        x_ft=wall.start.x_ft + (wall.end.x_ft - wall.start.x_ft) * ratio,
        y_ft=wall.start.y_ft + (wall.end.y_ft - wall.start.y_ft) * ratio,
    )


def _wall_pieces(wall: WallSegment, openings: list[Opening]) -> list[ModelPiece]:
    pieces: list[ModelPiece] = []
    length = wall_length(wall)
    cursor = 0.0

    def add_span(name: str, start_offset: float, end_offset: float, bottom: float, height: float) -> None:
        if end_offset - start_offset < 0.02 or height < 0.02:
            return
        start = _point_along(wall, start_offset)
        end = _point_along(wall, end_offset)
        mesh = _color(_oriented_box(start, end, wall.thickness_ft, bottom, height), "wall")
        pieces.append(ModelPiece(name=name, kind="wall", mesh=mesh))

    for opening in sorted(openings, key=lambda item: item.offset_from_wall_start_ft):
        opening_start = max(cursor, opening.offset_from_wall_start_ft)
        opening_end = min(length, opening.offset_from_wall_start_ft + opening.width_ft)
        add_span(
            f"{wall.id}_full_{len(pieces):02d}",
            cursor,
            opening_start,
            wall.bottom_elevation_ft,
            wall.height_ft,
        )
        add_span(
            f"{wall.id}_{opening.id}_below",
            opening_start,
            opening_end,
            wall.bottom_elevation_ft,
            opening.sill_height_ft,
        )
        top_bottom = wall.bottom_elevation_ft + opening.sill_height_ft + opening.height_ft
        top_height = wall.height_ft - opening.sill_height_ft - opening.height_ft
        add_span(
            f"{wall.id}_{opening.id}_above",
            opening_start,
            opening_end,
            top_bottom,
            top_height,
        )
        cursor = max(cursor, opening_end)

    add_span(
        f"{wall.id}_full_{len(pieces):02d}",
        cursor,
        length,
        wall.bottom_elevation_ft,
        wall.height_ft,
    )
    return pieces


def _opening_piece(wall: WallSegment, opening: Opening) -> ModelPiece:
    start = _point_along(wall, opening.offset_from_wall_start_ft)
    end = _point_along(wall, opening.offset_from_wall_start_ft + opening.width_ft)
    visual_kind = "window" if opening.kind == "window" else "door"
    mesh = _color(
        _oriented_box(
            start,
            end,
            max(0.08, wall.thickness_ft * 0.32),
            wall.bottom_elevation_ft + opening.sill_height_ft,
            opening.height_ft,
        ),
        visual_kind,
    )
    return ModelPiece(name=opening.id, kind=visual_kind, mesh=mesh)


def _gable_mesh(
    x_min: float,
    y_min: float,
    x_max: float,
    y_max: float,
    ridge_axis: str,
    eave_height: float,
    slope: float,
) -> trimesh.Trimesh:
    if ridge_axis == "x":
        mid = (y_min + y_max) / 2
        rise = (y_max - y_min) / 2 * slope / 12
        ridge_z = eave_height + rise
        vertices = np.array(
            [
                [x_min, y_min, eave_height],
                [x_max, y_min, eave_height],
                [x_min, mid, ridge_z],
                [x_max, mid, ridge_z],
                [x_min, y_max, eave_height],
                [x_max, y_max, eave_height],
            ],
            dtype=float,
        )
    else:
        mid = (x_min + x_max) / 2
        rise = (x_max - x_min) / 2 * slope / 12
        ridge_z = eave_height + rise
        vertices = np.array(
            [
                [x_min, y_min, eave_height],
                [x_min, y_max, eave_height],
                [mid, y_min, ridge_z],
                [mid, y_max, ridge_z],
                [x_max, y_min, eave_height],
                [x_max, y_max, eave_height],
            ],
            dtype=float,
        )
    faces = np.array(
        [
            [0, 1, 5], [0, 5, 4],
            [0, 2, 3], [0, 3, 1],
            [2, 4, 5], [2, 5, 3],
            [0, 4, 2], [1, 3, 5],
        ],
        dtype=int,
    )
    return trimesh.Trimesh(vertices=vertices, faces=faces, process=True)


def build_model(spec: BuildingSpec) -> list[ModelPiece]:
    pieces: list[ModelPiece] = []
    slab = trimesh.creation.box(
        extents=(spec.overall_width_ft, spec.overall_depth_ft, spec.slab_thickness_ft)
    )
    slab.apply_translation(
        (
            spec.overall_width_ft / 2,
            spec.overall_depth_ft / 2,
            spec.floor_elevation_ft - spec.slab_thickness_ft / 2,
        )
    )
    pieces.append(ModelPiece("floor_slab", "slab", _color(slab, "slab")))

    openings_by_wall: dict[str, list[Opening]] = {}
    for opening in spec.openings:
        openings_by_wall.setdefault(opening.wall_id, []).append(opening)

    wall_map = {wall.id: wall for wall in spec.walls}
    for wall in spec.walls:
        pieces.extend(_wall_pieces(wall, openings_by_wall.get(wall.id, [])))
    for opening in spec.openings:
        pieces.append(_opening_piece(wall_map[opening.wall_id], opening))

    for column in spec.columns:
        mesh = trimesh.creation.box(
            extents=(column.width_ft, column.depth_ft, column.height_ft)
        )
        mesh.apply_translation(
            (
                column.center.x_ft,
                column.center.y_ft,
                column.bottom_elevation_ft + column.height_ft / 2,
            )
        )
        pieces.append(ModelPiece(column.id, "column", _color(mesh, "column")))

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
        pieces.append(ModelPiece(roof.id, "roof", _color(mesh, "roof")))
    return pieces


def export_glb(pieces: list[ModelPiece], destination: Path) -> Path:
    scene = trimesh.Scene()
    for piece in pieces:
        scene.add_geometry(piece.mesh, node_name=piece.name, geom_name=piece.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(scene.export(file_type="glb"))
    return destination


def normalization_transform(pieces: list[ModelPiece]) -> tuple[np.ndarray, dict]:
    """Map CAD axes (X right, Y rear, Z up) to glTF axes (X right, Y up, Z front)."""
    vertices = np.vstack([piece.mesh.vertices for piece in pieces])
    source_min = vertices.min(axis=0)
    source_max = vertices.max(axis=0)
    center_x = (source_min[0] + source_max[0]) / 2
    center_y = (source_min[1] + source_max[1]) / 2

    # x' = x - center_x; y' = z - min_z; z' = -(y - center_y)
    transform = np.array(
        [
            [1.0, 0.0, 0.0, -center_x],
            [0.0, 0.0, 1.0, -source_min[2]],
            [0.0, -1.0, 0.0, center_y],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=float,
    )
    transformed = trimesh.transform_points(vertices, transform)
    normalized_min = transformed.min(axis=0)
    normalized_max = transformed.max(axis=0)
    metadata = {
        "source_coordinate_system": {
            "right_axis": "+X",
            "rear_axis": "+Y",
            "up_axis": "+Z",
        },
        "normalized_coordinate_system": {
            "right_axis": "+X",
            "up_axis": "+Y",
            "front_axis": "+Z",
        },
        "axis_mapping": {"X_normalized": "+X_source", "Y_normalized": "+Z_source", "Z_normalized": "-Y_source"},
        "source_bounds_ft": [source_min.tolist(), source_max.tolist()],
        "normalized_bounds_ft": [normalized_min.tolist(), normalized_max.tolist()],
        "transform_row_major": transform.tolist(),
        "ground_plane": "Y=0 at the lowest source geometry point",
        "front_view": "Camera on +Z looking toward -Z",
    }
    return transform, metadata


def normalize_pieces(pieces: list[ModelPiece]) -> tuple[list[ModelPiece], dict]:
    transform, metadata = normalization_transform(pieces)
    normalized: list[ModelPiece] = []
    for piece in pieces:
        mesh = piece.mesh.copy()
        mesh.apply_transform(transform)
        normalized.append(ModelPiece(name=piece.name, kind=piece.kind, mesh=mesh))
    return normalized, metadata


def export_glb_normalized(pieces: list[ModelPiece], destination: Path) -> tuple[Path, dict]:
    normalized, metadata = normalize_pieces(pieces)
    scene = trimesh.Scene()
    for piece in normalized:
        scene.add_geometry(piece.mesh, node_name=piece.name, geom_name=piece.name)

    bounds = scene.bounds
    extents = bounds[1] - bounds[0]
    target_y = (bounds[0, 1] + bounds[1, 1]) / 2
    fov = np.array([50.0, 40.0])
    distance = max(
        extents[0] / (2 * math.tan(math.radians(fov[0] / 2))),
        extents[1] / (2 * math.tan(math.radians(fov[1] / 2))),
    ) * 1.2 + extents[2] / 2
    camera = Camera(name="Front_View", resolution=(1600, 1000), fov=fov)
    scene.camera = camera
    camera_transform = np.eye(4)
    camera_transform[:3, 3] = (0.0, target_y, distance)
    scene.graph[camera.name] = camera_transform
    scene.metadata.update(
        {
            "orientation": "Y-up; front faces +Z; camera looks from +Z toward -Z",
            "units": "feet",
            "default_view": "Front_View",
        }
    )
    metadata["embedded_camera"] = {
        "name": camera.name,
        "position_ft": camera_transform[:3, 3].tolist(),
        "target_ft": [0.0, target_y, 0.0],
        "field_of_view_degrees": fov.tolist(),
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(scene.export(file_type="glb"))
    return destination, metadata
