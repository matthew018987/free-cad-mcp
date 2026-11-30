# SPDX-License-Identifier: Apache-2.0
"""
1D tolerance stack-ups against a built document (docs/tolerancing-plan.md §5): a stack of tolerances.json
resolved and computed, the stackup and joint_fit checks, the chain proposed from the contacts (auto), and
saving a stack into tolerances.json.

A stack runs along a direction from one gap face to the other. Each link is a dimension on one part between
two features (planar faces square to the direction, axes across it, points) and names an entry of that part's
scheme ("Housing.depth"), or is written inline while exploring ({"part", "from", "to", "tol"}). From the model:
each link's nominal along the direction, its sign (from the traversal) and continuity (each link starts where
the previous one ends: the parts touch there); for the chain, closure (the signed nominals add up to the gap
measured in the model). A link's tolerance comes from its scheme entry (size limits or an ISO 286 class; a
geometric zone gives ±t/2), a fit recorded in the model (halved for a radius), the standard table of a
bought-out bearing (ISO 492 width), or the part's general tolerance (ISO 2768-1, marked ⚠ not specified).
FreeCAD side; the maths and the report text live in tolerancing.py (stdlib).
"""
import itertools
import json
import os
import re
import shutil
import time

import analysis as an
import scheme as sch
import standards
import tolerancing as tl

EPS = 1e-3                  # mm: two link ends meet, and a chain closes, within this
CHECK_TYPES = ("stackup", "joint_fit")
CHECK_SHAPES = {
    "stackup": '{"type": "stackup", "stack": "end-play", "method": "worst_case", "min": 0.05, "max": 0.3} (method '
               'rss or monte_carlo, optionally with "max_out_pct": 0.27)',
    "joint_fit": '{"type": "joint_fit", "a": "Cover.holes(d=5.5)", "b": "Housing.holes(d=4.2)", "screw": "M5", '
                 '"mount": "fixed"} (mount floating or fixed; max_offset 0.01, allow_unmatched)'}


class Context(object):
    """What stacks resolve against: the built document, project.json, the read scheme (scheme.read) and its
    resolution (scheme.resolve). Resolved references and the contacts are cached."""

    def __init__(self, doc, project, scheme, tolres):
        self.doc, self.project, self.scheme = doc, project or {}, scheme
        self.tolres = tolres or {"parts": [], "errors": []}
        self.parts = {p["label"]: p for p in self.tolres.get("parts") or []}
        self.records = {}
        for p in self.tolres.get("parts") or []:
            for r in p["records"]:
                self.records.setdefault((p["label"], r["entry"].get("id")), r)
        self._ents, self._contacts = {}, {}

    def resolve(self, ref):
        if ref not in self._ents:
            try:
                self._ents[ref] = an.resolve(self.doc, ref)
            except an.RefError as e:
                raise tl.ToleranceError(str(e))
        return self._ents[ref]

    def obj(self, label):
        try:
            return an.find(self.doc, label)
        except an.RefError as e:
            raise tl.ToleranceError(str(e))

    def role(self, label):
        p = self.parts.get(label)
        return p["role"] if p and p.get("role") else an.role(self.obj(label))

    def general(self, label):
        """The part's general tolerance: its scheme's (ISO 2768-mK on cnc/turning parts), else project.json's."""
        p = self.parts.get(label)
        if p and p.get("general"):
            return p["general"]
        try:
            return tl.general_spec(self.project, label, sch._process(self.project, label))[0]
        except tl.ToleranceError:
            return (self.project.get("drawing") or {}).get("general_tolerance") or "ISO 2768-m"

    def datums(self, label):
        """{letter: reference} of a part's well-formed datums."""
        p = self.parts.get(label) or {}
        return {k: f.get("ref") for k, f in (p.get("datums") or {}).items() if f.get("ref")}


# ------------------------------------------------------------------ geometry along the direction

def direction(st):
    try:
        return an._dir(st["direction"])
    except an.RefError as e:
        raise tl.ToleranceError("stack %s: %s" % (st["name"], e))


def _axis_of(d):
    """'z' with the sign of d for a direction along a global axis, else None."""
    for k, comp in zip("xyz", (d.x, d.y, d.z)):
        if abs(abs(comp) - 1) < 1e-9:
            return k, (1 if comp > 0 else -1)
    return None


def at_text(c, d):
    """'at z −10.120' (the global coordinate) for a stack along an axis, else 'at −10.120 along it'."""
    ax = _axis_of(d)
    v = c * ax[1] if ax else c
    s = ("%.3f" % v).replace("-", "−")
    return "at %s %s" % (ax[0], s) if ax else "at %s along the stack" % s


def _feats(e):
    return e.feats() if e.kind in ("holes", "bosses") else []


def _end(ref, part, coord, kind, short, entity=None):
    return {"ref": ref, "part": part, "coord": coord, "kind": kind, "short": short, "entity": entity}


