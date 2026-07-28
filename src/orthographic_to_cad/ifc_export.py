from __future__ import annotations

import math
import json
from pathlib import Path
from typing import Any

import ifcopenshell
import ifcopenshell.guid

from .model import ModelPiece, _gable_mesh
from .schema import BuildingSpec, Point2D, WallSegment
from .validate import wall_length


FEET_TO_METERS = 0.3048


def _m(value_ft: float) -> float:
    return float(value_ft * FEET_TO_METERS)


def _guid() -> str:
    return ifcopenshell.guid.new()


def _direction(ifc: ifcopenshell.file, ratios: tuple[float, ...]):
    return ifc.create_entity("IfcDirection", DirectionRatios=ratios)


def _point(ifc: ifcopenshell.file, coordinates: tuple[float, ...]):
    return ifc.create_entity("IfcCartesianPoint", Coordinates=coordinates)


def _axis3d(
    ifc: ifcopenshell.file,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ref_direction: tuple[float, float, float] = (1.0, 0.0, 0.0),
):
    return ifc.create_entity(
        "IfcAxis2Placement3D",
        Location=_point(ifc, location),
        Axis=_direction(ifc, (0.0, 0.0, 1.0)),
        RefDirection=_direction(ifc, ref_direction),
    )


def _local_placement(
    ifc: ifcopenshell.file,
    relative_to=None,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ref_direction: tuple[float, float, float] = (1.0, 0.0, 0.0),
):
    return ifc.create_entity(
        "IfcLocalPlacement",
        PlacementRelTo=relative_to,
        RelativePlacement=_axis3d(ifc, location, ref_direction),
    )


def _rectangle_solid(
    ifc: ifcopenshell.file,
    x_dimension: float,
    y_dimension: float,
    depth: float,
    z_offset: float = 0.0,
):
    profile_position = ifc.create_entity(
        "IfcAxis2Placement2D",
        Location=_point(ifc, (x_dimension / 2.0, 0.0)),
        RefDirection=_direction(ifc, (1.0, 0.0)),
    )
    profile = ifc.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        Position=profile_position,
        XDim=x_dimension,
        YDim=y_dimension,
    )
    return ifc.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=profile,
        Position=_axis3d(ifc, (0.0, 0.0, z_offset)),
        ExtrudedDirection=_direction(ifc, (0.0, 0.0, 1.0)),
        Depth=depth,
    )


def _polygon_solid(ifc: ifcopenshell.file, polygon: list[Point2D], depth: float):
    points = [_point(ifc, (_m(point.x_ft), _m(point.y_ft))) for point in polygon]
    if polygon and (polygon[0].x_ft != polygon[-1].x_ft or polygon[0].y_ft != polygon[-1].y_ft):
        points.append(_point(ifc, (_m(polygon[0].x_ft), _m(polygon[0].y_ft))))
    curve = ifc.create_entity("IfcPolyline", Points=points)
    profile = ifc.create_entity(
        "IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=curve
    )
    return ifc.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=profile,
        Position=_axis3d(ifc),
        ExtrudedDirection=_direction(ifc, (0.0, 0.0, 1.0)),
        Depth=depth,
    )


def _body_shape(ifc: ifcopenshell.file, context, solid, representation_type: str = "SweptSolid"):
    representation = ifc.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=context,
        RepresentationIdentifier="Body",
        RepresentationType=representation_type,
        Items=[solid],
    )
    return ifc.create_entity("IfcProductDefinitionShape", Representations=[representation])


def _axis_shape(ifc: ifcopenshell.file, context, length: float):
    polyline = ifc.create_entity(
        "IfcPolyline", Points=[_point(ifc, (0.0, 0.0)), _point(ifc, (length, 0.0))]
    )
    return ifc.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=context,
        RepresentationIdentifier="Axis",
        RepresentationType="Curve2D",
        Items=[polyline],
    )


def _wall_placement(ifc: ifcopenshell.file, wall: WallSegment, storey_placement):
    dx = wall.end.x_ft - wall.start.x_ft
    dy = wall.end.y_ft - wall.start.y_ft
    length = math.hypot(dx, dy)
    return _local_placement(
        ifc,
        storey_placement,
        (_m(wall.start.x_ft), _m(wall.start.y_ft), 0.0),
        (dx / length, dy / length, 0.0),
    )


