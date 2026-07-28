from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import LineCollection, PolyCollection
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from PIL import Image, ImageDraw, ImageFont

from .model import COLORS, ModelPiece
from .schema import BuildingSpec


def _rgb(kind: str) -> tuple[float, float, float]:
    color = COLORS[kind]
    return tuple(channel / 255 for channel in color[:3])


def _set_equal_3d(ax, bounds: np.ndarray) -> None:
    low, high = bounds
    center = (low + high) / 2
    radius = max(high - low) / 2
    ax.set_xlim(center[0] - radius, center[0] + radius)
    ax.set_ylim(center[1] - radius, center[1] + radius)
    ax.set_zlim(max(-1.0, center[2] - radius), center[2] + radius)
    ax.set_box_aspect((1, 1, 0.65))


def render_model_views(pieces: list[ModelPiece], destination: Path) -> Path:
    vertices = np.vstack([piece.mesh.vertices for piece in pieces])
    bounds = np.array([vertices.min(axis=0), vertices.max(axis=0)])
    views = [
        ("Isometric", 28, -58),
        ("Front", 5, -90),
        ("Right", 5, 0),
        ("Rear", 5, 90),
        ("Left", 5, 180),
        ("Top", 90, -90),
    ]
    figure = plt.figure(figsize=(18, 11), facecolor="#f7f5f0")
    for index, (title, elevation, azimuth) in enumerate(views, start=1):
        ax = figure.add_subplot(2, 3, index, projection="3d")
        ax.set_facecolor("#f7f5f0")
        for piece in pieces:
            triangles = piece.mesh.vertices[piece.mesh.faces]
            collection = Poly3DCollection(
                triangles,
                facecolor=_rgb(piece.kind),
                edgecolor=(0.2, 0.2, 0.2, 0.20),
                linewidth=0.18,
                alpha=0.98 if piece.kind != "window" else 0.55,
            )
            ax.add_collection3d(collection)
        _set_equal_3d(ax, bounds)
        ax.view_init(elev=elevation, azim=azimuth)
        ax.set_axis_off()
        ax.set_title(title, fontsize=14, pad=4)
    figure.suptitle("Orthographic-to-CAD reconstructed model", fontsize=20, y=0.97)
    figure.tight_layout(rect=(0, 0, 1, 0.95))
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination, dpi=180, bbox_inches="tight", facecolor=figure.get_facecolor())
    plt.close(figure)
    return destination


def render_generated_plan(spec: BuildingSpec, destination: Path) -> Path:
    figure, ax = plt.subplots(figsize=(11, 8), facecolor="white")
    wall_map = {wall.id: wall for wall in spec.walls}
    segments = [
        [(wall.start.x_ft, wall.start.y_ft), (wall.end.x_ft, wall.end.y_ft)]
        for wall in spec.walls
    ]
    widths = [6 if wall.kind == "exterior" else 3 for wall in spec.walls]
    ax.add_collection(LineCollection(segments, colors="#242424", linewidths=widths, zorder=2))

    for opening in spec.openings:
        wall = wall_map[opening.wall_id]
        dx = wall.end.x_ft - wall.start.x_ft
        dy = wall.end.y_ft - wall.start.y_ft
        length = (dx * dx + dy * dy) ** 0.5
        ux, uy = dx / length, dy / length
        offset = opening.offset_from_wall_start_ft
        start = (wall.start.x_ft + ux * offset, wall.start.y_ft + uy * offset)
        end = (start[0] + ux * opening.width_ft, start[1] + uy * opening.width_ft)
        color = "#4f9db8" if opening.kind == "window" else "#8b5738"
        ax.plot([start[0], end[0]], [start[1], end[1]], color="white", linewidth=9, zorder=3)
        ax.plot([start[0], end[0]], [start[1], end[1]], color=color, linewidth=4, zorder=4)

    for column in spec.columns:
        ax.add_patch(
            plt.Rectangle(
                (column.center.x_ft - column.width_ft / 2, column.center.y_ft - column.depth_ft / 2),
                column.width_ft,
                column.depth_ft,
                facecolor="#555555",
                zorder=5,
            )
        )
    for room in spec.rooms:
        if room.polygon:
            x = sum(point.x_ft for point in room.polygon) / len(room.polygon)
            y = sum(point.y_ft for point in room.polygon) / len(room.polygon)
            ax.text(x, y, room.name, ha="center", va="center", fontsize=8, color="#555555")

    margin = 3
    ax.set_xlim(-margin, spec.overall_width_ft + margin)
    ax.set_ylim(-margin, spec.overall_depth_ft + margin)
    ax.set_aspect("equal")
    ax.set_xlabel("x (ft), left to right")
    ax.set_ylabel("y (ft), front to rear")
    ax.set_title("Generated plan geometry")
    ax.grid(True, color="#e8e8e8", linewidth=0.5)
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(destination, dpi=180, bbox_inches="tight")
    plt.close(figure)
    return destination