def end_of(ctx, ref, d, gap=False, part=None, side=None):
    """A link or gap end as a position along d: a planar face square to d, an axis across d (a hole, shaft,
    cylindrical face, axis(…), frame), or a point. gap: a hole or shaft is its surface towards +d (a radial gap).
    side: 'axis', '+', '-' for a hole or shaft (a radius or diameter link). ToleranceError when it has none."""
    e = ctx.resolve(ref)
    o = getattr(e, "obj", None)
    if o is None:
        raise tl.ToleranceError("%s is not a feature of a part: a stack's faces are Part.face(…), Part.holes(…), "
                                "Part.datum(A) …" % ref)
    if part is not None and o.Label != part:
        raise tl.ToleranceError("%s is on %s, not %s: a link is a dimension on one part" % (ref, o.Label, part))
    short = sch._selector(ref)
    if e.kind in ("holes", "bosses") or (e.kind == "face" and e.shape.Surface.__class__.__name__ == "Cylinder"):
        if e.kind == "face":
            s = e.shape.Surface
            axes = [(an._axis_point(s), an._canon(s.Axis), 2 * s.Radius)]
        else:
            want = sch._kw(ref, "d") or sch._kw(e.label, "d")    # a stepped hole: the Ø named, else its smallest
            axes = [(h["point"], h["axis"], want if want is not None else h["diameters"][0]) for h in _feats(e)]
        for p, a, _ in axes:
            if abs(a.dot(d)) > 1e-6:
                raise tl.ToleranceError("%s has its axis along the stack's direction, so no position along it: a stack "
                                        "across an axis takes the hole or shaft, one along it takes its faces" % ref)
        cs = sorted(set(round(p.dot(d), 6) for p, _, _ in axes))
        if len(cs) > 1:
            raise tl.ToleranceError("%s is %d features at %s: a link needs one, e.g. %s[0]" % (
                ref, len(axes), " … ".join(at_text(c, d)[3:] for c in (cs[0], cs[-1])), ref))
        c, dia = cs[0], axes[0][2]
        if gap or side == "+":
            return _end(ref, o.Label, c + dia / 2.0, "surface", "%s %s" % (short, "+side" if not gap else "wall"), e)
        if side == "-":
            return _end(ref, o.Label, c - dia / 2.0, "surface", "%s −side" % short, e)
        return _end(ref, o.Label, c, "axis", "axis of %s" % short, e)
    pl = e.as_plane() if e.kind in ("face", "plane") else None
    if pl is not None:
        if abs(abs(pl[1].dot(d)) - 1) > 1e-6:
            raise tl.ToleranceError("%s faces %s: a stack's faces are square to its direction" % (
                ref, an._axis_name(pl[1])))
        return _end(ref, o.Label, pl[0].dot(d), "plane", short, e)
    pt = e.as_point()
    if pt is not None:
        return _end(ref, o.Label, pt.dot(d), "point", short, e)
    ax = e.as_axis()
    if ax is not None:
        if abs(ax[1].dot(d)) > 1e-6:
            raise tl.ToleranceError("%s runs along the stack's direction, so it has no position along it" % ref)
        return _end(ref, o.Label, ax[0].dot(d), "axis", short, e)
    raise tl.ToleranceError("%s is %s: a stack's features are planar faces, holes or shafts, axes or points" % (
        ref, e.kind))


# ------------------------------------------------------------------ links

def _short_source(e):
    if e.get("implicit"):
        return "%s, fit from model.py" % e.get("class")
    return e.get("source") or ""


def _bom_spec(o):
    try:
        return (json.loads(getattr(o, "FcBom", "") or "{}") or {}).get("spec")
    except ValueError:
        return None


def _standard_tol(ctx, part, nominal):
    """(upper, lower, source) from the standard tables for a dimension of a bought-out part: a bearing's width
    (ISO 492 normal class). ToleranceError otherwise: a bought-out part has no general tolerance."""
    spec = _bom_spec(ctx.obj(part))
    if spec and standards.is_bearing(spec):
        b = standards.bearing(spec)
        if abs(nominal - b["B"]) < EPS:
            up, lo = b["width_tol"]
            return up, lo, "ISO 492 normal (%s width)" % b["designation"]
    raise tl.ToleranceError("%s is a bought-out part (fc.ref_part), so it has no general tolerance: give the link "
                            "its tolerance from the datasheet (\"tol\": \"0/-0.12\"), or a size entry under parts.%s"
                            % (part, part))


def _general_tol(ctx, part, nominal):
    g = ctx.general(part)
    try:
        v = standards.general_tolerance(g, nominal)
    except ValueError as e:
        raise tl.ToleranceError("%s mm on %s: %s — give the link a tol" % (tl._g(nominal, 3), part, e))
    return v, -v, "%s at %s mm  ⚠ not specified" % (tl.general_linear(g), tl._g(nominal, 3))


def _datum_end(ctx, part, e, d, fend):
    """The end a geometric entry's zone is located from: the first datum of its frame with a position along d."""
    refs = ctx.datums(part)
    for dref in e.get("datums") or []:
        for letter in dref["letters"]:
            if letter in refs:
                try:
                    return end_of(ctx, "%s.datum(%s)" % (part, letter), d, part=part)
                except tl.ToleranceError:
                    continue
    return dict(fend)                     # a form zone, or datums along d: ±t/2 about the feature itself


def resolve_link(ctx, l, d, st, k):
    """A normalized link (tolerancing.normalize_link) → {name, part, ends, nominal, lower, upper, source, fixed,
    cp, dist}. ToleranceError naming the link."""
    where = "%s (link %d)" % (l["name"], k)
    try:
        return _resolve_link(ctx, l, d, st)
    except tl.ToleranceError as e:
        raise tl.ToleranceError("%s: %s" % (where, e))