def _nominal_value(ifc: ifcopenshell.file, value: Any):
    if isinstance(value, bool):
        return ifc.create_entity("IfcBoolean", value)
    if isinstance(value, int):
        return ifc.create_entity("IfcInteger", value)
    if isinstance(value, float):
        return ifc.create_entity("IfcReal", value)
    return ifc.create_entity("IfcLabel", str(value))


def _property_set(ifc: ifcopenshell.file, element, name: str, properties: dict[str, Any]):
    values = [
        ifc.create_entity(
            "IfcPropertySingleValue", Name=key, NominalValue=_nominal_value(ifc, value)
        )
        for key, value in properties.items()
    ]
    pset = ifc.create_entity("IfcPropertySet", GlobalId=_guid(), Name=name, HasProperties=values)
    ifc.create_entity(
        "IfcRelDefinesByProperties",
        GlobalId=_guid(),
        RelatedObjects=[element],
        RelatingPropertyDefinition=pset,
    )
    return pset


def _quantities(ifc: ifcopenshell.file, element, quantities: dict[str, tuple[str, float]]):
    quantity_entities = []
    constructors = {
        "length": ("IfcQuantityLength", "LengthValue"),
        "area": ("IfcQuantityArea", "AreaValue"),
        "volume": ("IfcQuantityVolume", "VolumeValue"),
        "count": ("IfcQuantityCount", "CountValue"),
    }
    for name, (kind, value) in quantities.items():
        entity_name, attribute = constructors[kind]
        quantity_entities.append(ifc.create_entity(entity_name, Name=name, **{attribute: value}))
    quantity_set = ifc.create_entity(
        "IfcElementQuantity", GlobalId=_guid(), Name="BaseQuantities", Quantities=quantity_entities
    )
    ifc.create_entity(
        "IfcRelDefinesByProperties",
        GlobalId=_guid(),
        RelatedObjects=[element],
        RelatingPropertyDefinition=quantity_set,
    )


def _assign_type(ifc: ifcopenshell.file, element, element_type):
    ifc.create_entity(
        "IfcRelDefinesByType",
        GlobalId=_guid(),
        RelatedObjects=[element],
        RelatingType=element_type,
    )


def _associate_material(ifc: ifcopenshell.file, objects: list, material):
    ifc.create_entity(
        "IfcRelAssociatesMaterial",
        GlobalId=_guid(),
        RelatedObjects=objects,
        RelatingMaterial=material,
    )


def _faceted_brep(ifc: ifcopenshell.file, mesh):
    vertices = [
        _point(ifc, tuple(float(coordinate * FEET_TO_METERS) for coordinate in vertex))
        for vertex in mesh.vertices
    ]
    faces = []
    for face in mesh.faces:
        loop = ifc.create_entity("IfcPolyLoop", Polygon=[vertices[int(index)] for index in face])
        bound = ifc.create_entity("IfcFaceOuterBound", Bound=loop, Orientation=True)
        faces.append(ifc.create_entity("IfcFace", Bounds=[bound]))
    shell = ifc.create_entity("IfcClosedShell", CfsFaces=faces)
    return ifc.create_entity("IfcFacetedBrep", Outer=shell)


