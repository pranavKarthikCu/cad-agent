from mcp.server.fastmcp import FastMCP
import cadquery as cq

mcp = FastMCP("cad-agent")
model = None  # the part currently being built

@mcp.tool()
def create_box(length: float, width: float, height: float) -> str:
    """Create a rectangular block (mm) as the current part."""
    global model
    model = cq.Workplane("XY").box(length, width, height)
    return f"Created box {length}x{width}x{height} mm"

@mcp.tool()
def add_hole(diameter: float, x: float = 0.0, y: float = 0.0,
             depth: float | None = None) -> str:
    """Drill a hole into the top face (mm).

    x, y: offset of the hole centre from the centre of the top face.
    depth: hole depth from the top face; omit for a through-hole.
    """
    global model
    if model is None:
        return "No part yet. Call create_box first."
    if diameter <= 0:
        return "Diameter must be positive."
    if depth is not None and depth <= 0:
        return "Depth must be positive (omit it for a through-hole)."

    bb = model.val().BoundingBox()
    r = diameter / 2
    cx, cy = (bb.xmin + bb.xmax) / 2, (bb.ymin + bb.ymax) / 2
    hx, hy = cx + x, cy + y
    if (hx - r < bb.xmin or hx + r > bb.xmax or
            hy - r < bb.ymin or hy + r > bb.ymax):
        return (f"Hole at ({x}, {y}) with diameter {diameter} would break "
                f"out of the part (top face is {bb.xlen:.1f} x {bb.ylen:.1f} mm).")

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
    model = new

    kind = "through-hole" if through else f"blind hole, depth {depth} mm"
    return f"Added {kind}, diameter {diameter} mm at ({x}, {y})"

@mcp.tool()
def add_fillet(radius: float) -> str:
    """Round the 4 vertical outer corner edges of the block (mm)."""
    global model
    if model is None:
        return "No part yet. Call create_box first."
    if radius <= 0:
        return "Radius must be positive."

    bb = model.val().BoundingBox()
    if radius >= min(bb.xlen, bb.ylen) / 2:
        return f"Radius too large: must be < {min(bb.xlen, bb.ylen) / 2:.2f} mm."

    tol = 1e-6

    def is_outer_corner(edge) -> bool:
        # A vertical edge is an outer corner only if it sits on BOTH an X
        # extreme and a Y extreme of the bounding box. The hole's seam edge
        # is also a straight line parallel to Z, but it lies inside the
        # block (at the hole radius from the centre), so it fails this test.
        c = edge.Center()
        on_x = abs(c.x - bb.xmin) < tol or abs(c.x - bb.xmax) < tol
        on_y = abs(c.y - bb.ymin) < tol or abs(c.y - bb.ymax) < tol
        return on_x and on_y

    corners = model.edges("|Z").filter(is_outer_corner)
    n = corners.size()
    if n != 4:
        return f"Expected 4 sharp vertical corners, found {n} (already filleted?)."

    try:
        model = corners.fillet(radius)
    except Exception as e:
        return f"Fillet failed: {e}"
    return f"Filleted 4 vertical corners, radius {radius} mm"

@mcp.tool()
def export_step(path: str) -> str:
    """Export the current part to a STEP file."""
    if model is None:
        return "No part to export."
    cq.exporters.export(model, path)
    return f"Exported to {path}"

@mcp.tool()
def get_info() -> str:
    """Report bounding box, volume and B-Rep counts of the current part."""
    if model is None:
        return "No part yet. Call create_box first."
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