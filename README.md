# Plan-to-CAD Converter

This project reconstructs the first `2 Bedroom / 2 Bath Wide Slab` house in `Exhibit-F-Sample-Floor-Plans.pdf` from coordinated orthographic drawings.

The pipeline first profiles the input as vector PDF, hybrid/raster PDF, or raster image. It records reusable geometry, text quality, OCR requirements, and a reconstruction quality gate before asking a vision-capable OpenAI model for a strict and auditable specification. It then validates topology and deterministically exports GLB plus an authoring-oriented IFC4 model.

Every execution creates an isolated timestamped directory under `outputs/` using the `America/Bogota` timezone, for example `outputs/2026-07-27_14-35-42/`. Existing runs are never overwritten.

## Requirements

- Python 3.11 or newer.
- An OpenAI API key for new drawing analysis.
- Optional FreeCAD/`freecadcmd` for validated `.FCStd` generation.
- Optional Blender with Bonsai for Native OpenBIM IFC authoring.

## Installation

```bash
git clone git@github.com:sebastian-morales-monalee/plan-to-cad-conveter.git
cd plan-to-cad-conveter
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env
```

Replace the placeholder in `.env` with the actual API key. Never commit `.env`; it is ignored by Git.

## Inputs

- `Exhibit-F-Sample-Floor-Plans.pdf`
- Alternatively, a `.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`, or `.webp` drawing supplied with `--input`
- `OPENAI_API_KEY` in `.env`
- Optional `OPENAI_MODEL`; the default is `gpt-5.6-sol`

The API key is never written into output artifacts and `.env` is excluded by `.gitignore`.

## Run

```bash
.venv/bin/ortho2cad
```

For another supported source:

```bash
.venv/bin/ortho2cad --input path/to/drawing.png
```

Low-signal inputs stop at the quality gate by default. `--allow-provisional` explicitly permits a provisional reconstruction.

To regenerate models without another API call:

```bash
.venv/bin/ortho2cad --reuse-spec outputs/<timestamp>/spec/building_spec.json
```

Run the automated checks with:

```bash
.venv/bin/pytest -q
```

## Outputs

Each `outputs/<timestamp>/` directory contains:

- `spec/building_spec.json`: structured interpretation with evidence and confidence.
- `reports/input_profile.json`: source fingerprint, vector/text/raster diagnosis, selected routing strategy, and pre-reconstruction quality gate.
- `models/house_2br_2ba.glb`: original CAD-axis GLB (`Z-up`), preserved.
- `models/house_2br_2ba_normalized.glb`: viewer-friendly GLB (`Y-up`, front toward `+Z`, grounded at `Y=0`).
- `models/house_2br_2ba.ifc`: authoring-oriented IFC4 (`Z-up`) with logical walls, swept solids, opening/void/fill relations, element types, materials, properties, quantities and spaces.
- `models/house_2br_2ba_tessellated.ifc`: the original mesh-style IFC retained only for comparison and traceability.
- `cad/floor_plan.dxf`: neutral editable floor plan in feet.
- `cad/exterior_elevations.dxf`: editable front, rear, left and right elevations.
- `cad/building_sections.dxf`: editable transverse and longitudinal sections.
- `cad/complete_architectural_set.dxf`: combined CAD model-space package.
- `cad/cad_layers.json` and `cad/cad_export_report.json`: layer policy, units, compatibility and DXF audit.
- `freecad/house_2br_2ba.FCStd`: native FreeCAD document built from parametric boxes and boolean opening cuts when a FreeCAD runtime is available.
- `freecad/generate_freecad_model.py`: portable FreeCAD generator retained with its input and mapping files.
- `bonsai/house_2br_2ba_bonsai.ifc`: standalone Native OpenBIM authoring package for Bonsai.
- `orientation.json`: exact axis mapping, bounds, transform matrix, and embedded camera.
- `previews/model_views.png`: isometric and five orthographic views.
- `previews/normalized_front.png`: front view using the normalized GLB coordinates.
- `previews/plan_comparison.png`: source and generated plan comparison.
- `reports/validation_report.json`: geometric checks and warnings.
- `reports/ifc_validation_report.json`: IFC entity, relationship, representation, property, type and material checks.
- `RUN_SUMMARY.md`: run metadata and limitations.

Generated execution directories, local runtimes, virtual environments and credentials are intentionally excluded from Git. Each collaborator produces their own timestamped `outputs/` runs locally.

The embedded `Front_View` camera is intended to provide a front-facing initial view. External viewers may choose their own camera, but the normalized model axes and ground plane remain correct.

## Open CAD/BIM authoring

The DXF files intentionally use broadly supported R2013 entities (`LINE`, `LWPOLYLINE`, `ARC`, and `TEXT`) and explicit feet. They are editable linework rather than BIM objects.

The FreeCAD generator can be executed explicitly with:

```bash
.venv/bin/ortho2cad --reuse-spec path/to/building_spec.json --freecad-cmd /path/to/freecadcmd
```

The generated FCStd keeps walls as source boxes plus `Part::Cut` opening operations. Doors, windows, columns, and the slab are editable parametric boxes. Roofs and spaces are native Part features regenerated from `BuildingSpec`.

Bonsai authors IFC natively. Open `bonsai/house_2br_2ba_bonsai.ifc` from a fresh compatible Blender/Bonsai session with **File > Open IFC Project**; a `.blend` conversion is intentionally not part of this workflow.

## Scope and safety

This is a proof of concept. The source document itself is marked for estimating purposes only and not approved for construction. The generated model must not be used for construction, permitting, fabrication, quantity takeoff, or life-safety decisions.