def _spatial_structure(ifc: ifcopenshell.file, project_name: str):
    origin = _point(ifc, (0.0, 0.0, 0.0))
    world = ifc.create_entity("IfcAxis2Placement3D", Location=origin)
    model_context = ifc.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Model",
        ContextType="Model",
        CoordinateSpaceDimension=3,
        Precision=1.0e-6,
        WorldCoordinateSystem=world,
    )
    body_context = ifc.create_entity(
        "IfcGeometricRepresentationSubContext",
        ContextIdentifier="Body",
        ContextType="Model",
        ParentContext=model_context,
        TargetView="MODEL_VIEW",
    )
    axis_context = ifc.create_entity(
        "IfcGeometricRepresentationSubContext",
        ContextIdentifier="Axis",
        ContextType="Model",
        ParentContext=model_context,
        TargetView="GRAPH_VIEW",
    )
    units = ifc.create_entity(
        "IfcUnitAssignment",
        Units=[
            ifc.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE"),
            ifc.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE"),
            ifc.create_entity("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE"),
        ],
    )
    project = ifc.create_entity(
        "IfcProject",
        GlobalId=_guid(),
        Name=project_name,
        RepresentationContexts=[model_context],
        UnitsInContext=units,
    )
    site = ifc.create_entity(
        "IfcSite", GlobalId=_guid(), Name="Sample site", ObjectPlacement=_local_placement(ifc)
    )
    building = ifc.create_entity(
        "IfcBuilding",
        GlobalId=_guid(),
        Name=project_name,
        ObjectPlacement=_local_placement(ifc, site.ObjectPlacement),
    )
    storey = ifc.create_entity(
        "IfcBuildingStorey",
        GlobalId=_guid(),
        Name="First Floor",
        ObjectPlacement=_local_placement(ifc, building.ObjectPlacement),
        Elevation=0.0,
    )
    for parent, children in ((project, [site]), (site, [building]), (building, [storey])):
        ifc.create_entity(
            "IfcRelAggregates", GlobalId=_guid(), RelatingObject=parent, RelatedObjects=children
        )
    return body_context, axis_context, storey


