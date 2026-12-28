"""Stone take-off geometry: pure, deterministic, database-free.

Everything is exact `Decimal` millimetres in, m² / linear metres / counts out.
Three quantities are kept apart because confusing them is how jobs lose money:

* finished area  - what the customer ends up with (shape less cut-outs)
* material area  - the stone in the piece (cut-outs are NOT deducted: the stone
                   removed for a sink is still bought)
* blank area     - the rectangles that must come out of a slab

Slab counts are an ESTIMATE from a simple shelf layout. They are never a
cutting list: seams, vein matching, defects and machine limits are not
modelled, so `fabrication_ready` is always False here. Only a person approving
a production drawing (app/drawings) can make a job ready to cut.
"""

import hashlib
import json
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

ENGINE_VERSION = "stone-takeoff/1"
PI = Decimal("3.14159265358979323846")
MM2_PER_M2 = Decimal(1_000_000)
MM_PER_UNIT = {"mm": Decimal(1), "cm": Decimal(10), "m": Decimal(1000)}
ESTIMATE_NOTICE = (
    "Estimated quantities for quoting. Not a cutting list: seams, vein matching, slab defects "
    "and machine limits are not modelled. Confirm against an approved production drawing before cutting."
)

Dim = Annotated[Decimal, Field(gt=0, le=Decimal(100_000), allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Shapes ---------------------------------------------------------------


class Rectangle(_Strict):
    type: Literal["rectangle"] = "rectangle"
    length: Dim
    width: Dim


class LShape(_Strict):
    """Overall outside lengths: both runs are measured into the corner."""

    type: Literal["l_shape"] = "l_shape"
    length_a: Dim
    depth_a: Dim
    length_b: Dim
    depth_b: Dim

    @model_validator(mode="after")
    def _legs(self):
        if self.length_b <= self.depth_a or self.length_a <= self.depth_b:
            raise ValueError("Each run of an L-shape must be longer than the depth of the other run")
        return self


class UShape(_Strict):
    """`length` is the back run; left/right are overall lengths into the corners."""

    type: Literal["u_shape"] = "u_shape"
    length: Dim
    depth: Dim
    left_length: Dim
    left_depth: Dim
    right_length: Dim
    right_depth: Dim

    @model_validator(mode="after")
    def _legs(self):
        if self.left_length <= self.depth or self.right_length <= self.depth:
            raise ValueError("Each side run of a U-shape must be longer than the back run's depth")
        if self.left_depth + self.right_depth >= self.length:
            raise ValueError("The side runs of a U-shape overlap: the back run is too short")
        return self


class Point(_Strict):
    x: Annotated[Decimal, Field(ge=0, le=Decimal(100_000), allow_inf_nan=False)]
    y: Annotated[Decimal, Field(ge=0, le=Decimal(100_000), allow_inf_nan=False)]


class Polygon(_Strict):
    """Irregular shape, corners in order."""

    type: Literal["polygon"] = "polygon"
    points: list[Point] = Field(min_length=3, max_length=60)

    @model_validator(mode="after")
    def _simple(self):
        p = [(q.x, q.y) for q in self.points]
        n = len(p)
        for i in range(n):
            if p[i] == p[(i + 1) % n]:
                raise ValueError("Two consecutive corners are the same point")
            for j in range(i + 1, n):
                if j == i + 1 or (i == 0 and j == n - 1):
                    continue
                if _segments_touch(p[i], p[i + 1], p[j], p[(j + 1) % n]):
                    raise ValueError("The outline crosses itself; list the corners in order")
        if _polygon_area(p) == 0:
            raise ValueError("The outline encloses no area")
        return self


class Circle(_Strict):
    type: Literal["circle"] = "circle"
    diameter: Dim


class Ellipse(_Strict):
    type: Literal["ellipse"] = "ellipse"
    length: Dim
    width: Dim


Shape = Annotated[Union[Rectangle, LShape, UShape, Polygon, Circle, Ellipse], Field(discriminator="type")]

PieceKind = Literal[
    "worktop", "island", "peninsula", "waterfall_panel", "splashback", "upstand", "sill", "vanity_top",
    "stair_tread", "stair_riser", "hearth", "fireplace_panel", "mantel", "other",
]
CutoutKind = Literal["sink_undermount", "sink_inset", "hob", "tap", "socket", "other"]


# --- Piece details --------------------------------------------------------


class Edge(_Strict):
    """Either named sides of the shape or an explicit measured length."""

    profile: str = Field(min_length=1, max_length=60)
    sides: list[str] | None = Field(default=None, min_length=1, max_length=60)
    length: Dim | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.sides is None) == (self.length is None):
            raise ValueError("Give an edge either `sides` or a measured `length`, not both")
        if self.sides and len(set(self.sides)) != len(self.sides):
            raise ValueError("The same side is listed twice for one edge")
        return self


class MitredReturn(_Strict):
    """A drop/build-up strip mitred to one side, e.g. a 60mm apron."""

    side: str
    drop: Dim


class Cutout(_Strict):
    kind: CutoutKind
    quantity: int = Field(default=1, ge=1, le=100)
    length: Dim | None = None
    width: Dim | None = None
    diameter: Dim | None = None
    # Undermount openings show their edge, so they are polished by default.
    polished: bool | None = None

    @model_validator(mode="after")
    def _size(self):
        rect = self.length is not None and self.width is not None
        if rect == (self.diameter is not None) or (self.length is None) != (self.width is None):
            raise ValueError("A cut-out needs length and width, or a diameter")
        if self.polished is None:
            self.polished = self.kind == "sink_undermount"
        return self


class DrainGrooves(_Strict):
    count: int = Field(ge=1, le=50)
    length: Dim


class RoundedCorners(_Strict):
    radius: Dim
    count: int = Field(ge=1, le=60)


class Piece(_Strict):
    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=200)
    kind: PieceKind = "worktop"
    material: str = Field(min_length=1, max_length=64, description="key of an entry in `materials`")
    quantity: int = Field(default=1, ge=1, le=500)
    shape: Shape
    edges: list[Edge] = Field(default_factory=list, max_length=60)
    # Side of THIS piece mitred to a neighbour (waterfall to island top).
    mitred_sides: list[str] = Field(default_factory=list, max_length=60)
    returns: list[MitredReturn] = Field(default_factory=list, max_length=60)
    cutouts: list[Cutout] = Field(default_factory=list, max_length=60)
    grooves: DrainGrooves | None = None
    rounded_corners: list[RoundedCorners] = Field(default_factory=list, max_length=10)
    # L/U runs are normally cut as separate legs and joined on site.
    one_piece: bool = False
    grain_locked: bool = False