def _resolve_link(ctx, l, d, st):
    part = l["part"]
    role = ctx.role(part)
    radius = l.get("radius", st.get("radius", False))
    out = {"name": l["name"], "part": part, "fixed": bool(l.get("fixed", role == "ref")), "link": l,
           "cp": float(l.get("cp", st.get("cp", 1.0))), "dist": l.get("dist", "normal")}
    if l["kind"] == "entry":
        rec = ctx.records.get((part, l["id"]))
        if rec is None:
            ids = sorted(i for (p, i) in ctx.records if p == part)
            if part not in ctx.parts:
                raise tl.ToleranceError("%s has no entries in tolerances.json: add {\"id\": \"%s\", \"type\": \"size\", "
                                        "\"between\": [face, face], \"tol\": …} under parts.%s, or write the link "
                                        "inline" % (part, l["id"], part))
            raise tl.ToleranceError("%s has no entry %r in tolerances.json%s (entries: %s)" % (
                part, l["id"], tl._did_you_mean(l["id"], ids), ", ".join(ids) or "none"))
        if rec["status"] == "error":
            bad = next((f["text"] for f in rec["findings"] if f["level"] == "error"), "")
            raise tl.ToleranceError("the entry is ✗ in tolerances.json: %s" % bad)
        e = rec["entry"]
        src = l["name"] + (" (%s)" % _short_source(e) if _short_source(e) else "")
        if e["type"] == "surface":
            raise tl.ToleranceError("a surface texture entry has no dimension: link a size or a geometric entry")
        if e["type"] == "size":
            if "from" in l:
                raise tl.ToleranceError("a size entry's link spans its own features; from/to are for geometric "
                                        "entries (one hole of a pattern …)")
            if e.get("between"):
                if radius and l.get("radius"):
                    raise tl.ToleranceError("radius halves a hole's or shaft's Ø; this size lies between two faces")
                a = end_of(ctx, e["between"][0], d, part=part)
                b = end_of(ctx, e["between"][1], d, part=part)
                nominal = abs(b["coord"] - a["coord"])
                up, lo = tl.size_deviations(e, nominal)
            else:
                dia = rec.get("nominal") or (rec.get("feature") or {}).get("size")
                if not dia:
                    raise tl.ToleranceError("its feature %s has no single Ø" % e.get("feature"))
                up, lo = tl.size_deviations(e, dia)
                if radius:
                    a = end_of(ctx, e["feature"], d, part=part, side="axis")
                    b = dict(a, coord=a["coord"] + dia / 2.0, kind="surface", short="Ø%s %s" % (
                        tl._g(dia, 3), _side_name(d, 1)))
                    a["short"] = "axis"
                    nominal, up, lo = dia / 2.0, up / 2.0, lo / 2.0
                    src += " ÷ 2"
                else:
                    c = end_of(ctx, e["feature"], d, part=part, side="axis")["coord"]
                    a = _end(e["feature"], part, c - dia / 2.0, "surface", "Ø%s %s" % (tl._g(dia, 3),
                                                                                       _side_name(d, -1)))
                    b = _end(e["feature"], part, c + dia / 2.0, "surface", "Ø%s %s" % (tl._g(dia, 3),
                                                                                       _side_name(d, 1)))
                    nominal = dia
        else:                                               # a geometric zone: ±t/2 about the located feature
            t = float(e["tol"])
            up, lo = t / 2.0, -t / 2.0
            if "from" in l:
                a, b = end_of(ctx, l["from"], d, part=part), end_of(ctx, l["to"], d, part=part)
            else:
                b = end_of(ctx, e["feature"], d, part=part)
                a = _datum_end(ctx, part, e, d, b)
            nominal = abs(b["coord"] - a["coord"])
            src = "%s (%s, ±%s)" % (l["name"], tl.CHARACTERISTICS[e["type"]]["symbol"] + " " + tl._g(t), tl._g(t / 2))
    else:
        a, b = end_of(ctx, l["from"], d, part=part), end_of(ctx, l["to"], d, part=part)
        nominal = abs(b["coord"] - a["coord"])
        if nominal < EPS:
            raise tl.ToleranceError("from and to lie at the same position along the stack (%s)" % at_text(a["coord"], d))
        if any(x in l for x in ("tol", "class", "limits")):
            up, lo = tl.size_deviations(l, nominal)
            src = "inline"
        elif role == "ref":
            up, lo, src = _standard_tol(ctx, part, nominal)
        else:
            up, lo, src = _general_tol(ctx, part, nominal)
        if l.get("id") and (part, l["id"]) in ctx.records:
            out["note"] = "%s is written inline here, but tolerances.json has the entry %s: link it by name to use " \
                          "its tolerance" % (l["name"], l["name"])
    out.update(ends=[a, b], nominal=nominal, upper=up, lower=lo, source=src)
    return out


def _side_name(d, sign):
    ax = _axis_of(d)
    if not ax:
        return "+side" if sign > 0 else "−side"
    return "%s%s" % ("+" if sign * ax[1] > 0 else "−", ax[0].upper())


# ------------------------------------------------------------------ the chain

def contacts(ctx, d):
    """Planar contacts square to d between every two solids: [{a, b, coord, fa, fb}] (fa on a, fb on b, opposed
    faces in one plane whose areas overlap): where parts touch along the stack."""
    key = tuple(round(x, 9) for x in (d.x, d.y, d.z))
    if key in ctx._contacts:
        return ctx._contacts[key]
    objs = [o for o in an.results(ctx.doc) if an.global_shape(o).Solids]
    shapes = {o.Label: an.global_shape(o) for o in objs}

    def planes(s):
        out = []
        for f in s.Faces:
            if f.Surface.__class__.__name__ == "Plane":
                q, n = an._plane_of(f)
                if abs(abs(n.dot(d)) - 1) < 1e-6:
                    out.append((f, q, n))
        return out
    pl = {lb: planes(s) for lb, s in shapes.items()}
    out = []
    for A, B in itertools.combinations([o.Label for o in objs], 2):
        if an._bbox_gap(shapes[A].BoundBox, shapes[B].BoundBox) > 1e-6:
            continue
        for fa, qa, na in pl[A]:
            for fb, qb, nb in pl[B]:
                if na.dot(nb) > -1 + 1e-6 or abs((qb - qa).dot(na)) > 1e-6 or \
                        an._bbox_gap(fa.BoundBox, fb.BoundBox) > 1e-6:
                    continue
                try:
                    area = fa.common(fb).Area
                except Exception:  # noqa: BLE001 — a failed boolean: fall back on touching
                    area = 1.0 if fa.distToShape(fb)[0] < 1e-6 else 0.0
                if area > 1e-6:
                    out.append({"a": A, "b": B, "coord": qa.dot(d), "fa": fa, "fb": fb})
    ctx._contacts[key] = out
    return out


def _touching(ctx, d, part, coord):
    """The parts that touch `part` in the plane at coord (square to d)."""
    out = []
    for c in contacts(ctx, d):
        if abs(c["coord"] - coord) < EPS and part in (c["a"], c["b"]):
            other = c["b"] if c["a"] == part else c["a"]
            if other not in out:
                out.append(other)
    return out


def traverse(ctx, d, g0, g1, links):
    """Order the links by continuity from the first gap face and orient each one (start, end, sign). Where no
    link starts at the current end, the next link as listed follows and the break is recorded, naming the two
    ends that should meet. Returns (ordered links, [break texts])."""
    n = len(links)
    used, ordered, breaks = set(), [], []
    pos, prev = g0, None
    while len(used) < n:
        cands = [i for i in range(n) if i not in used and
                 any(abs(e["coord"] - pos["coord"]) < EPS for e in links[i]["ends"])]
        if cands:
            if prev is None:
                cands.sort(key=lambda i: (links[i]["part"] != g0["part"], i))
            i, broke = cands[0], False
        else:
            i, broke = min(j for j in range(n) if j not in used), True
        L = links[i]
        a, b = L["ends"]
        if abs(b["coord"] - pos["coord"]) < abs(a["coord"] - pos["coord"]) - 1e-12:
            a, b = b, a
        if broke:
            breaks.append(_break_text(ctx, d, pos, a, prev, L))
        sign = -1 if b["coord"] - a["coord"] < -1e-12 else 1
        ordered.append(dict(L, start=a, end=b, sign=sign))
        used.add(i)
        pos, prev = b, L
    if abs(pos["coord"] - g1["coord"]) >= EPS:
        breaks.append("the chain does not reach the second gap face: %s %s ≠ %s %s" % (
            pos["ref"], at_text(pos["coord"], d), g1["ref"], at_text(g1["coord"], d)))
    return ordered, breaks


