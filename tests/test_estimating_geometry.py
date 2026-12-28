"""Stone take-off geometry. Expected values are worked by hand in the comments,
never copied from the engine's output."""

from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.estimating.geometry import TakeoffSpec, calculate, compare

SLAB = {"key": "q", "name": "Test quartz", "thickness_mm": 20, "slab_length_mm": 3200, "slab_width_mm": 1600}


def takeoff(*pieces, unit="mm", **material):
    pieces = [{"key": f"p{i}", "label": f"Piece {i}", "material": "q", **p} for i, p in enumerate(pieces)]
    return calculate(TakeoffSpec(unit=unit, materials=[{**SLAB, **material}], pieces=pieces))


def rect(length, width, **extra):
    return {"shape": {"type": "rectangle", "length": length, "width": width}, **extra}


def test_straight_worktop():
    r = takeoff(rect(3000, 600))
    assert r["totals"]["finished_area_m2"] == "1.8000"  # 3.0 x 0.6
    assert r["totals"]["gross_area_m2"] == "2.0700"  # + 15%
    assert r["totals"]["estimated_slabs"] == 1


@pytest.mark.parametrize("unit,l,w", [("mm", 3000, 600), ("cm", 300, 60), ("m", 3, "0.6")])
def test_units_convert_to_the_same_answer(unit, l, w):
    assert takeoff(rect(l, w), unit=unit)["pieces"] == takeoff(rect(3000, 600))["pieces"]


def test_l_shape_counts_the_corner_once():
    r = takeoff({"shape": {"type": "l_shape", "length_a": 3000, "depth_a": 600, "length_b": 2400, "depth_b": 650}})
    # 3000x600 + (2400-600)x650 = 1,800,000 + 1,170,000
    assert r["totals"]["material_area_m2"] == "2.9700"
    assert r["fabrication"]["joint_lm"] == "0.650"
    assert r["pieces"][0]["blanks_mm"] == [["3000", "600"], ["1800", "650"]]


def test_u_shape():
    r = takeoff({"shape": {"type": "u_shape", "length": 3000, "depth": 600, "left_length": 2000, "left_depth": 600,
                           "right_length": 1500, "right_depth": 700}})
    # 3000x600 + 1400x600 + 900x700 = 1.80 + 0.84 + 0.63
    assert r["totals"]["material_area_m2"] == "3.2700"
    assert r["fabrication"]["joint_lm"] == "1.300"


@pytest.mark.parametrize("shape,area", [
    ({"type": "circle", "diameter": 1000}, "0.7854"),  # pi/4
    ({"type": "ellipse", "length": 2000, "width": 1000}, "1.5708"),  # pi x 1 x 0.5
    ({"type": "polygon", "points": [{"x": 0, "y": 0}, {"x": 3000, "y": 0}, {"x": 0, "y": 4000}]}, "6.0000"),
])
def test_curved_and_irregular_areas(shape, area):
    r = takeoff({"shape": shape}, slab_length_mm=5000, slab_width_mm=5000)
    assert r["totals"]["material_area_m2"] == area


def test_polygon_sides_and_circle_edge():
    r = takeoff({"shape": {"type": "polygon", "points": [{"x": 0, "y": 0}, {"x": 300, "y": 0}, {"x": 0, "y": 400}]},
                 "edges": [{"profile": "polished", "sides": ["side_2"]}]})
    assert r["fabrication"]["edges_lm"] == {"polished": "0.500"}  # 3-4-5 triangle
    r = takeoff({"shape": {"type": "circle", "diameter": 1000}, "edges": [{"profile": "bullnose", "sides": ["perimeter"]}]})
    assert r["fabrication"]["edges_lm"] == {"bullnose": "3.142"}


def test_rounded_corners_reduce_finished_area_only():
    r = takeoff(rect(1000, 1000, rounded_corners=[{"radius": 100, "count": 4}]))
    assert r["totals"]["finished_area_m2"] == "0.9914"  # 1 - 4 x 0.01 x (1 - pi/4)
    assert r["totals"]["blank_area_m2"] == "1.0000"


def test_cutouts_do_not_reduce_the_stone_you_buy():
    r = takeoff(rect(3000, 600, cutouts=[
        {"kind": "sink_undermount", "length": 500, "width": 400}, {"kind": "hob", "length": 560, "width": 490},
        {"kind": "tap", "diameter": 35, "quantity": 2}], grooves={"count": 5, "length": 400}))
    # 1.8 - 0.2 - 0.2744 - 2 x pi x 0.0175^2 (0.0019242) = 1.3236758
    assert r["totals"]["finished_area_m2"] == "1.3237"
    assert r["totals"]["material_area_m2"] == "1.8000"
    assert r["fabrication"]["cutouts"] == {"hob": 1, "sink_undermount": 1, "tap": 2}
    assert r["fabrication"]["cutout_polish_lm"] == "1.800"  # undermount sink only
    assert r["fabrication"]["drain_groove_lm"] == "2.000"


def test_island_with_two_mitred_waterfalls():
    top = rect(2400, 900, kind="island", mitred_sides=["left", "right"],
               edges=[{"profile": "polished", "sides": ["front", "back"]}])
    leg = rect(900, 880, kind="waterfall_panel", quantity=2, mitred_sides=["front"],
               edges=[{"profile": "polished", "sides": ["left", "right"]}])
    r = takeoff(top, leg)
    # 2.16 + 2 x 0.792
    assert r["totals"]["material_area_m2"] == "3.7440"
    assert r["fabrication"]["mitre_lm"] == "3.600"  # two joints x two faces x 0.9
    assert r["fabrication"]["edges_lm"] == {"polished": "8.320"}  # 4.8 + 2 x 1.76


