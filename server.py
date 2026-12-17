import io
import math
from pathlib import Path

from mcp.server.fastmcp import FastMCP, Image
import cadquery as cq
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_IN

import render

PREVIEW_DIR = Path(__file__).resolve().parent / "previews"

mcp = FastMCP("cad-agent")
model = None    # the part currently being built
history = []    # earlier versions of `model`, newest last, for undo

NO_PART = "No part yet. Call create_box first."


def _set_model(new) -> None:
    """Replace the current part, keeping the old one for undo."""
    global model
    history.append(model)
    model = new


def _outer_corner_edges():
    """The sharp vertical edges at the 4 outer corners of the part.

    `edges("|Z")` returns every straight edge parallel to Z. That includes
    the seam edge of each hole: CadQuery builds a hole's wall from one
    cylindrical face whose ends meet along a vertical line. A real outer
    corner sits on BOTH an X extreme and a Y extreme of the bounding box;
    a hole seam lies inside the part, so it is filtered out.
    """
    bb = model.val().BoundingBox()
    tol = 1e-6

    def is_outer_corner(edge) -> bool:
        c = edge.Center()
        on_x = abs(c.x - bb.xmin) < tol or abs(c.x - bb.xmax) < tol
        on_y = abs(c.y - bb.ymin) < tol or abs(c.y - bb.ymax) < tol
        return on_x and on_y

    return model.edges("|Z").filter(is_outer_corner)


def _check_corner_size(size: float, what: str) -> str | None:
    """Shared validation for fillet radius / chamfer distance."""
    if model is None:
        return NO_PART
    if size <= 0:
        return f"{what} must be positive."
    bb = model.val().BoundingBox()
    limit = min(bb.xlen, bb.ylen) / 2
    if size >= limit:
        return f"{what} too large: must be < {limit:.2f} mm."
    return None


@mcp.tool()
def create_box(length: float, width: float, height: float) -> str:
    """Create a rectangular block (mm) as the current part."""
    if min(length, width, height) <= 0:
        return "All dimensions must be positive."
    _set_model(cq.Workplane("XY").box(length, width, height))
    return f"Created box {length}x{width}x{height} mm"


@mcp.tool()
def add_hole(diameter: float, x: float = 0.0, y: float = 0.0,
             depth: float | None = None) -> str:
    """Drill a hole into the top face (mm).

    x, y: offset of the hole centre from the centre of the top face.
    depth: hole depth from the top face; omit for a through-hole.
    """
    kind, err = _drill([(x, y)], diameter, depth)
    if err:
        return err
    return f"Added {kind}, diameter {diameter} mm at ({x}, {y})"


@mcp.tool()
def add_hole_grid(diameter: float, rows: int, cols: int,
                  x_spacing: float, y_spacing: float | None = None,
                  x: float = 0.0, y: float = 0.0,
                  depth: float | None = None) -> str:
    """Drill a rows x cols grid of identical holes into the top face (mm).

    x_spacing / y_spacing: centre-to-centre distance along X / Y
        (y_spacing defaults to x_spacing).
    x, y: offset of the grid's centre from the centre of the top face.
    depth: hole depth; omit for through-holes.
    Example: 4 corner holes on a 60 x 40 plate, 8 mm in from each edge:
        add_hole_grid(4, rows=2, cols=2, x_spacing=44, y_spacing=24)
    """
    if rows < 1 or cols < 1:
        return "rows and cols must be at least 1."
    if y_spacing is None:
        y_spacing = x_spacing
    if (cols > 1 and x_spacing <= 0) or (rows > 1 and y_spacing <= 0):
        return "Spacing must be positive."
    if (cols > 1 and x_spacing <= diameter) or (rows > 1 and y_spacing <= diameter):
        return f"Spacing must be larger than the diameter ({diameter} mm) or the holes merge."

    points = [(x + (c - (cols - 1) / 2) * x_spacing,
               y + (r - (rows - 1) / 2) * y_spacing)
              for r in range(rows) for c in range(cols)]
    kind, err = _drill(points, diameter, depth)
    if err:
        return err
    return (f"Added {rows} x {cols} grid of {len(points)} holes ({kind}), diameter "
            f"{diameter} mm, spacing {x_spacing} x {y_spacing} mm, centred at ({x}, {y})")


@mcp.tool()
def add_hole_circle(diameter: float, count: int, circle_diameter: float,
                    x: float = 0.0, y: float = 0.0, start_angle: float = 0.0,
                    depth: float | None = None) -> str:
    """Drill `count` identical holes evenly spaced on a circle (a bolt circle), in mm.

    circle_diameter: diameter of the circle the hole centres lie on.
    x, y: offset of the circle's centre from the centre of the top face.
    start_angle: angle of the first hole in degrees, counter-clockwise from +X.
    depth: hole depth; omit for through-holes.
    """
    if count < 1:
        return "count must be at least 1."
    if circle_diameter <= 0:
        return "circle_diameter must be positive."
    R = circle_diameter / 2
    if count > 1:
        gap = 2 * R * math.sin(math.pi / count)  # centre-to-centre distance
        if gap <= diameter:
            return (f"Holes would merge: neighbours are {gap:.2f} mm apart, "
                    f"which must be more than the diameter ({diameter} mm).")

    points = []
    for i in range(count):
        a = math.radians(start_angle + 360 * i / count)
        points.append((x + R * math.cos(a), y + R * math.sin(a)))
    kind, err = _drill(points, diameter, depth)
    if err:
        return err
    return (f"Added {count} holes ({kind}), diameter {diameter} mm, on a "
            f"{circle_diameter} mm circle centred at ({x}, {y})")


