# cad-agent

An [MCP](https://modelcontextprotocol.io) server that lets Claude build simple
mechanical parts with [CadQuery](https://cadquery.readthedocs.io): a block with
holes and rounded or bevelled corners, exported as STEP.

All dimensions are in millimetres. The server holds one part at a time.

## Tools

| Tool | What it does |
|---|---|
| `create_box(length, width, height)` | Starts a new part: a block centred on the origin. |
| `add_hole(diameter, x=0, y=0, depth=None)` | Drills a hole into the top face. `x`, `y` offset it from the face centre; leave `depth` out for a through-hole. Rejects holes that would break out of the part's outline, rounded or chamfered corners included. |
| `add_fillet(radius)` | Rounds the 4 outer vertical corners. |
| `add_chamfer(distance)` | Bevels the 4 outer vertical corners at 45°. |
| `undo()` | Steps back one change. Rejected operations are not recorded. |
| `reset()` | Discards the part and the undo history. |
| `get_info()` | Reports bounding box, volume and face/edge/vertex counts. |
| `export_step(path)` | Writes the part to a STEP file. |

A tool that cannot do what was asked returns a message saying why and leaves the
part unchanged.

### How the corner edges are chosen

`add_fillet` and `add_chamfer` start from `edges("|Z")`, every straight edge
parallel to Z. That also picks up the vertical seam edge of each hole (CadQuery
builds a hole's wall from one cylindrical face whose ends meet along a line), so
the result is filtered to edges lying on both an X and a Y extreme of the
bounding box. Only the 4 outer corners pass. If there aren't exactly 4 (for
example, the corners are already rounded), the tool refuses.

## Setup

Requires Python 3.10 or newer (developed on 3.11).

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Register the server with Claude Code from this folder:

```powershell
claude mcp add cad-agent -- .venv\Scripts\python.exe server.py
```

Restart the session after changing `server.py` so the new tools are loaded.

## Example

> Make a 40 x 20 x 10 block with a 6 mm hole, round the corners with a 3 mm
> fillet, and tell me its volume.

Claude calls `create_box(40, 20, 10)`, `add_hole(6)`, `add_fillet(3)` and
`get_info()`, and reports 7640.0 mm³.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest
```
