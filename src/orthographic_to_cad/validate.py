from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .schema import BuildingSpec


def wall_length(wall: Any) -> float:
    return math.hypot(wall.end.x_ft - wall.start.x_ft, wall.end.y_ft - wall.start.y_ft)


def _polygon_area(points: list[Any]) -> float:
    if len(points) < 3:
        return 0.0
    return abs(
        sum(
            point.x_ft * points[(index + 1) % len(points)].y_ft
            - points[(index + 1) % len(points)].x_ft * point.y_ft
            for index, point in enumerate(points)
        )
    ) / 2.0


def _points_near(first: Any, second: Any, tolerance: float = 0.15) -> bool:
    return math.hypot(first.x_ft - second.x_ft, first.y_ft - second.y_ft) <= tolerance


def validate_spec(spec: BuildingSpec) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    metrics: dict[str, Any] = {}

    wall_ids = [wall.id for wall in spec.walls]
    opening_ids = [opening.id for opening in spec.openings]
    if len(wall_ids) != len(set(wall_ids)):
        errors.append("Wall IDs are not unique.")
    if len(opening_ids) != len(set(opening_ids)):
        errors.append("Opening IDs are not unique.")

    wall_map = {wall.id: wall for wall in spec.walls}
    exterior_walls = [wall for wall in spec.walls if wall.kind == "exterior"]
    if len(exterior_walls) < 4:
        errors.append("At least four exterior wall segments are required.")
    if not spec.roofs:
        errors.append("At least one roof volume is required.")
    if len(spec.openings) < 5:
        warnings.append("Fewer than five openings were reconstructed; exterior coordination may be incomplete.")

    for wall in spec.walls:
        length = wall_length(wall)
        if length < 0.25:
            errors.append(f"Wall {wall.id} is shorter than 0.25 ft.")
        if wall.confidence < 0.55:
            warnings.append(f"Wall {wall.id} has low confidence ({wall.confidence:.2f}).")

    for opening in spec.openings:
        wall = wall_map.get(opening.wall_id)
        if wall is None:
            errors.append(f"Opening {opening.id} references missing wall {opening.wall_id}.")
            continue
        length = wall_length(wall)
        end_offset = opening.offset_from_wall_start_ft + opening.width_ft
        if end_offset > length + 0.05:
            errors.append(
                f"Opening {opening.id} ends at {end_offset:.2f} ft but wall {wall.id} is {length:.2f} ft long."
            )
        if opening.sill_height_ft + opening.height_ft > wall.height_ft + 0.1:
            errors.append(f"Opening {opening.id} exceeds the height of wall {wall.id}.")
        if opening.confidence < 0.55:
            warnings.append(f"Opening {opening.id} has low confidence ({opening.confidence:.2f}).")

    openings_by_wall: dict[str, list[Any]] = {}
    for opening in spec.openings:
        openings_by_wall.setdefault(opening.wall_id, []).append(opening)
    for wall_id, wall_openings in openings_by_wall.items():
        ordered = sorted(wall_openings, key=lambda item: item.offset_from_wall_start_ft)
        for previous, current in zip(ordered, ordered[1:]):
            previous_end = previous.offset_from_wall_start_ft + previous.width_ft
            if current.offset_from_wall_start_ft < previous_end - 0.02:
                errors.append(
                    f"Openings {previous.id} and {current.id} overlap on wall {wall_id}."
                )

    if exterior_walls:
        xs = [value for wall in exterior_walls for value in (wall.start.x_ft, wall.end.x_ft)]
        ys = [value for wall in exterior_walls for value in (wall.start.y_ft, wall.end.y_ft)]
        bbox_width = max(xs) - min(xs)
        bbox_depth = max(ys) - min(ys)
        metrics["exterior_centerline_bbox_width_ft"] = round(bbox_width, 4)
        metrics["exterior_centerline_bbox_depth_ft"] = round(bbox_depth, 4)
        if abs(bbox_width - spec.overall_width_ft) > 1.0:
            warnings.append(
                f"Exterior wall centerline width {bbox_width:.2f} ft differs from outside width {spec.overall_width_ft:.2f} ft by over 1 ft."
            )
        if abs(bbox_depth - spec.overall_depth_ft) > 1.0:
            warnings.append(
                f"Exterior wall centerline depth {bbox_depth:.2f} ft differs from outside depth {spec.overall_depth_ft:.2f} ft by over 1 ft."
            )
        unmatched_endpoints = 0
        for wall in exterior_walls:
            for endpoint in (wall.start, wall.end):
                matches = sum(
                    _points_near(endpoint, candidate_endpoint)
                    for candidate in exterior_walls
                    if candidate.id != wall.id
                    for candidate_endpoint in (candidate.start, candidate.end)
                )
                if matches == 0:
                    unmatched_endpoints += 1
        metrics["unmatched_exterior_wall_endpoints"] = unmatched_endpoints
        if unmatched_endpoints:
            warnings.append(
                f"Exterior wall network has {unmatched_endpoints} endpoint(s) without a connection within 0.15 ft."
            )

    for roof in spec.roofs:
        if roof.x_max_ft <= roof.x_min_ft or roof.y_max_ft <= roof.y_min_ft:
            errors.append(f"Roof {roof.id} has invalid rectangular bounds.")
        if roof.confidence < 0.55:
            warnings.append(f"Roof {roof.id} has low confidence ({roof.confidence:.2f}).")

    room_areas = {}
    for room in spec.rooms:
        area = _polygon_area(room.polygon)
        room_areas[room.id] = round(area, 3)
        if len(room.polygon) < 3 or area < 4.0:
            errors.append(f"Room {room.id} does not define a usable closed-area polygon.")
        if room.confidence < 0.55:
            warnings.append(f"Room {room.id} has low confidence ({room.confidence:.2f}).")

    confidence_values = [
        *(wall.confidence for wall in spec.walls),
        *(opening.confidence for opening in spec.openings),
        *(column.confidence for column in spec.columns),
        *(roof.confidence for roof in spec.roofs),
        *(room.confidence for room in spec.rooms),
    ]
    mean_confidence = sum(confidence_values) / len(confidence_values) if confidence_values else 0.0
    topology_penalty = min(0.25, 0.03 * metrics.get("unmatched_exterior_wall_endpoints", 0))
    geometry_quality_score = max(0.0, mean_confidence - topology_penalty - min(0.25, 0.05 * len(errors)))
    metrics["room_polygon_areas_sqft"] = room_areas
    metrics["mean_source_confidence"] = round(mean_confidence, 4)
    metrics["geometry_quality_score"] = round(geometry_quality_score, 4)

    metrics.update(
        {
            "walls": len(spec.walls),
            "exterior_walls": len(exterior_walls),
            "openings": len(spec.openings),
            "columns": len(spec.columns),
            "roofs": len(spec.roofs),
            "rooms": len(spec.rooms),
            "gross_area_sqft": spec.gross_area_sqft,
            "overall_width_ft": spec.overall_width_ft,
            "overall_depth_ft": spec.overall_depth_ft,
        }
    )
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "metrics": metrics,
        "quality_gate": {
            "topology_valid": not errors,
            "review_recommended": bool(warnings) or geometry_quality_score < 0.8,
            "geometry_quality_score": round(geometry_quality_score, 4),
        },
    }


def write_validation_report(spec: BuildingSpec, destination: Path) -> dict[str, Any]:
    report = validate_spec(spec)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if report["errors"]:
        joined = "\n- ".join(report["errors"])
        raise ValueError(f"Building specification failed validation:\n- {joined}")
    return report