class StoneMaterial(_Strict):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    thickness_mm: Dim
    finish: str | None = Field(default=None, max_length=100)
    # Slab size is always millimetres and always stated: never a guessed default.
    slab_length_mm: Dim
    slab_width_mm: Dim
    waste_percent: Annotated[Decimal, Field(ge=0, le=100, allow_inf_nan=False)] = Decimal(15)


class TakeoffSpec(_Strict):
    unit: Literal["mm", "cm", "m"] = "mm"
    kerf_mm: Annotated[Decimal, Field(ge=0, le=20, allow_inf_nan=False)] = Decimal(4)
    slab_trim_mm: Annotated[Decimal, Field(ge=0, le=200, allow_inf_nan=False)] = Decimal(20)
    materials: list[StoneMaterial] = Field(min_length=1, max_length=20)
    pieces: list[Piece] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def _references(self):
        keys = [m.key for m in self.materials]
        if len(set(keys)) != len(keys):
            raise ValueError("Material keys must be unique")
        if len({p.key for p in self.pieces}) != len(self.pieces):
            raise ValueError("Piece keys must be unique")
        if sum(p.quantity for p in self.pieces) > 500:
            raise ValueError("A take-off is limited to 500 pieces")
        for piece in self.pieces:
            if piece.material not in keys:
                raise ValueError(f"'{piece.label}' uses an unknown material '{piece.material}'")
            _Measured(piece, MM_PER_UNIT[self.unit])  # raises on impossible geometry
        for m in self.materials:
            if min(m.slab_length_mm, m.slab_width_mm) <= 2 * self.slab_trim_mm:
                raise ValueError(f"Slab trim leaves nothing usable on '{m.name}'")
        return self


