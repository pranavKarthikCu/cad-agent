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
def add_hole(diameter: float) -> str:
    """Drill a through-hole in the center of the top face."""
    global model
    if model is None:
        return "No part yet. Call create_box first."
    model = model.faces(">Z").workplane().hole(diameter)
    return f"Added hole, diameter {diameter} mm"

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