def test_mitred_apron_adds_stone_and_both_mitre_faces():
    r = takeoff(rect(3000, 600, returns=[{"side": "front", "drop": 60}]))
    assert r["totals"]["material_area_m2"] == "1.9800"
    assert r["fabrication"]["mitre_lm"] == "6.000"


def test_staircase():
    r = takeoff(rect(1000, 300, kind="stair_tread", quantity=13, edges=[{"profile": "bullnose", "sides": ["front"]}]),
                rect(1000, 180, kind="stair_riser", quantity=14))
    assert r["totals"]["material_area_m2"] == "6.4200"  # 3.9 + 2.52
    assert r["fabrication"]["edges_lm"] == {"bullnose": "13.000"}


def test_layout_exceeds_area_arithmetic_when_pieces_cannot_share():
    # Three 3000x850 runs: 7.65 m2 + 15% = 8.80 m2 -> 2 slabs by area, but two
    # 850 mm runs do not fit across a 1600 mm slab, so three are needed.
    r = takeoff(*[rect(3000, 850)] * 3)
    m = r["materials"][0]
    assert (m["slabs_by_area"], m["slabs_by_layout"], m["estimated_slabs"]) == (2, 3, 3)


def test_layout_is_physically_valid():
    r = takeoff(rect(1200, 600, quantity=9), rect(900, 300, quantity=7), rect(2500, 100, quantity=4))
    boxes = [(p["slab"], *(D(p[f]) for f in ("x_mm", "y_mm", "length_mm", "width_mm"))) for p in r["materials"][0]["layout"]]
    assert len(boxes) == 20
    for i, (s, x, y, l, w) in enumerate(boxes):
        assert x >= 20 and y >= 20 and x + l <= 3180 and y + w <= 1580
        for s2, x2, y2, l2, w2 in boxes[i + 1:]:
            assert s != s2 or x + l <= x2 or x2 + l2 <= x or y + w <= y2 or y2 + w2 <= y


def test_oversize_piece_gives_no_slab_count():
    r = takeoff(rect(4000, 600))
    assert r["totals"]["estimated_slabs"] is None
    assert "does not fit" in r["warnings"][0]


def test_grain_locked_piece_is_never_rotated():
    assert takeoff(rect(1000, 3000))["totals"]["estimated_slabs"] == 1
    assert takeoff(rect(1000, 3000, grain_locked=True))["totals"]["estimated_slabs"] is None


def test_result_is_an_estimate_never_a_cutting_instruction():
    r = takeoff(rect(3000, 600))
    assert r["fabrication_ready"] is False and r["status"] == "estimate" and "Not a cutting list" in r["notice"]


def test_deterministic_and_traceable():
    a, b = takeoff(rect(3000, 600)), takeoff(rect(3000, 600))
    assert a == b
    assert takeoff(rect(3000, 601))["fingerprint"] != a["fingerprint"]
    assert a["pieces"][0]["working"].startswith("(3000 x 600) mm, x 1")


def test_no_binary_float_drift():
    r = takeoff(rect("0.1", "0.1", quantity=3), unit="m")
    assert r["totals"]["material_area_m2"] == "0.0300"


@pytest.mark.parametrize("piece", [
    rect(0, 600), rect(-1, 600), rect("NaN", 600), rect("Infinity", 600), rect(3000, 600, quantity=0),
    rect(3000, 600, cutouts=[{"kind": "hob", "length": 3500, "width": 400}]),
    rect(3000, 600, cutouts=[{"kind": "hob", "length": 560, "width": 490, "quantity": 9}]),
    rect(3000, 600, cutouts=[{"kind": "hob", "length": 560}]),
    rect(3000, 600, edges=[{"profile": "polished", "sides": ["nowhere"]}]),
    rect(3000, 600, edges=[{"profile": "a", "sides": ["front"]}, {"profile": "b", "sides": ["front"]}]),
    rect(3000, 600, mitred_sides=["front"], returns=[{"side": "front", "drop": 60}]),
    rect(3000, 600, material="unknown"),
    rect(3000, 600, rounded_corners=[{"radius": 400, "count": 1}]),
    {"shape": {"type": "l_shape", "length_a": 3000, "depth_a": 600, "length_b": 600, "depth_b": 600}},
    {"shape": {"type": "u_shape", "length": 1200, "depth": 600, "left_length": 2000, "left_depth": 600,
               "right_length": 2000, "right_depth": 600}},
    {"shape": {"type": "polygon", "points": [{"x": 0, "y": 0}, {"x": 10, "y": 10}, {"x": 10, "y": 0}, {"x": 0, "y": 10}]}},
])
def test_impossible_geometry_is_refused(piece):
    with pytest.raises(ValidationError):
        takeoff(piece)


def test_compare_lists_only_what_changed():
    before = takeoff(rect(3000, 600))
    assert compare(before, takeoff(rect(3000, 600)))["quantities_changed"] is False
    diff = compare(before, takeoff(rect(3000, 650), rect(600, 600)))
    assert diff["pieces_added"] == ["p1"] and diff["pieces_changed"] == ["p0"]
    assert {"quantity": "material_area_m2", "before": "1.8000", "after": "2.3100"} in diff["changes"]