def create_plan_comparison(source_plan: Path, generated_plan: Path, destination: Path) -> Path:
    with Image.open(source_plan).convert("RGB") as source, Image.open(generated_plan).convert("RGB") as generated:
        target_height = 1100
        source.thumbnail((1400, target_height), Image.Resampling.LANCZOS)
        generated.thumbnail((1400, target_height), Image.Resampling.LANCZOS)
        header = 80
        gap = 25
        width = source.width + generated.width + gap
        height = max(source.height, generated.height) + header
        canvas = Image.new("RGB", (width, height), "white")
        canvas.paste(source, (0, header))
        canvas.paste(generated, (source.width + gap, header))
        draw = ImageDraw.Draw(canvas)
        font = ImageFont.load_default(size=24)
        draw.text((10, 20), "Source floor plan (A1.11)", fill="#222222", font=font)
        draw.text((source.width + gap + 10, 20), "Generated geometry", fill="#222222", font=font)
        destination.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(destination, optimize=True)
    return destination


def render_normalized_front(pieces: list[ModelPiece], destination: Path) -> Path:
    """Render X/Y from a Y-up GLB coordinate system, viewed from +Z."""
    triangles: list[tuple[float, np.ndarray, str]] = []
    vertices = np.vstack([piece.mesh.vertices for piece in pieces])
    for piece in pieces:
        for triangle in piece.mesh.vertices[piece.mesh.faces]:
            triangles.append((float(triangle[:, 2].mean()), triangle[:, :2], piece.kind))
    triangles.sort(key=lambda item: item[0])

    figure, ax = plt.subplots(figsize=(13, 7.5), facecolor="#f7f5f0")
    for _, polygon, kind in triangles:
        collection = PolyCollection(
            [polygon],
            facecolor=_rgb(kind),
            edgecolor=(0.2, 0.2, 0.2, 0.18),
            linewidth=0.25,
            alpha=0.98 if kind != "window" else 0.62,
        )
        ax.add_collection(collection)
    margin = max(np.ptp(vertices[:, 0]), np.ptp(vertices[:, 1])) * 0.06
    ax.set_xlim(vertices[:, 0].min() - margin, vertices[:, 0].max() + margin)
    ax.set_ylim(0 - margin * 0.2, vertices[:, 1].max() + margin)
    ax.axhline(0, color="#555555", linewidth=1.2)
    ax.set_aspect("equal")
    ax.set_xlabel("GLB +X")
    ax.set_ylabel("GLB +Y (up)")
    ax.set_title("Normalized GLB - embedded front view (+Z camera)", fontsize=17)
    ax.grid(True, color="#e6e1d8", linewidth=0.5)
    figure.tight_layout()
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination, dpi=180, bbox_inches="tight", facecolor=figure.get_facecolor())
    plt.close(figure)
    return destination