def _break_text(ctx, d, pos, nxt, prev, L):
    head = "%s %s ≠ %s %s" % (pos["ref"], at_text(pos["coord"], d), nxt["ref"], at_text(nxt["coord"], d))
    if prev is None:
        return "the chain does not start at the first gap face: " + head
    if prev["part"] == L["part"]:
        why = "the two dimensions of %s do not meet" % L["part"]
    else:
        why = "something sits between them, or %s is not seated against %s" % (prev["part"], L["part"])
    near = [p for p in _touching(ctx, d, prev["part"], pos["coord"]) if p != L["part"]]
    if near:
        why += " (%s touches %s there: is a link of %s missing?)" % (" and ".join(near), prev["part"], near[0])
    return "%s: %s" % (head, why)


def evaluate(ctx, st, spec=None, methods=("worst_case", "rss"), allocate=None, n=100000, max_out=0.0027):
    """A normalized stack against the build: its links resolved and traversed, then tolerancing.analyse (and
    tolerancing.allocate with allocate = worst_case | rss and a target). ToleranceError when a reference or
    link does not resolve."""
    d = direction(st)
    g0 = end_of(ctx, st["gap"][0], d, gap=True)
    g1 = end_of(ctx, st["gap"][1], d, gap=True)
    links = [resolve_link(ctx, l, d, st, k) for k, l in enumerate(st["links"], 1)]
    if not links:
        raise tl.ToleranceError("stack %s has no links" % st["name"])
    ordered, breaks = traverse(ctx, d, g0, g1, links)
    tlinks = [tl.make_link(L["name"], L["nominal"], L["sign"], L["lower"], L["upper"], fixed=L["fixed"],
                           dist=L["dist"], cp=L["cp"], source=L["source"], part=L["part"],
                           desc="%s → %s" % (L["start"]["short"], L["end"]["short"])) for L in ordered]
    gap = g1["coord"] - g0["coord"]
    res = tl.analyse(tlinks, spec, methods=methods, n=n, max_out=max_out)
    out = {"name": st["name"], "stack": st, "d": d, "g0": g0, "g1": g1, "gap": gap, "links": ordered,
           "result": res, "breaks": breaks, "closes": not breaks and abs(res["nominal"] - gap) < EPS,
           "notes": [L["note"] for L in ordered if L.get("note")]}
    if allocate:
        try:
            out["allocation"] = tl.allocate(tlinks, spec, method=allocate)
        except tl.ToleranceError as e:
            out["allocation"] = {"why": str(e)}
    return out


def _coordinate_ref(ref):
    return bool(re.search(r"\b(?:at|contains)\s*=", ref or ""))


def dir_text(st):
    d = st["direction"]
    return d if isinstance(d, str) else "[%s]" % ", ".join(tl._g(x) for x in d)


def report(ctx, ev, rev=None, params=None):
    """The stackup tool's report: tolerancing.stack_text, then the parameter to change for the centring move and
    any coordinate reference (at=, contains=) that the move would leave behind."""
    st = ev["stack"]
    dtext = dir_text(st)
    lines = [ln.rstrip() for ln in tl.stack_text(ev["name"], ev["result"], direction=dtext, rev=rev,
                                                 closure=ev["gap"], alloc=ev.get("allocation"),
                                                 breaks=ev["breaks"]).splitlines()]
    al = ev.get("allocation") or {}
    if al.get("why") and not al.get("grade") and not any(ln.startswith("allocate") for ln in lines):
        lines.append("allocate   ✗ %s" % al["why"])
    mv = al.get("move")
    if mv:
        L = next((x for x in ev["links"] if x["name"] == mv["link"]), None)
        hits = sorted(k for k, v in (params or {}).items() if isinstance(v, (int, float)) and not isinstance(v, bool)
                      and abs(float(v) - mv["from"]) < 1e-6)
        if len(hits) == 1:
            lines.append("           params.json %s %s → %s, if it sets %s (then rebuild and run the stack again)" % (
                hits[0], tl._g(mv["from"], 4), tl._g(mv["to"], 4), mv["link"]))
        for e in (L or {}).get("ends") or []:
            if _coordinate_ref(e["ref"]):
                better = face_ref(ctx, L["part"], e["entity"].shape, prefer_semantic=True) \
                    if e.get("entity") is not None and e["entity"].kind == "face" else None
                lines.append("           ⚠ %s names a coordinate: after the change it no longer finds the face%s" % (
                    e["ref"], " — write it %s" % better if better and not _coordinate_ref(better) else
                    " — name the face without at= or contains="))
    lines += ["note       " + n for n in ev.get("notes") or []]
    return "\n".join(lines)


# ------------------------------------------------------------------ build report

def summaries(ctx):
    """Every stack of tolerances.json against the build, for the build report: [{name, ok, line, …}]."""
    out = []
    for name, raw in sorted(((ctx.scheme or {}).get("stacks") or {}).items()):
        rec = {"name": name, "ok": False}
        try:
            st = tl.normalize_stack(name, raw)
            ev = evaluate(ctx, st)
            wc, r = ev["result"]["worst_case"], ev["result"]["rss"]
            rec.update(ok=ev["closes"], gap=ev["gap"], nominal=ev["result"]["nominal"],
                       worst_case=[wc["min"], wc["max"]], rss=[r["min"], r["max"]])
            if ev["closes"]:
                rec["line"] = "stack %-10s %s  gap %.3f · chain closes ✓ · worst case %.3f … %.3f · RSS ±3σ %.3f … %.3f" \
                    % (name, dir_text(st), ev["gap"], wc["min"], wc["max"], r["min"], r["max"])
            else:
                rec["line"] = "stack %-10s chain ✗ %s" % (name, ev["breaks"][0] if ev["breaks"] else
                                                          "the links add up to %.3f, the model gap is %.3f" % (
                                                              ev["result"]["nominal"], ev["gap"]))
        except (tl.ToleranceError, an.RefError, ValueError) as e:
            rec["line"] = "stack %-10s ✗ %s" % (name, e)
        out.append(rec)
    return out


# ------------------------------------------------------------------ checks