def _drill(points, diameter: float, depth: float | None):
    """Check and drill holes at `points` (offsets from the top-face centre).

    All holes are checked first and then cut in one operation, so a
    pattern goes in completely or not at all, and one undo removes it.
    Returns (kind, None) on success, where kind is "through-hole" or
    "blind hole, depth N mm", or (None, error message) on failure.
    """
    if model is None:
        return None, NO_PART
    if diameter <= 0:
        return None, "Diameter must be positive."
    if depth is not None and depth <= 0:
        return None, "Depth must be positive (omit it for a through-hole)."

    bb = model.val().BoundingBox()
    r = diameter / 2
    cx, cy = (bb.xmin + bb.xmax) / 2, (bb.ymin + bb.ymax) / 2

    # Check each hole against the real outline of the top face (including
    # rounded or chamfered corners), not just the bounding box: the centre
    # must be inside the outline and at least r away from its edge.
    outline = model.faces(">Z").val().outerWire()
    top = cq.Face.makeFromWires(outline)
    for x, y in points:
        hx, hy = cx + x, cy + y
        centre = cq.Vertex.makeVertex(hx, hy, bb.zmax)
        inside = BRepClass_FaceClassifier(
            top.wrapped, gp_Pnt(hx, hy, bb.zmax), 1e-6).State() == TopAbs_IN
        if not inside or centre.distance(outline) < r - 1e-9:
            return None, (f"Hole at ({x:g}, {y:g}) with diameter {diameter} would "
                          f"break out of the part's outline (top face is "
                          f"{bb.xlen:.1f} x {bb.ylen:.1f} mm).")

    through = depth is None or depth >= bb.zlen
    try:
        new = (model.faces(">Z")
                    .workplane(centerOption="CenterOfBoundBox")
                    .pushPoints(points)
                    .hole(diameter, None if through else depth))
    except Exception as e:
        return None, f"Hole failed: {e}"
    if not new.val().isValid():
        return None, "Hole failed: resulting solid is invalid (overlaps another feature?)."
    _set_model(new)
    return ("through-hole" if through else f"blind hole, depth {depth:g} mm"), None


@mcp.tool()
def add_fillet(radius: float) -> str:
    """Round the 4 vertical outer corner edges of the block (mm)."""
    err = _check_corner_size(radius, "Radius")
    if err:
        return err
    corners = _outer_corner_edges()
    n = corners.size()
    if n != 4:
        return f"Expected 4 sharp vertical corners, found {n} (already filleted or chamfered?)."
    try:
        new = corners.fillet(radius)
    except Exception as e:
        return f"Fillet failed: {e}"
    if not new.val().isValid():
        return "Fillet failed: resulting solid is invalid (does it cut into a hole?)."
    _set_model(new)
    return f"Filleted 4 vertical corners, radius {radius} mm"


@mcp.tool()
def add_chamfer(distance: float) -> str:
    """Bevel the 4 vertical outer corner edges of the block at 45 degrees (mm)."""
    err = _check_corner_size(distance, "Distance")
    if err:
        return err
    corners = _outer_corner_edges()
    n = corners.size()
    if n != 4:
        return f"Expected 4 sharp vertical corners, found {n} (already filleted or chamfered?)."
    try:
        new = corners.chamfer(distance)
    except Exception as e:
        return f"Chamfer failed: {e}"
    if not new.val().isValid():
        return "Chamfer failed: resulting solid is invalid (does it cut into a hole?)."
    _set_model(new)
    return f"Chamfered 4 vertical corners, distance {distance} mm"


@mcp.tool()
def undo() -> str:
    """Undo the last change to the part."""
    global model
    if not history:
        return "Nothing to undo."
    model = history.pop()
    if model is None:
        return "Undone. There is no part now."
    return "Undone. " + get_info()


@mcp.tool()
def reset() -> str:
    """Discard the current part and all undo history."""
    global model
    model = None
    history.clear()
    return "Reset. There is no part now."


@mcp.tool()
def export_step(path: str) -> str:
    """Export the current part to a STEP file."""
    if model is None:
        return "No part to export."
    cq.exporters.export(model, path)
    return f"Exported to {path}"


@mcp.tool()
def render_preview(view: str = "all", path: str | None = None):
    """Render a shaded picture of the current part and return it as a PNG.

    view: "all" (a 2 x 2 sheet of iso, top, front and right views),
          or one of "iso", "top", "front", "right".
    path: where to save the PNG; defaults to previews/<view>.png in the
          server folder.
    """
    if model is None:
        return NO_PART
    if view != "all" and view not in render.VIEWS:
        return f"Unknown view {view!r}. Use: all, " + ", ".join(render.VIEWS) + "."

    shape = model.val()
    img = render.render_sheet(shape) if view == "all" else render.render(shape, view)

    out = Path(path) if path else PREVIEW_DIR / f"{view}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return [f"Rendered {view} view, saved to {out}",
            Image(data=buf.getvalue(), format="png")]


@mcp.tool()
def get_info() -> str:
    """Report bounding box, volume and B-Rep counts of the current part."""
    if model is None:
        return NO_PART
    shape = model.val()
    bb = shape.BoundingBox()
    return (
        f"Bounding box: {bb.xlen:.1f} x {bb.ylen:.1f} x {bb.zlen:.1f} mm; "
        f"volume: {shape.Volume():.1f} mm^3; "
        f"faces: {len(shape.Faces())}, edges: {len(shape.Edges())}, "
        f"vertices: {len(shape.Vertices())}"
    )


if __name__ == "__main__":
    mcp.run()
