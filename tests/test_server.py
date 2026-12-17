import math
import re

import cadquery as cq
import pytest

import server as s

BOX = 40 * 20 * 10  # volume of the standard 40 x 20 x 10 test block


@pytest.fixture(autouse=True)
def fresh_state():
    s.reset()
    yield
    s.reset()


def volume() -> float:
    return s.model.val().Volume()


def faces() -> int:
    return len(s.model.val().Faces())


def cylinder_centres():
    return sorted(
        (round(f.Center().x, 3), round(f.Center().y, 3))
        for f in s.model.faces("%CYLINDER").vals()
    )


def corner_cut(r: float) -> float:
    """Area removed from one corner by a fillet of radius r."""
    return r * r - math.pi * r * r / 4


# --- create_box / get_info -------------------------------------------------

def test_no_part_messages():
    assert s.get_info() == s.NO_PART
    assert s.add_hole(6) == s.NO_PART
    assert s.add_fillet(2) == s.NO_PART
    assert s.add_chamfer(2) == s.NO_PART
    assert s.export_step("x.step") == "No part to export."


def test_create_box():
    s.create_box(40, 20, 10)
    assert volume() == pytest.approx(BOX)
    assert faces() == 6
    assert "40.0 x 20.0 x 10.0" in s.get_info()


def test_create_box_rejects_non_positive():
    assert "positive" in s.create_box(40, 0, 10)
    assert s.model is None


# --- add_hole --------------------------------------------------------------

def test_centred_through_hole():
    s.create_box(40, 20, 10)
    s.add_hole(6)
    assert volume() == pytest.approx(BOX - math.pi * 9 * 10)
    assert faces() == 7
    assert cylinder_centres() == [(0, 0)]


def test_offset_and_blind_holes():
    s.create_box(40, 20, 10)
    assert "through-hole" in s.add_hole(6, x=12, y=-4)
    assert "blind hole" in s.add_hole(4, x=-12, y=3, depth=5)
    assert volume() == pytest.approx(BOX - math.pi * 9 * 10 - math.pi * 4 * 5)
    assert cylinder_centres() == [(-12, 3), (12, -4)]


def test_depth_at_least_height_is_through():
    s.create_box(40, 20, 10)
    assert "through-hole" in s.add_hole(6, depth=10)
    assert volume() == pytest.approx(BOX - math.pi * 9 * 10)


@pytest.mark.parametrize("kwargs, msg", [
    (dict(diameter=0), "Diameter must be positive"),
    (dict(diameter=3, depth=-1), "Depth must be positive"),
    (dict(diameter=6, x=18), "break out"),
    (dict(diameter=6, y=-8), "break out"),
])
def test_hole_rejects_bad_input(kwargs, msg):
    s.create_box(40, 20, 10)
    assert msg in s.add_hole(**kwargs)
    assert volume() == pytest.approx(BOX)


def test_hole_respects_rounded_corner():
    # This hole is inside the bounding box but outside the rounded corner.
    s.create_box(40, 20, 10)
    s.add_fillet(8)
    before = volume()
    assert "break out" in s.add_hole(1.5, x=19, y=9)
    assert volume() == pytest.approx(before)
    # A hole well inside the rounded outline is still fine.
    assert "Added" in s.add_hole(3, x=14, y=4)


def test_hole_respects_chamfered_corner():
    s.create_box(40, 20, 10)
    s.add_chamfer(5)
    assert "break out" in s.add_hole(1, x=18.5, y=8.5)
    assert "Added" in s.add_hole(1, x=14, y=4)


# --- add_fillet / add_chamfer ---------------------------------------------

def test_fillet_skips_hole_seam():
    s.create_box(40, 20, 10)
    s.add_hole(6)
    # |Z alone also picks the hole's vertical seam edge...
    assert s.model.edges("|Z").size() == 5
    # ...but the corner selector keeps only the 4 outer corners.
    assert s._outer_corner_edges().size() == 4
    assert "Filleted" in s.add_fillet(3)
    assert volume() == pytest.approx(BOX - math.pi * 9 * 10 - 4 * corner_cut(3) * 10)
    assert faces() == 11