def evaluate_checks(ctx, checks, all_checks=None):
    """The stackup and joint_fit checks of checks.json. Returns (report lines, results) like
    analysis.evaluate_checks; a malformed check is ✗ with the reason, never an exception."""
    lines, res = [], []
    for c in checks:
        cid, t = str(c.get("id") or c.get("type")), c.get("type")
        try:
            ok, val, detail = (_stackup_check if t == "stackup" else _joint_fit_check)(ctx, c, all_checks or checks)
        except KeyError as e:
            ok, val, detail = False, "error", "missing field '%s' — expected e.g. %s" % (
                e.args[0] if e.args else "?", CHECK_SHAPES.get(t, ""))
        except (tl.ToleranceError, an.RefError, ValueError) as e:
            ok, val, detail = False, "error", str(e)
        except Exception as e:  # noqa: BLE001 — a malformed entry must not crash the build
            ok, val, detail = False, "error", "malformed %s check (%s: %s) — expected e.g. %s" % (
                t, type(e).__name__, e, CHECK_SHAPES.get(t, ""))
        res.append({"id": cid, "type": t, "ok": ok, "value": val, "detail": detail})
        lines.append("  %s %-18s %-11s %s%s" % ("✓" if ok else "✗", cid, t, val, ("   " + detail) if detail else ""))
    return lines, res


def _num(c, k):
    v = c.get(k)
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError("'%s' must be a number — got %s" % (k, json.dumps(v)))
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError("'%s' must be a number — got %s" % (k, json.dumps(v)))


def stack_limits(name, checks, own=None):
    """(min, max) for a stack: the check's own, else the first stackup check on the same stack that has
    them; (None, None) when none does."""
    for c in ([own] if own else []) + [x for x in checks or [] if isinstance(x, dict)]:
        if c.get("type") == "stackup" and c.get("stack") == name and (c.get("min") is not None or
                                                                       c.get("max") is not None):
            return _num(c, "min"), _num(c, "max")
    return None, None


def named_stack(ctx, name):
    """The normalized stack `name` of tolerances.json. ToleranceError naming the ones there are."""
    if ctx.scheme is None:
        raise tl.ToleranceError("no tolerances.json: stacks go under \"stacks\" in it — {\"%s\": {\"direction\": "
                                "\"+Z\", \"gap\": [face, face], \"links\": […]}} (guide(topic='tolerancing'))" % name)
    stacks = ctx.scheme.get("stacks") or {}
    if name not in stacks:
        raise tl.ToleranceError("no stack %r in tolerances.json%s (stacks: %s)" % (
            name, tl._did_you_mean(name, list(stacks)), ", ".join(sorted(stacks)) or "none"))
    return tl.normalize_stack(name, stacks[name])


def _lim_text(lo, hi):
    return ", ".join(x for x in ("≥ %.3f" % lo if lo is not None else "", "≤ %.3f" % hi if hi is not None else "")
                     if x)


def _band_text(lo, hi):
    if lo is not None and hi is not None:
        return "%.3f … %.3f" % (lo, hi)
    return "≥ %.3f" % lo if lo is not None else "≤ %.3f" % hi


def _stackup_check(ctx, c, checks):
    name = c.get("stack")
    if not name:
        raise ValueError("stackup needs stack: the name of a stack in tolerances.json — expected e.g. %s" %
                         CHECK_SHAPES["stackup"])
    method = c.get("method") or "worst_case"
    if method not in tl.STACK_METHODS:
        raise ValueError("method is worst_case, rss or monte_carlo (got %r)" % method)
    pct = _num(c, "max_out_pct")
    if pct is not None and method == "worst_case":
        raise ValueError("max_out_pct (the share of assemblies out of spec) belongs to method rss or monte_carlo")
    lo, hi = stack_limits(name, checks, c)
    if lo is None and hi is None:
        raise ValueError("stackup %s needs min and/or max (the gap's limits in mm), here or on another stackup "
                         "check of the same stack" % name)
    st = named_stack(ctx, name)
    methods = ("worst_case", "rss") + (("monte_carlo",) if method == "monte_carlo" else ())
    ev = evaluate(ctx, st, (lo, hi), methods)
    if not ev["closes"]:
        return False, "chain ✗", ev["breaks"][0] if ev["breaks"] else \
            "the links add up to %.3f, the model gap is %.3f" % (ev["result"]["nominal"], ev["gap"])
    res = ev["result"]
    top = max(res["share"], key=lambda s: s["wc"] if method == "worst_case" else s["rss"])
    gen = [l["name"] for l in res["links"] if "not specified" in (l.get("source") or "")]
    tail = "; %s on the general tolerance" % ", ".join(gen) if gen else ""
    if method == "worst_case":
        wc = res["worst_case"]
        return res["ok"]["worst_case"], "%.3f … %.3f mm (%s)" % (wc["min"], wc["max"], _lim_text(lo, hi)), \
            "worst case, gap %.3f; %s %.0f %% of the range%s" % (ev["gap"], top["name"], 100 * top["wc"], tail)
    r = res[method]
    out = r["out_low"] + r["out_high"]
    model = tl._rss_model(res["links"]) if method == "rss" else "%d samples" % r["n"]
    if pct is None and method == "rss":
        return res["ok"]["rss"], "±3σ %.3f … %.3f mm (%s)" % (r["min"], r["max"], _lim_text(lo, hi)), \
            "RSS (%s), ≈ %s out of spec; %s %.0f %% of the variance%s" % (model, tl._pct(out), top["name"],
                                                                         100 * top["rss"], tail)
    allowed = (pct if pct is not None else 0.27) / 100.0
    what = "RSS ±3σ" if method == "rss" else "Monte Carlo"
    return out <= allowed + 1e-12, "≈ %s outside %s (≤ %s %%)" % (tl._pct(out), _band_text(lo, hi),
                                                                   tl._g(allowed * 100, 4)), \
        "%s %.3f … %.3f (%s); %s %.0f %% of the variance%s" % (what, r["min"], r["max"], model, top["name"],
                                                               100 * top["rss"], tail)


def _hole_spec(o, h):
    f = an._feature_for(o, h) if o is not None and o.TypeId == "PartDesign::Body" else None
    return (str(getattr(f["feature"], "FcSpec", "") or "") if f else ""), f


def _pattern(ctx, ref):
    e = ctx.resolve(ref)
    if e.kind != "holes":
        raise tl.ToleranceError("joint_fit a and b are the two parts' hole patterns, e.g. Cover.holes(d=5.5) — %s is "
                                "%s" % (ref, e.kind))
    return e


