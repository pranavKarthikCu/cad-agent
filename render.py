"""Software renderer for part previews (numpy + Pillow, no GPU needed).

The part is tessellated into triangles, projected orthographically, and
drawn with a z-buffer and simple directional lighting. The part's real
B-Rep edges (box outline, hole rims, fillet boundaries) are drawn on top
where they are visible, which makes the shape much easier to read than
shading alone.
"""
import numpy as np
from PIL import Image, ImageDraw

# Camera direction (from the part towards the viewer) and screen "up".
VIEWS = {
    "iso":   ((1.0, -1.0, 0.8), (0.0, 0.0, 1.0)),
    "top":   ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "right": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
}

BACKGROUND = (255, 255, 255)
BASE = np.array([120, 160, 205], dtype=float)  # steel blue
EDGE = (30, 35, 45)
SS = 2  # supersampling factor for anti-aliasing


def _basis(view: str):
    d, up = (np.array(a, dtype=float) for a in VIEWS[view])
    w = d / np.linalg.norm(d)                 # towards the viewer
    u = np.cross(up, w); u /= np.linalg.norm(u)  # screen right
    v = np.cross(w, u)                        # screen up
    return u, v, w


def _edge_polylines(shape):
    lines = []
    for e in shape.Edges():
        n = 2 if e.geomType() == "LINE" else 48
        lines.append(np.array([e.positionAt(t).toTuple()
                               for t in np.linspace(0, 1, n)]))
    return lines


def render(shape, view: str = "iso", size=(800, 600)) -> Image.Image:
    """Render one view of a CadQuery shape to a Pillow image."""
    W, H = size[0] * SS, size[1] * SS
    u, v, w = _basis(view)

    verts, tris = shape.tessellate(0.02, 0.1)
    P = np.array([p.toTuple() for p in verts])
    T = np.array(tris, dtype=int)
    edges = _edge_polylines(shape)

    # Orthographic projection: x, y on screen, z = closeness to viewer.
    def project(pts):
        return np.stack([pts @ u, pts @ v, pts @ w], axis=1)

    Q = project(P)
    lo, hi = Q[:, :2].min(axis=0), Q[:, :2].max(axis=0)
    margin = 0.08
    scale = min(W * (1 - 2 * margin) / max(hi[0] - lo[0], 1e-9),
                H * (1 - 2 * margin) / max(hi[1] - lo[1], 1e-9))
    mid = (lo + hi) / 2

    def to_px(q):
        out = q.copy()
        out[:, 0] = (q[:, 0] - mid[0]) * scale + W / 2
        out[:, 1] = H / 2 - (q[:, 1] - mid[1]) * scale
        out[:, 2] = q[:, 2] * scale
        return out

    S = to_px(Q)
    zbuf = np.full((H, W), -np.inf)
    img = np.empty((H, W, 3))
    img[:] = BACKGROUND

    # Light from over the viewer's left shoulder.
    light = w + 0.6 * v - 0.4 * u
    light /= np.linalg.norm(light)

    for a, b, c in T:
        n = np.cross(P[b] - P[a], P[c] - P[a])
        norm = np.linalg.norm(n)
        if norm < 1e-12:
            continue
        n /= norm
        if n @ w < 0:
            n = -n
        shade = 0.35 + 0.65 * max(0.0, float(n @ light))
        colour = np.clip(BASE * shade + 40 * (n @ w), 0, 255)

        tri = S[[a, b, c]]
        x0 = max(int(np.floor(tri[:, 0].min())), 0)
        x1 = min(int(np.ceil(tri[:, 0].max())), W - 1)
        y0 = max(int(np.floor(tri[:, 1].min())), 0)
        y1 = min(int(np.ceil(tri[:, 1].max())), H - 1)
        if x0 > x1 or y0 > y1:
            continue
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1) + 0.5,
                             np.arange(y0, y1 + 1) + 0.5)
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
        den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(den) < 1e-12:
            continue  # triangle seen edge-on
        l1 = ((by - cy) * (xs - cx) + (cx - bx) * (ys - cy)) / den
        l2 = ((cy - ay) * (xs - cx) + (ax - cx) * (ys - cy)) / den
        l3 = 1 - l1 - l2
        inside = (l1 >= 0) & (l2 >= 0) & (l3 >= 0)
        z = l1 * az + l2 * bz + l3 * cz
        region = zbuf[y0:y1 + 1, x0:x1 + 1]
        closer = inside & (z > region)
        region[closer] = z[closer]
        img[y0:y1 + 1, x0:x1 + 1][closer] = colour

    # Draw B-Rep edges where they are not hidden behind a surface.
    span = np.ptp(S[:, 2]) if len(S) else 1.0
    eps = max(0.01 * span, 2.0 * SS)
    out = Image.fromarray(img.astype(np.uint8))
    draw = ImageDraw.Draw(out)
    for line in edges:
        pts = to_px(project(line))
        # Resample the polyline about once per pixel so the depth test
        # can switch the line on and off where it passes behind something.
        seglen = np.hypot(*(np.diff(pts[:, :2], axis=0).T))
        cum = np.concatenate([[0.0], np.cumsum(seglen)])
        if cum[-1] < 1:
            continue
        t = np.linspace(0, cum[-1], int(cum[-1]) + 2)
        dense = np.stack([np.interp(t, cum, pts[:, k]) for k in range(3)], axis=1)
        xi = np.clip(dense[:, 0].astype(int), 0, W - 1)
        yi = np.clip(dense[:, 1].astype(int), 0, H - 1)
        visible = dense[:, 2] >= zbuf[yi, xi] - eps
        # Draw each run of visible samples as one polyline.
        flips = np.flatnonzero(np.diff(visible.astype(np.int8))) + 1
        for run in np.split(np.arange(len(dense)), flips):
            if visible[run[0]] and len(run) > 1:
                draw.line([tuple(p) for p in dense[run, :2]],
                          fill=EDGE, width=2 * SS)

    return out.resize(size, Image.LANCZOS)


def render_sheet(shape, size=(1200, 900)) -> Image.Image:
    """A 2 x 2 sheet with the iso, top, front and right views, labelled."""
    cw, ch = size[0] // 2, size[1] // 2
    sheet = Image.new("RGB", (cw * 2, ch * 2), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    for i, view in enumerate(("iso", "top", "front", "right")):
        x, y = (i % 2) * cw, (i // 2) * ch
        sheet.paste(render(shape, view, (cw, ch)), (x, y))
        draw.text((x + 10, y + 8), view.upper(), fill=(90, 90, 90))
        draw.rectangle([x, y, x + cw - 1, y + ch - 1], outline=(220, 220, 220))
    return sheet
