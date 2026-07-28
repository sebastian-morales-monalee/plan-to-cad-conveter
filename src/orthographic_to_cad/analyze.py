from __future__ import annotations

import base64
import json
import mimetypes
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI

from .schema import BuildingSpec


SYSTEM_PROMPT = """You are an architectural drawing analyst supporting an auditable orthographic-to-3D reconstruction pipeline. Read dimensions from coordinated floor plans, roof plans, exterior elevations, building sections, and schedules. Resolve geometry across views. Never silently invent a measurement: record uncertain interpretations in assumptions or conflicts and lower confidence. Return only the requested structured building specification."""


USER_PROMPT = """Analyze ONLY the four selected sheets in this PDF: A1.11 Floor and Roof Plans, A2.01 Exterior Elevations, A3.01 Building and Wall Sections, and A6.0 Finish/Door/Window Schedules. They describe one one-story house named '2 Bedroom / 2 Bath Wide Slab'. Ignore title blocks, watermarks, notes unrelated to geometry, furniture, cabinetry, plumbing fixtures, structural fasteners, and the alternate front facade; use the primary front elevation.

Build a consistent geometric specification in decimal feet.

Coordinate convention:
- Origin (0, 0) is the outside face of the front-left main exterior wall as seen on the floor plan.
- +x runs left-to-right across the floor plan/front elevation.
- +y runs from the front facade toward the rear facade.
- z=0 is top of finished floor.
- Wall start/end coordinates are centerlines, but overall_width_ft and overall_depth_ft are outside-face dimensions.
- Opening offset is measured along the wall from the wall's start point.

Known anchors visible on A1.11/A3.01 that must be checked against the drawings rather than blindly copied:
- Main floor outside dimensions are approximately 38 ft 4 in by 28 ft 6 in.
- Gross floor area is labeled 1,100 SF.
- Bearing height is labeled approximately 9 ft 1 1/8 in.
- The main roof slope is labeled 6:12.

Requirements:
1. Represent the four main exterior walls and every architecturally visible interior partition needed to reproduce the room, closet, bath, utility, and circulation boundaries. Do not replace a clear partition network with a smaller conceptual approximation. Exclude furniture, cabinetry and fixture outlines.
2. Include all exterior doors and windows that can be coordinated between plan, elevations, and A6.0. Include major interior doors only when their wall and offset are clear.
3. Door/window sizes must use A6.0 schedules where tags resolve clearly. A door has sill_height_ft=0.
4. Model porch posts as columns.
5. Represent the roof as rectangular gable/shed volumes. For the main house, the ridge axis should agree with A1.11. Add the centered front cross-gable/porch roof only if its rectangle and slope are supportable. Roof rectangle bounds describe the outer roof edges including overhangs.
6. Include a closed polygon for every named room or functional space whose enclosing walls are visible. Use the reconstructed wall faces/centerlines consistently and record uncertainty rather than silently omitting a clearly labeled room.
7. Every wall, opening, column, and roof must contain concise evidence identifying the sheet and view.
8. IDs must be unique and stable snake_case strings.
9. Ensure opening offsets fit within their referenced wall lengths and roof bounds have max greater than min.
10. Put any drawing inconsistency or unresolved dimension in conflicts. Put deliberate modeling simplifications in assumptions.
"""


def _file_data_url(path: Path) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"data:{mime_type};base64,{encoded}"


def _source_content(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".pdf":
        return {
            "type": "input_file",
            "filename": path.name,
            "file_data": _file_data_url(path),
            "detail": "high",
        }
    return {"type": "input_image", "image_url": _file_data_url(path), "detail": "high"}


def analyze_input(
    input_path: Path,
    output_dir: Path,
    env_path: Path,
    model: str,
    reasoning_effort: str,
    input_profile: dict[str, Any] | None = None,
) -> tuple[BuildingSpec, dict[str, Any]]:
    load_dotenv(env_path, override=False)
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError(f"OPENAI_API_KEY is not defined in {env_path}")

    client = OpenAI()
    response = client.responses.parse(
        model=model,
        reasoning={"effort": reasoning_effort},
        store=False,
        input=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    _source_content(input_path),
                    {
                        "type": "input_text",
                        "text": USER_PROMPT
                        + (
                            "\n\nAutomated input diagnosis (routing evidence, not a substitute for checking the drawing):\n"
                            + json.dumps(input_profile, indent=2)
                            if input_profile
                            else ""
                        ),
                    },
                ],
            },
        ],
        text_format=BuildingSpec,
    )

    spec = response.output_parsed
    if spec is None:
        raise RuntimeError(f"The model did not return a parsed BuildingSpec. Output: {response.output_text}")

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "building_spec.json").write_text(
        spec.model_dump_json(indent=2), encoding="utf-8"
    )
    usage = response.usage.model_dump() if response.usage else {}
    metadata = {
        "response_id": response.id,
        "model": response.model,
        "requested_model": model,
        "reasoning_effort": reasoning_effort,
        "usage": usage,
    }
    (output_dir / "api_run_metadata.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    return spec, metadata


def analyze_pdf(
    pdf_path: Path,
    output_dir: Path,
    env_path: Path,
    model: str,
    reasoning_effort: str,
) -> tuple[BuildingSpec, dict[str, Any]]:
    """Backward-compatible wrapper for callers created before input routing."""
    return analyze_input(pdf_path, output_dir, env_path, model, reasoning_effort)