def _position_zone(ctx, e, ref):
    """(⌀ zone at MMC, text, entry or None, note) of a hole pattern: its position entry in the scheme, else the
    zone its general tolerance amounts to (±t on two axes → ⌀2√2·t), else 0 for a bought-out part."""
    label = e.obj.Label
    want = set((round(h["point"].x, 3), round(h["point"].y, 3), round(h["point"].z, 3)) for h in e.holes)
    best = None
    for (p, _), r in ctx.records.items():
        en = r["entry"]
        if p != label or en.get("type") != "position" or r["status"] == "error" or not en.get("feature"):
            continue
        try:
            fe = ctx.resolve(en["feature"])
        except tl.ToleranceError:
            continue
        got = set((round(h["point"].x, 3), round(h["point"].y, 3), round(h["point"].z, 3)) for h in _feats(fe))
        if got and want <= got and (best is None or en["tol"] < best["tol"]):
            best = en
    if best is not None:
        return float(best["tol"]), "%s.%s %s" % (label, best["id"], tl.frame_text(best, {"kind": "hole"})), best, ""
    if ctx.role(label) == "ref":
        return 0.0, "%s (bought-out: taken as exact)" % ref, None, ""
    a = e.holes[0]["axis"]
    k = max(range(3), key=lambda i: abs([a.x, a.y, a.z][i]))
    bb = an.tight_bb(an.global_shape(e.obj))
    lows = [bb.XMin, bb.YMin, bb.ZMin]
    g = ctx.general(label)
    ts, words = [], []
    for i in [x for x in range(3) if x != k]:
        dist = max(abs([h["point"].x, h["point"].y, h["point"].z][i] - lows[i]) for h in e.holes)
        v = standards.general_tolerance(g, max(dist, 0.5))
        ts.append(v)
        words.append("±%s on %s (%s mm from the edge)" % (tl._g(v), "xyz"[i], tl._g(dist, 3)))
    z = tl.equivalent_position(ts[0], ts[1])
    return z, "%s on the general tolerance %s: %s → ⌀%s" % (ref, tl.general_linear(g), " and ".join(words),
                                                           tl._g(z, 3)), None, "⚠ not specified"


def _clearance_series(size, d):
    for series in ("fine", "normal", "coarse"):
        if abs(standards.clearance(size, series) - d) < 0.011:
            return series
    return None


def _joint_fit_check(ctx, c, checks):
    a, b = _pattern(ctx, c["a"]), _pattern(ctx, c["b"])
    mount = c.get("mount") or "floating"
    if mount not in ("floating", "fixed"):
        raise ValueError("mount is floating (clearance holes in both parts) or fixed (one part tapped or pressed)")
    specs = {}
    for e in (a, b):
        sp, _ = _hole_spec(e.obj, e.holes[0])
        specs[e.label] = sp
    screw = c.get("screw")
    if not screw:
        m = next((re.match(r"^(M\d+(?:\.\d+)?)\b", s) for s in specs.values() if re.match(r"^M\d", s or "")), None)
        if not m:
            raise ValueError("joint_fit needs screw (e.g. \"M5\"): the holes' specs don't name one")
        screw = m.group(1)
    try:
        size = standards.norm_size(screw)
    except ValueError as ex:
        raise ValueError("screw %r: %s" % (screw, ex))
    F = float(size[1:])

    def is_clear(e):
        return e.holes[0]["diameters"][0] > F + 1e-6
    za, ta, ea, na = _position_zone(ctx, a, c["a"])
    zb, tb, eb, nb = _position_zone(ctx, b, c["b"])
    clear = [e for e in (a, b) if is_clear(e)]
    if mount == "floating" and len(clear) < 2:
        raise ValueError("mount floating needs clearance holes in both parts, but %s are smaller than the %s screw: "
                         "use mount fixed" % (" and ".join(e.label for e in (a, b) if not is_clear(e)), size))
    if mount == "fixed" and len(clear) != 1:
        raise ValueError("mount fixed needs one part with clearance holes and one tapped or pressed: %s" % (
            "both patterns are clearance holes (use mount floating)" if len(clear) == 2 else
            "neither pattern is larger than the %s screw" % size))
    parts = []
    for e in clear:
        dd = min(h["diameters"][0] for h in e.holes)
        series = _clearance_series(size, dd) or ((re.search(r"clearance\s+(fine|normal|coarse)", specs[e.label] or "")
                                                  or [None, None])[1])
        parts.append((e, dd, series))
    notes = []
    if mount == "floating":
        oks, vals = [], []
        for e, z, txt in ((a, za, ta), (b, zb, tb)):
            _, dd, series = next(x for x in parts if x[0] is e)
            T = round(dd - F, 4)
            oks.append(z <= T + 1e-9)
            vals.append("⌀%s (≤ ⌀%s)" % (tl._g(z, 3), tl._g(T)))
        ok = all(oks)
        val = " and ".join(vals)
        rule = "floating %s: T = H − F per part (Ø%s − %s, Ø%s − %s)" % (
            size, tl._g(parts[0][1]), tl._g(F), tl._g(parts[1][1]), tl._g(F))
    else:
        e, dd, series = parts[0]
        T = round(dd - F, 4)
        ok = za + zb <= T + 1e-9
        val = "⌀%s + ⌀%s = ⌀%s (≤ ⌀%s)" % (tl._g(za, 3), tl._g(zb, 3), tl._g(za + zb, 3), tl._g(T))
        rule = "fixed %s in Ø%s%s: T₁ + T₂ = %s − %s" % (size, tl._g(dd), " %s" % series if series else "",
                                                       tl._g(dd), tl._g(F))
        tapped, tap_entry = (b, eb) if e is a else (a, ea)
        need = max((h.get("depth") or 0.0) for h in e.holes)
        if tap_entry is not None:
            if not tap_entry.get("projected"):
                notes.append("⚠ %s.%s has no Ⓟ: project the tapped holes' zone by the clearance part (%s mm)" % (
                    tapped.obj.Label, tap_entry["id"], tl._g(need, 3)))
            elif need and tap_entry["projected"] < need - 1e-6:
                notes.append("⚠ Ⓟ%s on %s.%s is shorter than the %s mm the screw passes through %s" % (
                    tl._g(tap_entry["projected"]), tapped.obj.Label, tap_entry["id"], tl._g(need, 3), e.obj.Label))
    if not ok:
        notes.append("✗ the zones need more than the screw clearance leaves: tighten them (lookup_standard "
                     "joint='%s', mount='%s') or use a larger clearance hole" % (size, mount))
    pairs, ua, ub = an.pattern_match(a.holes, b.holes)
    mx = max([p[2] for p in pairs] or [0.0])
    lim = _num(c, "max_offset")
    lim = 0.01 if lim is None else lim
    aligned = mx <= lim + 1e-9 and not ua and (not ub or bool(c.get("allow_unmatched")))
    if not aligned:
        ok = False
    align = "%d pairs aligned as modelled, max offset %s mm%s" % (len(pairs), an.fmt(mx, 4), "" if aligned else (
        " ✗ (≤ %s)" % an.fmt(lim, 3) if mx > lim + 1e-9 else "") + (
        " ✗ unmatched %d/%d" % (len(ua), len(ub)) if ua or (ub and not c.get("allow_unmatched")) else ""))
    detail = "; ".join([rule, ta, tb, align] + notes)
    return ok, val, detail