def test_fillet_with_offset_holes():
    s.create_box(40, 20, 10)
    s.add_hole(6, x=12, y=-4)
    s.add_hole(4, x=-12, y=3, depth=5)
    assert "Filleted" in s.add_fillet(2)


@pytest.mark.parametrize("tool", [s.add_fillet, s.add_chamfer])
def test_corner_size_validation(tool):
    s.create_box(40, 20, 10)
    assert "positive" in tool(0)
    assert "too large" in tool(10)
    assert volume() == pytest.approx(BOX)


def test_chamfer_volume():
    s.create_box(40, 20, 10)
    assert "Chamfered" in s.add_chamfer(2)
    assert volume() == pytest.approx(BOX - 4 * (2 * 2 / 2) * 10)
    assert faces() == 10


@pytest.mark.parametrize("first, second", [
    (s.add_fillet, s.add_fillet),
    (s.add_fillet, s.add_chamfer),
    (s.add_chamfer, s.add_fillet),
])
def test_corners_only_once(first, second):
    s.create_box(40, 20, 10)
    first(2)
    before = volume()
    assert "found 0" in second(2)
    assert volume() == pytest.approx(before)


# --- undo / reset ----------------------------------------------------------

def test_undo_steps_back():
    s.create_box(40, 20, 10)
    s.add_hole(6)
    s.add_fillet(3)
    assert "Undone" in s.undo()
    assert faces() == 7
    assert "Undone" in s.undo()
    assert volume() == pytest.approx(BOX)
    assert "no part" in s.undo()
    assert s.model is None
    assert s.undo() == "Nothing to undo."


def test_failed_operation_is_not_recorded():
    s.create_box(40, 20, 10)
    s.add_hole(6, x=30)  # rejected
    s.undo()
    assert s.model is None


def test_undo_restores_previous_box():
    s.create_box(40, 20, 10)
    s.create_box(10, 10, 10)
    s.undo()
    assert volume() == pytest.approx(BOX)


def test_reset():
    s.create_box(40, 20, 10)
    s.add_hole(6)
    s.reset()
    assert s.model is None
    assert s.undo() == "Nothing to undo."


# --- export_step -----------------------------------------------------------

def test_export_step_round_trip(tmp_path):
    s.create_box(40, 20, 10)
    s.add_hole(6, x=5)
    s.add_fillet(2)
    path = tmp_path / "part.step"
    assert "Exported" in s.export_step(str(path))
    loaded = cq.importers.importStep(str(path)).val()
    assert loaded.Volume() == pytest.approx(volume(), rel=1e-6)


# --- render_preview --------------------------------------------------------

def _pixels(img_content):
    from io import BytesIO
    from PIL import Image as PILImage
    return PILImage.open(BytesIO(img_content.data))


def test_render_preview_no_part():
    assert s.render_preview() == s.NO_PART


def test_render_preview_unknown_view():
    s.create_box(40, 20, 10)
    assert "Unknown view" in s.render_preview("side")


@pytest.mark.parametrize("view, size", [("all", (1200, 900)), ("iso", (800, 600))])
def test_render_preview_draws_part(tmp_path, view, size):
    s.create_box(40, 20, 10)
    s.add_hole(6, x=5)
    s.add_fillet(2)
    out = tmp_path / "p.png"
    text, image = s.render_preview(view, str(out))
    assert str(out) in text and out.exists()
    img = _pixels(image).convert("RGB")
    assert img.size == size
    # The part covers a good share of the picture (not just background).
    import numpy as np
    non_white = int((np.asarray(img) != 255).any(axis=2).sum())
    assert non_white > 0.15 * size[0] * size[1]


