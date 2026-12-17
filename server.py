import io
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
    if model is None:
        return NO_PART
    if diameter <= 0:
        return "Diameter must be positive."
    if depth is not None and depth <= 0:
        return "Depth must be positive (omit it for a through-hole)."

    bb = model.val().BoundingBox()
    r = diameter / 2
    hx = (bb.xmin + bb.xmax) / 2 + x
    hy = (bb.ymin + bb.ymax) / 2 + y

    # Check the hole against the real outline of the top face (including
    # rounded or chamfered corners), not just the bounding box: the centre
    # must be inside the outline and at least r away from its edge.
    outline = model.faces(">Z").val().outerWire()
    top = cq.Face.makeFromWires(outline)
    centre = cq.Vertex.makeVertex(hx, hy, bb.zmax)
    inside = BRepClass_FaceClassifier(
        top.wrapped, gp_Pnt(hx, hy, bb.zmax), 1e-6).State() == TopAbs_IN
    if not inside or centre.distance(outline) < r - 1e-9:
        return (f"Hole at ({x}, {y}) with diameter {diameter} would break "
                f"out of the part's outline (top face is "
                f"{bb.xlen:.1f} x {bb.ylen:.1f} mm).")

    through = depth is None or depth >= bb.zlen
    try:
        new = (model.faces(">Z")
                    .workplane(centerOption="CenterOfBoundBox")
                    .pushPoints([(x, y)])
                    .hole(diameter, None if through else depth))
    except Exception as e:
        return f"Hole failed: {e}"
    if not new.val().isValid():
        return "Hole failed: resulting solid is invalid (overlaps another feature?)."
    _set_model(new)

    kind = "through-hole" if through else f"blind hole, depth {depth} mm"
    return f"Added {kind}, diameter {diameter} mm at ({x}, {y})"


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