# --- Outline maths --------------------------------------------------------


def _polygon_area(p) -> Decimal:
    n = len(p)
    return abs(sum(p[i][0] * p[(i + 1) % n][1] - p[(i + 1) % n][0] * p[i][1] for i in range(n))) / 2


def _dist(a, b) -> Decimal:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2).sqrt()


def _segments_touch(a, b, c, d) -> bool:
    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    def on(o, p, q):
        return min(o[0], p[0]) <= q[0] <= max(o[0], p[0]) and min(o[1], p[1]) <= q[1] <= max(o[1], p[1])

    d1, d2, d3, d4 = cross(c, d, a), cross(c, d, b), cross(a, b, c), cross(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and 0 not in (d1, d2, d3, d4):
        return True
    return (d1 == 0 and on(c, d, a)) or (d2 == 0 and on(c, d, b)) or (d3 == 0 and on(a, b, c)) or (d4 == 0 and on(a, b, d))


class _Measured:
    """One piece resolved to millimetres."""

    def __init__(self, piece: Piece, k: Decimal):
        s = piece.shape
        self.piece = piece
        self.joints: list[Decimal] = []
        if isinstance(s, Rectangle):
            l, w = s.length * k, s.width * k
            self.area, self.bbox = l * w, (l, w)
            self.sides = {"front": l, "back": l, "left": w, "right": w}
            self.blanks = [(l, w)]
            self.formula = f"{_n(l)} x {_n(w)}"
        elif isinstance(s, LShape):
            a, da, b, db = (v * k for v in (s.length_a, s.depth_a, s.length_b, s.depth_b))
            self.area, self.bbox = a * da + (b - da) * db, (a, b)
            self.sides = {"back_a": a, "end_a": da, "front_a": a - db, "front_b": b - da, "end_b": db, "back_b": b}
            self.blanks = [(a, b)] if piece.one_piece else [(a, da), (b - da, db)]
            self.joints = [] if piece.one_piece else [db]
            self.formula = f"{_n(a)} x {_n(da)} + ({_n(b)} - {_n(da)}) x {_n(db)}"
        elif isinstance(s, UShape):
            l, d, ll, ld, rl, rd = (
                v * k for v in (s.length, s.depth, s.left_length, s.left_depth, s.right_length, s.right_depth)
            )
            self.area, self.bbox = l * d + (ll - d) * ld + (rl - d) * rd, (l, max(ll, rl))
            self.sides = {
                "back": l, "left_back": ll, "left_end": ld, "left_front": ll - d,
                "front": l - ld - rd, "right_front": rl - d, "right_end": rd, "right_back": rl,
            }
            self.blanks = [self.bbox] if piece.one_piece else [(l, d), (ll - d, ld), (rl - d, rd)]
            self.joints = [] if piece.one_piece else [ld, rd]
            self.formula = f"{_n(l)} x {_n(d)} + ({_n(ll)} - {_n(d)}) x {_n(ld)} + ({_n(rl)} - {_n(d)}) x {_n(rd)}"
        elif isinstance(s, Polygon):
            p = [(q.x * k, q.y * k) for q in s.points]
            self.area = _polygon_area(p)
            xs, ys = [q[0] for q in p], [q[1] for q in p]
            self.bbox = (max(xs) - min(xs), max(ys) - min(ys))
            self.sides = {f"side_{i + 1}": _dist(p[i], p[(i + 1) % len(p)]) for i in range(len(p))}
            self.blanks = [self.bbox]
            self.formula = f"shoelace area of {len(p)} corners"
        elif isinstance(s, Circle):
            d = s.diameter * k
            self.area, self.bbox = PI * d * d / 4, (d, d)
            self.sides, self.blanks = {"perimeter": PI * d}, [(d, d)]
            self.formula = f"pi x {_n(d)}^2 / 4"
        else:
            l, w = s.length * k, s.width * k
            a, b = l / 2, w / 2
            h = ((a - b) / (a + b)) ** 2
            self.area, self.bbox = PI * a * b, (l, w)
            # Ramanujan's second approximation.
            self.sides = {"perimeter": PI * (a + b) * (1 + 3 * h / (10 + (4 - 3 * h).sqrt()))}
            self.blanks = [(l, w)]
            self.formula = f"pi x {_n(a)} x {_n(b)}"

        for corner in piece.rounded_corners:
            r = corner.radius * k
            if 2 * r > min(self.bbox):
                raise ValueError(f"'{piece.label}': a corner radius is larger than the piece")
            self.area -= corner.count * r * r * (1 - PI / 4)
            self.formula += f" - {corner.count} rounded corner(s) r{_n(r)}"

        self.cutout_area = Decimal(0)
        for c in piece.cutouts:
            size = (c.diameter * k, c.diameter * k) if c.diameter else (c.length * k, c.width * k)
            if max(size) >= max(self.bbox) or min(size) >= min(self.bbox):
                raise ValueError(f"'{piece.label}': a cut-out is larger than the piece")
            self.cutout_area += c.quantity * (PI * size[0] ** 2 / 4 if c.diameter else size[0] * size[1])
        if self.cutout_area >= self.area:
            raise ValueError(f"'{piece.label}': the cut-outs remove more stone than the piece contains")

        self.edges = [
            (e.profile.strip(), e.length * k if e.length else sum((self.side(x) for x in e.sides), Decimal(0)))
            for e in piece.edges
        ]
        named = [x for e in piece.edges for x in (e.sides or [])]
        clash = set(piece.mitred_sides) & {r.side for r in piece.returns}
        if clash:
            raise ValueError(f"'{piece.label}': side '{sorted(clash)[0]}' is both mitred and returned")
        if len(set(named)) != len(named):
            raise ValueError(f"'{piece.label}': one side has two edge profiles")
        # Both faces of a mitre are cut. A mitred side of this piece is one
        # face (the neighbour declares its own); a return is both.
        self.mitre = sum((self.side(x) for x in piece.mitred_sides), Decimal(0))
        self.return_area = Decimal(0)
        for r in piece.returns:
            run = self.side(r.side)
            self.mitre += 2 * run
            self.return_area += run * r.drop * k
            self.blanks.append((run, r.drop * k))
        self.grooves = piece.grooves.count * piece.grooves.length * k if piece.grooves else Decimal(0)
        self.cutout_polish = sum(
            (c.quantity * (PI * c.diameter if c.diameter else 2 * (c.length + c.width)) * k
             for c in piece.cutouts if c.polished),
            Decimal(0),
        )

    def side(self, name: str) -> Decimal:
        if name not in self.sides:
            raise ValueError(f"'{self.piece.label}' has no side '{name}'. Use one of: {', '.join(self.sides)}")
        return self.sides[name]


# --- Slab layout estimate -------------------------------------------------


def estimate_layout(blanks, slab, *, kerf: Decimal, trim: Decimal) -> dict:
    """First-fit-decreasing shelf layout. `blanks` is [(ref, length, width, may_rotate)].

    Deterministic and deliberately simple: it proves the blanks CAN be placed
    in this many slabs, so it never under-counts the way area arithmetic does
    when several long pieces will not share a slab. It is not optimal."""
    usable = (slab[0] - 2 * trim, slab[1] - 2 * trim)
    oriented, oversize = [], []
    for ref, a, b, rotate in blanks:
        options = [(a, b)] + ([(b, a)] if rotate and a != b else [])
        options = [o for o in options if o[0] <= usable[0] and o[1] <= usable[1]]
        if not options:
            oversize.append(ref)
            continue
        # Lie flat: the longer the piece runs along the slab, the lower the shelf.
        oriented.append((ref, *min(options, key=lambda o: (o[1], -o[0]))))
    oriented.sort(key=lambda r: (-r[2], -r[1], r[0]))
    slabs: list[dict] = []
    for ref, l, w in oriented:
        for n, s in enumerate(slabs):
            shelf = next((h for h in s["shelves"] if w <= h["height"] and h["x"] + l <= usable[0]), None)
            if shelf is None and s["y"] + w <= usable[1]:
                shelf = {"y": s["y"], "height": w, "x": Decimal(0)}
                s["shelves"].append(shelf)
                s["y"] += w + kerf
            if shelf is not None:
                break
        else:
            shelf = {"y": Decimal(0), "height": w, "x": Decimal(0)}
            slabs.append({"shelves": [shelf], "y": w + kerf, "placed": []})
            s, n = slabs[-1], len(slabs) - 1
        s["placed"].append({"ref": ref, "slab": n + 1, "x_mm": _n(shelf["x"] + trim), "y_mm": _n(shelf["y"] + trim),
                            "length_mm": _n(l), "width_mm": _n(w)})
        shelf["x"] += l + kerf
    return {"slabs": len(slabs), "oversize": oversize, "placements": [p for s in slabs for p in s["placed"]]}


# --- Take-off -------------------------------------------------------------


def _n(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01"), ROUND_HALF_UP).normalize(), "f")


def _m2(mm2: Decimal) -> Decimal:
    return (mm2 / MM2_PER_M2).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def _m(mm: Decimal) -> Decimal:
    return (mm / 1000).quantize(Decimal("0.001"), ROUND_HALF_UP)


def spec_fingerprint(spec: TakeoffSpec) -> str:
    """Same measurements, same fingerprint: ties a stored result to its inputs."""
    payload = json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{ENGINE_VERSION}:{payload}".encode()).hexdigest()


def calculate(spec: TakeoffSpec) -> dict:
    """JSON-safe result; every number is a string so no float ever touches it."""
    k = MM_PER_UNIT[spec.unit]
    pieces, by_material = [], {m.key: [] for m in spec.materials}
    edge_totals: dict[str, Decimal] = {}
    cutouts: dict[str, int] = {}
    mitre = grooves = joints = polish = Decimal(0)
    for piece in spec.pieces:
        m, q = _Measured(piece, k), piece.quantity
        by_material[piece.material].append(m)
        for profile, length in m.edges:
            edge_totals[profile] = edge_totals.get(profile, Decimal(0)) + length * q
        for c in piece.cutouts:
            cutouts[c.kind] = cutouts.get(c.kind, 0) + c.quantity * q
        mitre += m.mitre * q
        grooves += m.grooves * q
        joints += sum(m.joints, Decimal(0)) * q
        polish += m.cutout_polish * q
        material_mm2 = (m.area + m.return_area) * q
        pieces.append({
            "key": piece.key, "label": piece.label, "kind": piece.kind, "material": piece.material, "quantity": q,
            "finished_area_m2": str(_m2((m.area + m.return_area - m.cutout_area) * q)),
            "material_area_m2": str(_m2(material_mm2)),
            "blank_area_m2": str(_m2(sum((a * b for a, b in m.blanks), Decimal(0)) * q)),
            "edge_lm": str(_m(sum((x for _, x in m.edges), Decimal(0)) * q)),
            "mitre_lm": str(_m(m.mitre * q)),
            "cutouts": sum(c.quantity for c in piece.cutouts) * q,
            "blanks_mm": [[_n(a), _n(b)] for a, b in m.blanks],
            "sides_mm": {name: _n(v) for name, v in m.sides.items()},
            "working": f"({m.formula}) mm" + (f" + returns {_n(m.return_area)} mm2" if m.return_area else "")
            + f", x {q}; cut-outs {_n(m.cutout_area)} mm2 each",
        })

    materials = []
    for mat in spec.materials:
        rows = by_material[mat.key]
        area = sum(((m.area + m.return_area) * m.piece.quantity for m in rows), Decimal(0))
        finished = area - sum((m.cutout_area * m.piece.quantity for m in rows), Decimal(0))
        blank = sum((a * b * m.piece.quantity for m in rows for a, b in m.blanks), Decimal(0))
        gross = blank * (1 + mat.waste_percent / 100)
        slab_area = mat.slab_length_mm * mat.slab_width_mm
        blanks = [
            (f"{m.piece.label} #{n + 1}" + (f" part {i + 1}" if len(m.blanks) > 1 else ""), a, b, not m.piece.grain_locked)
            for m in rows for n in range(m.piece.quantity) for i, (a, b) in enumerate(m.blanks)
        ]
        layout = estimate_layout(blanks, (mat.slab_length_mm, mat.slab_width_mm), kerf=spec.kerf_mm, trim=spec.slab_trim_mm)
        by_area = int((gross / slab_area).to_integral_value(ROUND_CEILING))
        estimate = None if layout["oversize"] else max(by_area, layout["slabs"])
        materials.append({
            "key": mat.key, "name": mat.name, "finish": mat.finish, "thickness_mm": _n(mat.thickness_mm),
            "slab_size_mm": [_n(mat.slab_length_mm), _n(mat.slab_width_mm)], "slab_area_m2": str(_m2(slab_area)),
            "finished_area_m2": str(_m2(finished)), "material_area_m2": str(_m2(area)), "blank_area_m2": str(_m2(blank)),
            "waste_percent": _n(mat.waste_percent), "waste_allowance_m2": str(_m2(gross - blank)),
            "gross_area_m2": str(_m2(gross)),
            "slabs_by_area": by_area, "slabs_by_layout": layout["slabs"], "estimated_slabs": estimate,
            "oversize_blanks": layout["oversize"], "layout": layout["placements"],
        })

    warnings = [
        f"{ref} does not fit a {m['slab_size_mm'][0]} x {m['slab_size_mm'][1]} mm slab of {m['name']}. "
        "Add a join or choose a larger slab; no slab count is given until it fits."
        for m in materials for ref in m["oversize_blanks"]
    ]
    total = lambda field: str(sum((Decimal(m[field]) for m in materials), Decimal(0)))  # noqa: E731
    return {
        "engine": ENGINE_VERSION, "fingerprint": spec_fingerprint(spec),
        "status": "estimate", "fabrication_ready": False, "notice": ESTIMATE_NOTICE, "warnings": warnings,
        "totals": {
            "finished_area_m2": total("finished_area_m2"), "material_area_m2": total("material_area_m2"),
            "blank_area_m2": total("blank_area_m2"), "gross_area_m2": total("gross_area_m2"),
            "waste_allowance_m2": total("waste_allowance_m2"),
            "estimated_slabs": None if any(m["estimated_slabs"] is None for m in materials)
            else sum(m["estimated_slabs"] for m in materials),
        },
        "fabrication": {
            "edges_lm": {name: str(_m(v)) for name, v in sorted(edge_totals.items())},
            "mitre_lm": str(_m(mitre)), "joint_lm": str(_m(joints)), "drain_groove_lm": str(_m(grooves)),
            "cutout_polish_lm": str(_m(polish)), "cutouts": dict(sorted(cutouts.items())),
        },
        "materials": materials, "pieces": pieces,
    }


def compare(before: dict, after: dict) -> dict:
    """What a revision changed, quantity by quantity. Only differences are listed."""
    changes = []

    def note(label, old, new):
        if old != new:
            changes.append({"quantity": label, "before": old, "after": new})

    for field, old in before["totals"].items():
        note(field, old, after["totals"].get(field))
    fb, fa = before["fabrication"], after["fabrication"]
    for field in ("mitre_lm", "joint_lm", "drain_groove_lm", "cutout_polish_lm"):
        note(field, fb[field], fa[field])
    for group, zero in (("edges_lm", "0.000"), ("cutouts", 0)):
        for name in sorted(set(fb[group]) | set(fa[group])):
            note(f"{group}.{name}", fb[group].get(name, zero), fa[group].get(name, zero))
    mb, ma = ({m["key"]: m for m in r["materials"]} for r in (before, after))
    for key in sorted(set(mb) | set(ma)):
        old, new = mb.get(key, {}), ma.get(key, {})
        for field in ("name", "thickness_mm", "finish", "gross_area_m2", "estimated_slabs"):
            note(f"material.{key}.{field}", old.get(field), new.get(field))
    pb, pa = ({p["key"]: p for p in r["pieces"]} for r in (before, after))
    return {
        "changes": changes,
        "pieces_added": sorted(set(pa) - set(pb)), "pieces_removed": sorted(set(pb) - set(pa)),
        "pieces_changed": sorted(k for k in set(pa) & set(pb) if pa[k] != pb[k]),
        "quantities_changed": bool(changes),
    }
