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

if __name__ == "__main__":
    mcp.run()