def test_render_top_view_shows_through_hole():
    # Looking straight down, a through-hole shows the white background.
    s.create_box(40, 20, 10)
    s.add_hole(6)
    _, image = s.render_preview("top")
    img = _pixels(image).convert("RGB")
    w, h = img.size
    assert img.getpixel((w // 2, h // 2)) == (255, 255, 255)
    assert img.getpixel((w // 2 + 100, h // 2)) != (255, 255, 255)


# --- hole patterns ---------------------------------------------------------

PLATE = 60 * 40 * 8  # volume of the 60 x 40 x 8 plate used below


def hole_vol(d, h):
    return math.pi * (d / 2) ** 2 * h


def test_grid_corner_holes():
    s.create_box(60, 40, 8)
    msg = s.add_hole_grid(4, rows=2, cols=2, x_spacing=44, y_spacing=24)
    assert "4 holes" in msg
    assert cylinder_centres() == [(-22, -12), (-22, 12), (22, -12), (22, 12)]
    assert volume() == pytest.approx(PLATE - 4 * hole_vol(4, 8))


def test_grid_offset_and_default_y_spacing():
    s.create_box(60, 40, 8)
    s.add_hole_grid(3, rows=2, cols=3, x_spacing=10, x=5, y=-2)
    assert cylinder_centres() == [
        (-5, -7), (-5, 3), (5, -7), (5, 3), (15, -7), (15, 3)]


def test_grid_blind_holes():
    s.create_box(60, 40, 8)
    msg = s.add_hole_grid(4, rows=1, cols=3, x_spacing=15, depth=3)
    assert "blind hole, depth 3 mm" in msg
    assert volume() == pytest.approx(PLATE - 3 * hole_vol(4, 3))


@pytest.mark.parametrize("kwargs, msg", [
    (dict(rows=0, cols=2, x_spacing=10), "at least 1"),
    (dict(rows=2, cols=2, x_spacing=-10), "positive"),
    (dict(rows=2, cols=2, x_spacing=4), "merge"),
    (dict(rows=2, cols=2, x_spacing=58), "break out"),
])
def test_grid_rejects_bad_input(kwargs, msg):
    s.create_box(60, 40, 8)
    assert msg in s.add_hole_grid(4, **kwargs)
    assert volume() == pytest.approx(PLATE)


def test_grid_is_all_or_nothing_and_one_undo_step():
    s.create_box(60, 40, 8)
    # The outer column would break out; nothing at all may be drilled.
    assert "break out" in s.add_hole_grid(4, rows=1, cols=5, x_spacing=14.5)
    assert volume() == pytest.approx(PLATE)
    s.add_hole_grid(4, rows=2, cols=2, x_spacing=44, y_spacing=24)
    s.undo()
    assert volume() == pytest.approx(PLATE)


def test_grid_respects_rounded_corners():
    s.create_box(60, 40, 8)
    s.add_fillet(10)
    # 4 mm holes 2.5 mm in from the corner fit the box but not the rounding.
    assert "break out" in s.add_hole_grid(4, rows=2, cols=2,
                                          x_spacing=55, y_spacing=35)


def test_bolt_circle():
    s.create_box(60, 60, 8)
    msg = s.add_hole_circle(5, count=4, circle_diameter=40)
    assert "4 holes" in msg
    assert cylinder_centres() == [(-20, 0), (0, -20), (0, 20), (20, 0)]
    assert volume() == pytest.approx(60 * 60 * 8 - 4 * hole_vol(5, 8))


def test_bolt_circle_start_angle_and_offset():
    s.create_box(80, 60, 8)
    s.add_hole_circle(3, count=6, circle_diameter=30, x=10, start_angle=30)
    expected = sorted(
        (round(10 + 15 * math.cos(math.radians(30 + 60 * i)), 3),
         round(15 * math.sin(math.radians(30 + 60 * i)), 3))
        for i in range(6))
    assert cylinder_centres() == expected


@pytest.mark.parametrize("kwargs, msg", [
    (dict(count=0, circle_diameter=40), "at least 1"),
    (dict(count=4, circle_diameter=0), "positive"),
    (dict(count=12, circle_diameter=18), "merge"),
    (dict(count=4, circle_diameter=58), "break out"),
])
def test_bolt_circle_rejects_bad_input(kwargs, msg):
    s.create_box(60, 60, 8)
    assert msg in s.add_hole_circle(5, **kwargs)
    assert volume() == pytest.approx(60 * 60 * 8)


def test_patterns_need_a_part():
    assert s.add_hole_grid(4, 2, 2, 10) == s.NO_PART
    assert s.add_hole_circle(4, 4, 20) == s.NO_PART
