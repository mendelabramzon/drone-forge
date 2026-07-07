"""Preview mesh: layout-fidelity STL for visual sanity checks.

Boxes + cylinders assembled from the design's layout parameters. This is
NOT print geometry — print-grade parts come from the template's build123d
generators (milestone M2). Pure-python binary STL writer, zero deps.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

Tri = tuple[tuple[float, float, float], ...]  # 3 vertices, mm


def _box(cx, cy, cz, dx, dy, dz) -> list[Tri]:
    x0, x1 = cx - dx / 2, cx + dx / 2
    y0, y1 = cy - dy / 2, cy + dy / 2
    z0, z1 = cz - dz / 2, cz + dz / 2
    v = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = [
        (0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6),
        (0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2),
        (2, 6, 7), (2, 7, 3), (3, 7, 4), (3, 4, 0),
    ]
    return [(v[a], v[b], v[c]) for a, b, c in faces]


def _cylinder(p0, p1, radius, segments=24) -> list[Tri]:
    ax = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    length = math.sqrt(sum(a * a for a in ax))
    if length == 0:
        return []
    ax = tuple(a / length for a in ax)
    ref = (0.0, 0.0, 1.0) if abs(ax[2]) < 0.9 else (1.0, 0.0, 0.0)
    u = (
        ax[1] * ref[2] - ax[2] * ref[1],
        ax[2] * ref[0] - ax[0] * ref[2],
        ax[0] * ref[1] - ax[1] * ref[0],
    )
    un = math.sqrt(sum(a * a for a in u))
    u = tuple(a / un for a in u)
    w = (
        ax[1] * u[2] - ax[2] * u[1],
        ax[2] * u[0] - ax[0] * u[2],
        ax[0] * u[1] - ax[1] * u[0],
    )
    ring0, ring1 = [], []
    for k in range(segments):
        a = 2 * math.pi * k / segments
        off = tuple(radius * (math.cos(a) * u[i] + math.sin(a) * w[i]) for i in range(3))
        ring0.append(tuple(p0[i] + off[i] for i in range(3)))
        ring1.append(tuple(p1[i] + off[i] for i in range(3)))
    tris: list[Tri] = []
    for k in range(segments):
        k2 = (k + 1) % segments
        tris.append((ring0[k], ring1[k], ring1[k2]))
        tris.append((ring0[k], ring1[k2], ring0[k2]))
        tris.append((p0, ring0[k2], ring0[k]))
        tris.append((p1, ring1[k], ring1[k2]))
    return tris


def build_preview_mesh(design) -> list[Tri]:
    p = design.template_params
    n = design.sizing.n_rotors
    r = float(p["motor_circle_radius_mm"])
    hub = float(p.get("plate_span_mm", 2 * float(p.get("hub_radius_mm", 60))))
    prop_d = None
    tris: list[Tri] = []
    tris += _box(0, 0, 10, hub, hub, 6)  # top plate
    tris += _box(0, 0, 60, hub, hub, 6)  # bottom plate
    boom_r = 15.0 if "boom_tube" in str(p) or "boom_length_mm" in p else 8.0
    angle0 = math.pi / n if n == 6 else math.pi / 4
    for k in range(n):
        a = angle0 + 2 * math.pi * k / n
        x, y = r * math.cos(a), r * math.sin(a)
        hx, hy = (hub / 2 - 5) * math.cos(a), (hub / 2 - 5) * math.sin(a)
        tris += _cylinder((hx, hy, 35.0), (x, y, 35.0), boom_r)
        tris += _cylinder((x, y, 35.0), (x, y, 0.0), 14.0)  # motor
        tris += _cylinder((x, y, -2.0), (x, y, -6.0), 30.0)  # prop hub puck
    gear = float(p.get("gear_height_mm", 0))
    if gear > 60:
        for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            gx, gy = sx * hub / 2 * 0.8, sy * hub / 2 * 0.8
            tris += _cylinder((gx, gy, 63.0), (gx * 1.4, gy * 1.4, 63.0 + gear), 8.0)
    tris += _box(0, 0, 38, hub * 0.7, hub * 0.5, 45)  # battery bay
    return tris


def write_binary_stl(tris: list[Tri], path: str | Path, name: bytes = b"droneforge-preview") -> None:
    with open(path, "wb") as f:
        f.write(name.ljust(80, b"\0")[:80])
        f.write(struct.pack("<I", len(tris)))
        for a, b, c in tris:
            ux = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            vx = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
            nx = (
                ux[1] * vx[2] - ux[2] * vx[1],
                ux[2] * vx[0] - ux[0] * vx[2],
                ux[0] * vx[1] - ux[1] * vx[0],
            )
            ln = math.sqrt(sum(t * t for t in nx)) or 1.0
            f.write(struct.pack("<3f", *(t / ln for t in nx)))
            for v in (a, b, c):
                f.write(struct.pack("<3f", *v))
            f.write(struct.pack("<H", 0))