# ------------------------------------------------------------------ auto: the chain from the contacts

def _same_face(f, g):
    return (f.CenterOfMass - g.CenterOfMass).Length < 1e-6 and abs(f.Area - g.Area) < 1e-6


def face_ref(ctx, label, face, prefer_semantic=True):
    """The plainest reference that resolves to this planar face of a part: a datum, Part.face(±X), the floor of
    one of its holes, then Part.face(±X, at=…) and last contains=."""
    q, n = an._plane_of(face)
    nm = an._axis_name(n)
    if not re.match(r"^[+-][XYZ]$", nm):
        nm = "[%s]" % ", ".join(tl._g(v, 6) for v in (n.x, n.y, n.z))
    cands = ["%s.datum(%s)" % (label, k) for k in sorted(ctx.datums(label))]
    cands.append("%s.face(%s)" % (label, nm))
    if prefer_semantic:
        try:
            hs = an.detect_holes(an.global_shape(ctx.obj(label)))
        except Exception:  # noqa: BLE001
            hs = []
        for dd in sorted(set(x for h in hs for x in h["diameters"]), reverse=True):
            cands.append("%s.holes(d=%s).floor" % (label, tl._g(dd, 3)))
    cands.append("%s.face(%s, at=%s)" % (label, nm, tl._g(face.CenterOfMass.dot(n), 4)))
    for r in cands:
        try:
            e = an.resolve(ctx.doc, r)
        except (an.RefError, Exception):  # noqa: BLE001
            continue
        if e.kind == "face" and e.shape.Surface.__class__.__name__ == "Plane" and _same_face(e.shape, face):
            return r
    c = face.CenterOfMass
    return "%s.face(%s, contains=[%s])" % (label, nm, ", ".join(tl._g(v, 4) for v in (c.x, c.y, c.z)))


def _entry_between(ctx, label, fa, fb):
    """The id of a size entry of the part between these two faces, or None."""
    for (p, eid), r in sorted(ctx.records.items()):
        en = r["entry"]
        if p != label or en.get("type") != "size" or not en.get("between") or r["status"] == "error":
            continue
        try:
            x, y = (ctx.resolve(ref) for ref in en["between"])
        except tl.ToleranceError:
            continue
        if x.kind == y.kind == "face" and ((_same_face(x.shape, fa) and _same_face(y.shape, fb)) or
                                           (_same_face(x.shape, fb) and _same_face(y.shape, fa))):
            return eid
    return None


def propose(ctx, st):
    """auto: the shortest chain through the planar contacts along the direction from the first gap face to the
    second. Returns {"links": [normalized link], "chain": text} for one shortest chain, or {"ambiguous": [chain
    texts], "options": [[link json]]} when several are as short."""
    d = direction(st)
    g0 = end_of(ctx, st["gap"][0], d, gap=True)
    g1 = end_of(ctx, st["gap"][1], d, gap=True)
    for g in (g0, g1):
        if g["kind"] != "plane":
            raise tl.ToleranceError("auto follows planar contacts: the gap faces must be planar faces square to the "
                                    "direction (%s is not)" % g["ref"])
    adj = {}
    for c in contacts(ctx, d):
        adj.setdefault(c["a"], []).append((c["b"], c["coord"], c["fa"], c["fb"]))
        adj.setdefault(c["b"], []).append((c["a"], c["coord"], c["fb"], c["fa"]))
    start = {"coord": g0["coord"], "ref": g0["ref"], "face": g0["entity"].shape}
    goal = {"coord": g1["coord"], "ref": g1["ref"], "face": g1["entity"].shape}
    # every simple chain of touching parts (no part twice); a part entered and left in one plane (two parts on one
    # of its faces) adds no link
    found, todo, steps = [], [([], g0["part"], start)], 0
    while todo and steps < 20000:
        steps += 1
        hops, part, entry = todo.pop()
        if part == g1["part"]:
            found.append(hops + [(part, entry, goal)])
            continue
        seen = set([part] + [h[0] for h in hops])
        for other, coord, own, theirs in adj.get(part, []):
            if other not in seen:
                todo.append((hops + [(part, entry, {"coord": coord, "face": own})], other,
                             {"coord": coord, "face": theirs}))
    chains = {}
    for path in found:
        real = [h for h in path if abs(h[2]["coord"] - h[1]["coord"]) >= EPS]
        key = tuple((p, round(a["coord"], 4), round(b["coord"], 4)) for p, a, b in real)
        chains.setdefault(key, real)
    fewest = min([len(k) for k in chains] or [0])
    uniq = [chains[k] for k in sorted(chains) if len(k) == fewest and k]
    if not uniq:
        touch = sorted(set(o for o, _, _, _ in adj.get(g0["part"], [])))
        raise tl.ToleranceError("auto: no chain of parts touching along %s joins %s to %s (%s touches %s along it): "
                                "give the links" % (st["direction"], g0["part"], g1["part"], g0["part"],
                                                    ", ".join(touch) or "nothing"))
    chains, options = [], []
    for path in uniq:
        links, words = [], []
        for k, (part, a, b) in enumerate(path, 1):
            ra = a.get("ref") or face_ref(ctx, part, a["face"])
            rb = b.get("ref") or face_ref(ctx, part, b["face"])
            eid = _entry_between(ctx, part, a["face"], b["face"])
            if eid:
                raw = "%s.%s" % (part, eid)
                words.append(raw)
            else:
                raw = {"part": part, "from": ra, "to": rb}
                words.append("%s [%s → %s]" % (part, sch._selector(ra), sch._selector(rb)))
            links.append(raw)
        chains.append(" · ".join(words))
        options.append(links)
    if len(uniq) > 1:
        return {"ambiguous": chains, "options": options}
    return {"links": [tl.normalize_link(x, k, st["name"]) for k, x in enumerate(options[0], 1)], "chain": chains[0],
            "json": options[0]}


