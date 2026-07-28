from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Point2D(StrictModel):
    x_ft: float
    y_ft: float


class Evidence(StrictModel):
    sheet: str
    view: str
    observation: str


class WallSegment(StrictModel):
    id: str
    label: str
    kind: Literal["exterior", "interior", "porch"]
    start: Point2D
    end: Point2D
    thickness_ft: float = Field(gt=0)
    bottom_elevation_ft: float
    height_ft: float = Field(gt=0)
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence]


class Opening(StrictModel):
    id: str
    label: str
    kind: Literal["door", "window", "open_passage"]
    wall_id: str
    offset_from_wall_start_ft: float = Field(ge=0)
    width_ft: float = Field(gt=0)
    height_ft: float = Field(gt=0)
    sill_height_ft: float = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence]


class Column(StrictModel):
    id: str
    label: str
    center: Point2D
    width_ft: float = Field(gt=0)
    depth_ft: float = Field(gt=0)
    bottom_elevation_ft: float
    height_ft: float = Field(gt=0)
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence]


class RoofVolume(StrictModel):
    id: str
    label: str
    kind: Literal["main_gable", "cross_gable", "shed", "hip"]
    x_min_ft: float
    y_min_ft: float
    x_max_ft: float
    y_max_ft: float
    ridge_axis: Literal["x", "y"]
    eave_height_ft: float = Field(gt=0)
    slope_rise_per_12: float = Field(gt=0)
    overhang_ft: float = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence]


class Room(StrictModel):
    id: str
    name: str
    polygon: list[Point2D]
    confidence: float = Field(ge=0, le=1)


class BuildingSpec(StrictModel):
    schema_version: Literal["1.0"]
    project_name: str
    units: Literal["feet"]
    coordinate_reference: str
    source_sheets: list[str]
    gross_area_sqft: float = Field(gt=0)
    overall_width_ft: float = Field(gt=0)
    overall_depth_ft: float = Field(gt=0)
    floor_elevation_ft: float
    slab_thickness_ft: float = Field(gt=0)
    exterior_wall_height_ft: float = Field(gt=0)
    walls: list[WallSegment]
    openings: list[Opening]
    columns: list[Column]
    roofs: list[RoofVolume]
    rooms: list[Room]
    assumptions: list[str]
    conflicts: list[str]
    notes: list[str]