def export_ifc(spec: BuildingSpec, destination: Path) -> Path:
    """Export an authoring-friendly IFC4 model from logical construction elements."""
    ifc = ifcopenshell.file(schema="IFC4")
    body_context, axis_context, storey = _spatial_structure(ifc, spec.project_name)

    wall_types = {
        "exterior": ifc.create_entity(
            "IfcWallType", GlobalId=_guid(), Name="Exterior Wall", PredefinedType="STANDARD"
        ),
        "interior": ifc.create_entity(
            "IfcWallType", GlobalId=_guid(), Name="Interior Partition", PredefinedType="PARTITIONING"
        ),
        "porch": ifc.create_entity(
            "IfcWallType", GlobalId=_guid(), Name="Porch Wall", PredefinedType="STANDARD"
        ),
    }
    wall_materials = {
        kind: ifc.create_entity("IfcMaterial", Name=name)
        for kind, name in {
            "exterior": "Generic exterior wood stud assembly",
            "interior": "Generic interior wood stud partition",
            "porch": "Generic porch assembly",
        }.items()
    }
    for kind in wall_types:
        _associate_material(ifc, [wall_types[kind]], wall_materials[kind])

    door_type = ifc.create_entity(
        "IfcDoorType",
        GlobalId=_guid(),
        Name="Generic Door",
        PredefinedType="DOOR",
        OperationType="NOTDEFINED",
        ParameterTakesPrecedence=False,
    )
    window_type = ifc.create_entity(
        "IfcWindowType",
        GlobalId=_guid(),
        Name="Generic Window",
        PredefinedType="WINDOW",
        PartitioningType="NOTDEFINED",
        ParameterTakesPrecedence=False,
    )
    _associate_material(ifc, [door_type], ifc.create_entity("IfcMaterial", Name="Generic door assembly"))
    _associate_material(ifc, [window_type], ifc.create_entity("IfcMaterial", Name="Generic glazed window assembly"))

    contained_elements = []
    wall_entities = {}
    slab_solid = _rectangle_solid(
        ifc,
        _m(spec.overall_width_ft),
        _m(spec.overall_depth_ft),
        _m(spec.slab_thickness_ft),
        -_m(spec.slab_thickness_ft),
    )
    slab = ifc.create_entity(
        "IfcSlab",
        GlobalId=_guid(),
        Name="floor_slab",
        ObjectPlacement=_local_placement(
            ifc,
            storey.ObjectPlacement,
            (0.0, _m(spec.overall_depth_ft) / 2.0, _m(spec.floor_elevation_ft)),
        ),
        Representation=_body_shape(ifc, body_context, slab_solid),
        PredefinedType="FLOOR",
    )
    contained_elements.append(slab)
    _property_set(ifc, slab, "Pset_OrthographicReconstruction", {"Source": "BuildingSpec", "Status": "Estimated from drawings"})
    _quantities(
        ifc,
        slab,
        {
            "GrossArea": ("area", _m(spec.overall_width_ft) * _m(spec.overall_depth_ft)),
            "GrossVolume": ("volume", _m(spec.overall_width_ft) * _m(spec.overall_depth_ft) * _m(spec.slab_thickness_ft)),
        },
    )

    for wall in spec.walls:
        length = _m(wall_length(wall))
        solid = _rectangle_solid(
            ifc, length, _m(wall.thickness_ft), _m(wall.height_ft), _m(wall.bottom_elevation_ft)
        )
        axis = _axis_shape(ifc, axis_context, length)
        body = _body_shape(ifc, body_context, solid).Representations[0]
        shape = ifc.create_entity("IfcProductDefinitionShape", Representations=[axis, body])
        entity = ifc.create_entity(
            "IfcWallStandardCase",
            GlobalId=_guid(),
            Name=wall.id,
            Description=wall.label,
            ObjectPlacement=_wall_placement(ifc, wall, storey.ObjectPlacement),
            Representation=shape,
            PredefinedType="STANDARD" if wall.kind != "interior" else "PARTITIONING",
        )
        wall_entities[wall.id] = entity
        contained_elements.append(entity)
        _assign_type(ifc, entity, wall_types[wall.kind])
        _property_set(
            ifc,
            entity,
            "Pset_OrthographicReconstruction",
            {
                "SourceWallId": wall.id,
                "WallKind": wall.kind,
                "Confidence": wall.confidence,
                "SourceEvidence": "; ".join(e.observation for e in wall.evidence),
            },
        )
        _quantities(
            ifc,
            entity,
            {
                "Length": ("length", length),
                "Height": ("length", _m(wall.height_ft)),
                "Width": ("length", _m(wall.thickness_ft)),
                "GrossSideArea": ("area", length * _m(wall.height_ft)),
                "GrossVolume": ("volume", length * _m(wall.height_ft) * _m(wall.thickness_ft)),
            },
        )

    wall_map = {wall.id: wall for wall in spec.walls}
    for opening in spec.openings:
        wall = wall_map[opening.wall_id]
        wall_entity = wall_entities[opening.wall_id]
        placement = _local_placement(
            ifc,
            wall_entity.ObjectPlacement,
            (
                _m(opening.offset_from_wall_start_ft),
                0.0,
                _m(wall.bottom_elevation_ft + opening.sill_height_ft),
            ),
        )
        opening_solid = _rectangle_solid(
            ifc,
            _m(opening.width_ft),
            _m(wall.thickness_ft) + 0.02,
            _m(opening.height_ft),
        )
        opening_entity = ifc.create_entity(
            "IfcOpeningElement",
            GlobalId=_guid(),
            Name=f"opening_{opening.id}",
            ObjectPlacement=placement,
            Representation=_body_shape(ifc, body_context, opening_solid),
            PredefinedType="OPENING",
        )
        ifc.create_entity(
            "IfcRelVoidsElement",
            GlobalId=_guid(),
            RelatingBuildingElement=wall_entity,
            RelatedOpeningElement=opening_entity,
        )
        _property_set(
            ifc,
            opening_entity,
            "Pset_OrthographicReconstruction",
            {"SourceOpeningId": opening.id, "Confidence": opening.confidence},
        )
        if opening.kind == "open_passage":
            continue
        fill_solid = _rectangle_solid(
            ifc,
            _m(opening.width_ft),
            max(0.03, _m(wall.thickness_ft) * 0.32),
            _m(opening.height_ft),
        )
        if opening.kind == "door":
            fill = ifc.create_entity(
                "IfcDoor",
                GlobalId=_guid(),
                Name=opening.id,
                ObjectPlacement=_local_placement(ifc, placement),
                Representation=_body_shape(ifc, body_context, fill_solid),
                OverallHeight=_m(opening.height_ft),
                OverallWidth=_m(opening.width_ft),
                PredefinedType="DOOR",
            )
            _assign_type(ifc, fill, door_type)
        else:
            fill = ifc.create_entity(
                "IfcWindow",
                GlobalId=_guid(),
                Name=opening.id,
                ObjectPlacement=_local_placement(ifc, placement),
                Representation=_body_shape(ifc, body_context, fill_solid),
                OverallHeight=_m(opening.height_ft),
                OverallWidth=_m(opening.width_ft),
                PredefinedType="WINDOW",
            )
            _assign_type(ifc, fill, window_type)
        contained_elements.append(fill)
        ifc.create_entity(
            "IfcRelFillsElement",
            GlobalId=_guid(),
            RelatingOpeningElement=opening_entity,
            RelatedBuildingElement=fill,
        )
        _property_set(
            ifc,
            fill,
            "Pset_OrthographicReconstruction",
            {
                "SourceOpeningId": opening.id,
                "Confidence": opening.confidence,
                "SillHeight": _m(opening.sill_height_ft),
            },
        )
        _quantities(
            ifc,
            fill,
            {
                "Width": ("length", _m(opening.width_ft)),
                "Height": ("length", _m(opening.height_ft)),
                "Area": ("area", _m(opening.width_ft) * _m(opening.height_ft)),
            },
        )

    column_material = ifc.create_entity("IfcMaterial", Name="Treated wood")
    columns = []
    for column in spec.columns:
        solid = _rectangle_solid(
            ifc,
            _m(column.width_ft),
            _m(column.depth_ft),
            _m(column.height_ft),
            _m(column.bottom_elevation_ft),
        )
        entity = ifc.create_entity(
            "IfcColumn",
            GlobalId=_guid(),
            Name=column.id,
            ObjectPlacement=_local_placement(
                ifc,
                storey.ObjectPlacement,
                (_m(column.center.x_ft - column.width_ft / 2), _m(column.center.y_ft), 0.0),
            ),
            Representation=_body_shape(ifc, body_context, solid),
            PredefinedType="COLUMN",
        )
        columns.append(entity)
        contained_elements.append(entity)
        _property_set(ifc, entity, "Pset_OrthographicReconstruction", {"Confidence": column.confidence})
    if columns:
        _associate_material(ifc, columns, column_material)

    roofs = []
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
        brep = _faceted_brep(ifc, mesh)
        entity = ifc.create_entity(
            "IfcRoof",
            GlobalId=_guid(),
            Name=roof.id,
            ObjectPlacement=_local_placement(ifc, storey.ObjectPlacement),
            Representation=_body_shape(ifc, body_context, brep, "Brep"),
            PredefinedType="GABLE_ROOF" if roof.kind in {"main_gable", "cross_gable"} else "NOTDEFINED",
        )
        roofs.append(entity)
        contained_elements.append(entity)
        _property_set(
            ifc,
            entity,
            "Pset_OrthographicReconstruction",
            {"RoofKind": roof.kind, "SlopeRisePer12": roof.slope_rise_per_12, "Confidence": roof.confidence},
        )
    if roofs:
        _associate_material(ifc, roofs, ifc.create_entity("IfcMaterial", Name="Generic roof assembly"))

    spaces = []
    for room in spec.rooms:
        if len(room.polygon) < 3:
            continue
        solid = _polygon_solid(ifc, room.polygon, _m(spec.exterior_wall_height_ft))
        space = ifc.create_entity(
            "IfcSpace",
            GlobalId=_guid(),
            Name=room.name,
            LongName=room.id,
            ObjectPlacement=_local_placement(ifc, storey.ObjectPlacement),
            Representation=_body_shape(ifc, body_context, solid),
            CompositionType="ELEMENT",
            PredefinedType="INTERNAL",
        )
        spaces.append(space)
        _property_set(ifc, space, "Pset_OrthographicReconstruction", {"Confidence": room.confidence})
    if spaces:
        ifc.create_entity(
            "IfcRelAggregates", GlobalId=_guid(), RelatingObject=storey, RelatedObjects=spaces
        )

    ifc.create_entity(
        "IfcRelContainedInSpatialStructure",
        GlobalId=_guid(),
        RelatingStructure=storey,
        RelatedElements=contained_elements,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    ifc.write(str(destination))
    return destination


def export_ifc_tessellated(
    pieces: list[ModelPiece], destination: Path, project_name: str
) -> Path:
    """Preserve the original tessellated exporter for comparison and traceability."""
    ifc = ifcopenshell.file(schema="IFC4")
    body_context, _, storey = _spatial_structure(ifc, project_name)
    class_map = {
        "slab": "IfcSlab",
        "wall": "IfcWall",
        "column": "IfcColumn",
        "roof": "IfcRoof",
        "door": "IfcDoor",
        "window": "IfcWindow",
    }
    elements = []
    for piece in pieces:
        coordinates = [tuple(float(value * FEET_TO_METERS) for value in vertex) for vertex in piece.mesh.vertices]
        coordinate_list = ifc.create_entity("IfcCartesianPointList3D", CoordList=coordinates)
        faces = [tuple(int(index) + 1 for index in face) for face in piece.mesh.faces]
        face_set = ifc.create_entity(
            "IfcTriangulatedFaceSet", Coordinates=coordinate_list, Closed=True, CoordIndex=faces
        )
        element = ifc.create_entity(
            class_map.get(piece.kind, "IfcBuildingElementProxy"),
            GlobalId=_guid(),
            Name=piece.name,
            ObjectPlacement=_local_placement(ifc, storey.ObjectPlacement),
            Representation=_body_shape(ifc, body_context, face_set, "Tessellation"),
        )
        elements.append(element)
    ifc.create_entity(
        "IfcRelContainedInSpatialStructure",
        GlobalId=_guid(),
        RelatingStructure=storey,
        RelatedElements=elements,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    ifc.write(str(destination))
    return destination


def validate_authoring_ifc(
    source: Path, spec: BuildingSpec, destination: Path | None = None
) -> dict[str, Any]:
    model = ifcopenshell.open(source)
    counts = {
        name: len(model.by_type(name))
        for name in (
            "IfcWallStandardCase",
            "IfcDoor",
            "IfcWindow",
            "IfcOpeningElement",
            "IfcRelVoidsElement",
            "IfcRelFillsElement",
            "IfcSpace",
            "IfcExtrudedAreaSolid",
            "IfcFacetedBrep",
            "IfcTriangulatedFaceSet",
            "IfcPropertySet",
            "IfcElementQuantity",
            "IfcRelDefinesByType",
            "IfcRelAssociatesMaterial",
        )
    }
    expected_fills = sum(opening.kind != "open_passage" for opening in spec.openings)
    expected_spaces = sum(len(room.polygon) >= 3 for room in spec.rooms)
    checks = {
        "one_ifc_wall_per_logical_wall": counts["IfcWallStandardCase"] == len(spec.walls),
        "one_void_per_opening": counts["IfcRelVoidsElement"] == len(spec.openings),
        "one_fill_relation_per_door_or_window": counts["IfcRelFillsElement"] == expected_fills,
        "space_count_matches_closed_room_polygons": counts["IfcSpace"] == expected_spaces,
        "uses_swept_solids": counts["IfcExtrudedAreaSolid"] > 0,
        "authoring_ifc_has_no_triangulated_face_sets": counts["IfcTriangulatedFaceSet"] == 0,
        "has_properties": counts["IfcPropertySet"] > 0,
        "has_quantities": counts["IfcElementQuantity"] > 0,
        "has_type_relations": counts["IfcRelDefinesByType"] > 0,
        "has_material_relations": counts["IfcRelAssociatesMaterial"] > 0,
    }
    report = {
        "valid": all(checks.values()),
        "schema": model.schema,
        "checks": checks,
        "counts": counts,
        "expected": {
            "logical_walls": len(spec.walls),
            "openings": len(spec.openings),
            "filled_openings": expected_fills,
            "spaces": expected_spaces,
        },
    }
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not report["valid"]:
        failed = ", ".join(name for name, passed in checks.items() if not passed)
        raise ValueError(f"Authoring IFC validation failed: {failed}")
    return report