# ------------------------------------------------------------------ save

_DEC = json.JSONDecoder()
_WS = re.compile(r"[\s,]*")
_COLON = re.compile(r"\s*:\s*")


def _members(text, i):
    out, i = [], i + 1
    while True:
        i = _WS.match(text, i).end()
        if text[i] == "}":
            return out, i
        k0 = i
        key, i = _DEC.raw_decode(text, i)
        i = _COLON.match(text, i).end()
        _, j = _DEC.raw_decode(text, i)
        out.append((key, k0, i, j))
        i = j


def _items(text, i):
    out, i = [], i + 1
    while True:
        i = _WS.match(text, i).end()
        if text[i] == "]":
            return out, i
        _, j = _DEC.raw_decode(text, i)
        out.append((i, j))
        i = j


def _indent_before(text, i):
    line0 = text.rfind("\n", 0, i) + 1
    lead = text[line0:i]
    return "\n" + lead if not lead.strip() else " "


def _patch(text, i, old, new, edits):
    """Edits that turn the JSON value at text[i] (old) into new, keeping the text of what does not change."""
    _, end = _DEC.raw_decode(text, i)
    if isinstance(old, dict) and isinstance(new, dict) and text[i] == "{" and set(old) <= set(new):
        mem, close = _members(text, i)
        pos = {m[0]: m for m in mem}
        for k, v in new.items():
            if k in pos:
                if old[k] != v or type(old[k]) is not type(v):
                    _patch(text, pos[k][2], old[k], v, edits)
                continue
            item = json.dumps(k, ensure_ascii=False) + ": " + json.dumps(v, ensure_ascii=False)
            if not mem:
                edits.append((close, close, item))
            else:
                sep = text[mem[-2][3]:mem[-1][1]] if len(mem) > 1 else "," + _indent_before(text, mem[-1][1])
                edits.append((mem[-1][3], mem[-1][3], sep + item))
        return
    if isinstance(old, list) and isinstance(new, list) and text[i] == "[" and new[:len(old)] == old:
        its, close = _items(text, i)
        for v in new[len(old):]:
            item = json.dumps(v, ensure_ascii=False)
            if not its:
                edits.append((close, close, item))
            else:
                sep = text[its[-2][1]:its[-1][0]] if len(its) > 1 else "," + _indent_before(text, its[-1][0])
                edits.append((its[-1][1], its[-1][1], sep + item))
        return
    edits.append((i, end, json.dumps(new, ensure_ascii=False)))


def _patched(text, old, new):
    try:
        i = _WS.match(text, 0).end()
        edits = []
        _patch(text, i, old, new, edits)
        out = text
        for a, b, s in sorted(edits, reverse=True):
            out = out[:a] + s + out[b:]
        if json.loads(out) == new:
            return out
    except (ValueError, IndexError, KeyError):
        pass
    return json.dumps(new, indent=2, ensure_ascii=False) + "\n"


def save_stack(pdir, st):
    """Write a stack into tolerances.json "stacks": inline links with a tolerance become size entries of their
    parts (source "stack <name>") and are linked by name. The file's layout is kept; the previous version goes
    to .history/backups/. Returns (written, [moved entries]); nothing is written when nothing changes."""
    path = os.path.join(pdir, tl.SCHEME_FILE)
    text = open(path).read() if os.path.isfile(path) else ""
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise tl.ToleranceError("tolerances.json is not an object: fix it before saving a stack")
    want = json.loads(json.dumps(data))
    parts = want.setdefault("parts", {})
    links, moved = [], []
    for l in st["links"]:
        if l["kind"] != "inline" or not any(k in l for k in ("tol", "class", "limits")):
            links.append(l)
            continue
        eid = l["name"].rsplit(".", 1)[1]
        p = parts.setdefault(l["part"], {})
        ts = p.setdefault("tolerances", [])
        entry = {"id": eid, "type": "size", "between": [l["from"], l["to"]]}
        for k in ("tol", "class", "limits"):
            if k in l:
                entry[k] = l[k]
        entry["source"] = "stack %s" % st["name"]
        old = next((i for i, t in enumerate(ts) if isinstance(t, dict) and t.get("id") == eid), None)
        if old is not None:
            o = ts[old]
            if o.get("type") != "size" or sorted(o.get("between") or []) != sorted(entry["between"]):
                raise tl.ToleranceError("%s already has an entry %r that is not this link's size: give the inline link "
                                        "another id" % (l["part"], eid))
            ts[old] = dict({k: v for k, v in o.items() if k not in ("tol", "class", "limits")},
                           **{k: entry[k] for k in ("tol", "class", "limits") if k in entry})
        else:
            ts.append(entry)
        moved.append("%s %s" % (l["name"], entry.get("tol") or entry.get("class") or
                                "%s…%s" % tuple(entry["limits"])))
        links.append(dict({k: l[k] for k in tl.LINK_OPTIONS if k in l}, kind="entry", part=l["part"], id=eid,
                          name=l["name"]))
    stacks = want.setdefault("stacks", {})
    if not isinstance(stacks, dict):
        raise tl.ToleranceError("tolerances.json \"stacks\" is not an object: fix it before saving a stack")
    stacks[st["name"]] = tl.stack_json(dict(st, links=links))
    if want == data:
        return False, moved
    if os.path.isfile(path):
        bdir = os.path.join(pdir, ".history", "backups")
        os.makedirs(bdir, exist_ok=True)
        shutil.copyfile(path, os.path.join(bdir, "%s.%s.bak" % (tl.SCHEME_FILE, time.strftime("%Y%m%d-%H%M%S"))))
    new = _patched(text, data, want) if text.strip() else json.dumps(want, indent=2, ensure_ascii=False) + "\n"
    with open(path, "w") as fh:
        fh.write(new)
    return True, moved
