# SPDX-License-Identifier: Apache-2.0
"""
The tolerancing scheme in the build: tolerances.json resolved against a built document.

Each datum and entry's geometry reference resolves to a feature (a planar face, holes, bosses, a
cylinder; for a size `between`, two parallel faces), the ISO 286 fits model.py recorded (FcFit on
fc.holes, FcFits on fc.turned) join as implicit size entries, and every rule of
tolerancing.check_scheme runs on the result, plus the rules only the geometry can answer (the
reference resolves, lies on its part, the two faces of a size are parallel, a datum is a plane or
an axis, an entry agrees with the model's fit). Used by the build report, inspect(level="tolerances")
and check_manufacturing. FreeCAD side; the rules and the text live in tolerancing.py (stdlib).
"""
import difflib
import json
import math
import os
import re

import analysis as an
import fclib as fc
import manufacture as mf
import processes
import tolerancing as tl

FILE = tl.SCHEME_FILE
MARK = {"ok": "✓", "warn": "⚠", "error": "✗"}


def read(pdir):
    """The project's tolerances.json through tolerancing.load_scheme, or None when there is none."""
    p = os.path.join(pdir or "", FILE)
    if not pdir or not os.path.isfile(p):
        return None
    try:
        with open(p) as fh:
            raw = json.load(fh)
    except ValueError as e:
        return {"parts": {}, "stacks": {}, "errors": ["%s is not valid JSON: %s" % (FILE, e)]}
    return tl.load_scheme(raw)


def datum_refs(pdir):
    """{part label: {letter: reference}} for an.DATUMS (Part.datum(A))."""
    s = read(pdir)
    return {lb: dict(p["datums"]) for lb, p in ((s or {}).get("parts") or {}).items() if p.get("datums")}


# ------------------------------------------------------------------ features

def _g(v):
    return tl._g(v, 3)


def _id_num(d):
    return tl._g(d, 3).replace(".", "_")


def _kw(ref, key):
    m = re.search(r"[(,]\s*%s\s*=\s*(-?\d+(?:\.\d+)?)" % key, ref)
    return float(m.group(1)) if m else None


def _selector(ref):
    """'Housing.face(-Z)' → 'face(-Z)'."""
    m = re.match(r"^.*?\.((?:face|holes|bosses|datum|Face|Edge|Vertex)\b.*)$", ref)
    return m.group(1) if m else ref


def _axial_length(f, s):
    vals = [(v.Point - s.Center).dot(s.Axis) for v in f.Vertexes]
    try:
        vals += [(p - s.Center).dot(s.Axis) for p in f.discretize(12)]
    except Exception:  # noqa: BLE001
        pass
    return (max(vals) - min(vals)) if vals else None


def _at(p, n):
    """'at z −30' for a face square to an axis, else the centre."""
    name = an._axis_name(n)
    if len(name) == 2:
        k = name[1].lower()
        return "at %s %s" % (k, _g(getattr(p, k)).replace("-", "−"))
    return "centre (%s)" % an._pt(p)


def _face_feature(ent, ref):
    f = ent.shape
    s = f.Surface
    k = s.__class__.__name__
    sig = (ent.obj.Label, "face", k, tuple(round(x, 3) for x in f.CenterOfMass), round(f.Area, 2))
    if k == "Plane":
        u0, u1, v0, v1 = f.ParameterRange
        n = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        bb = f.BoundBox
        dims = sorted([bb.XLength, bb.YLength, bb.ZLength])
        return {"kind": "plane", "length": dims[-1], "count": 1, "point": f.CenterOfMass, "normal": n,
                "short": _selector(ref), "desc": "face %s %s × %s %s" % (
                    an._axis_name(n), _g(dims[-1]), _g(dims[-2]), _at(f.CenterOfMass, n))}, sig
    if k == "Cylinder":
        u0, u1, _, _ = f.ParameterRange
        full = (u1 - u0) >= 2 * math.pi - 1e-6
        if full:
            kind = "hole" if an._is_concave(f) else "boss"
            d = 2 * s.Radius
            return {"kind": kind, "size": d, "count": 1, "length": _axial_length(f, s),
                    "short": "Ø%s %s" % (_g(d), "bore" if kind == "hole" else "shaft"),
                    "desc": "Ø%s %s, axis %s at (%s)" % (_g(d), "bore" if kind == "hole" else "shaft",
                                                         an._axis_name(an._canon(s.Axis)), an._pt(an._axis_point(s)))}, sig
        return {"kind": "surface", "count": 1, "short": _selector(ref),
                "desc": "part of a cylinder r %s" % _g(s.Radius)}, sig
    if k in ("Cone", "Sphere", "Toroid"):
        return {"kind": "revolution", "count": 1, "short": _selector(ref), "desc": "%s face" % k.lower()}, sig
    return {"kind": "surface", "count": 1, "short": _selector(ref), "desc": "%s face" % k.lower()}, sig


def _hole_spec(o, h):
    """(spec as written, screw for the bolted-joint rule or None) of the Hole feature behind hole h."""
    f = an._feature_for(o, h) if o is not None and o.TypeId == "PartDesign::Body" else None
    spec = str(getattr(f["feature"], "FcSpec", "") or "") if f else ""
    screw = None
    if spec:
        try:
            sp = fc._parse_spec(spec)
        except fc.FcError:
            sp = None
        if sp and sp.get("kind") == "clearance":
            screw = {"size": sp["size"], "clearance": sp.get("fit") or "normal"}
    return spec, screw


def _holes_feature(ent, ref):
    hs = ent.feats()
    kind = "hole" if ent.kind == "holes" else "boss"
    want = _kw(ref, "d")
    smallest = sorted(set(round(h["diameters"][0], 3) for h in hs))
    size = want if want is not None else (smallest[0] if len(smallest) == 1 else None)
    lengths = [h.get("depth") if kind == "hole" else h.get("length") for h in hs]
    spec, screw = _hole_spec(ent.obj, hs[0]) if kind == "hole" else ("", None)
    n = len(hs)
    noun = ("holes" if n > 1 else "hole") if kind == "hole" else ("bosses" if n > 1 else "shaft")
    what = spec if spec and not spec.startswith(("Ø", "d")) else ("Ø%s" % _g(size) if size is not None else "")
    short = ("%d× " % n if n > 1 else "") + ("%s %s" % (what, noun)).strip()
    if n == 1 and kind == "hole" and not spec.startswith("M"):
        short = "Ø%s bore" % _g(size) if size is not None else "bore"
    sig = (ent.obj.Label, ent.kind, tuple(sorted(x for h in hs for x in h["faces"])))
    return {"kind": kind, "size": size, "count": n, "length": max([x for x in lengths if x] or [0]) or None,
            "screw": screw, "spec": spec, "short": short,
            "desc": short + (", axis %s" % hs[0]["axis_name"] if n == 1 else "")}, sig


def feature_of(ent, ref):
    """(feature dict for tolerancing's rules, signature) of a resolved entity, or ToleranceError."""
    if ent.kind == "face":
        return _face_feature(ent, ref)
    if ent.kind in ("holes", "bosses"):
        return _holes_feature(ent, ref)
    if ent.kind == "object":
        return {"kind": "surface", "count": 1, "short": "the whole part", "desc": "the whole part"}, \
            (ent.obj.Label, "object")
    raise tl.ToleranceError("%s is %s: a tolerance applies to a part's faces, holes or bosses" % (
        ref, {"edge": "an edge", "vertex": "a vertex", "frame": "a frame", "point": "a point", "plane": "a plane",
              "axis": "an axis"}.get(ent.kind, ent.kind)))


def _resolve(doc, ref, part):
    """(feature, signature) of a reference that must lie on part, or ToleranceError with the reason."""
    try:
        ent = an.resolve(doc, ref)
    except an.RefError as e:
        raise tl.ToleranceError(str(e))
    o = getattr(ent, "obj", None)
    if o is None:
        raise tl.ToleranceError("%s is not a feature of a part: use Part.face(…), Part.holes(…), Part.bosses(…)"
                                % ref)
    if o.Label != part:
        raise tl.ToleranceError("%s is on %s, not %s: put the entry under parts.%s" % (ref, o.Label, part, o.Label))
    feat, sig = feature_of(ent, ref)
    feat["ref"] = ref
    return feat, sig


def _between(doc, refs, part):
    """The feature of a size between two parallel planar faces: {kind: width (opposed: a slot or tab) |
    step (facing the same way), internal, distance}."""
    fa, sa = _resolve(doc, refs[0], part)
    fb, sb = _resolve(doc, refs[1], part)
    for f, r in ((fa, refs[0]), (fb, refs[1])):
        if f["kind"] != "plane":
            raise tl.ToleranceError("%s is %s: a size between two references needs two planar faces" % (
                r, tl._kind_words(f["kind"])))
    if sa == sb:
        raise tl.ToleranceError("both references are the same face (%s)" % fa["desc"])
    na, nb = fa["normal"], fb["normal"]
    if abs(na.dot(nb)) < 1 - 1e-6:
        ang = math.degrees(math.acos(max(-1.0, min(1.0, abs(na.dot(nb))))))
        raise tl.ToleranceError("the faces are %s° apart, not parallel: a size lies between two parallel faces (an "
                                "angle takes angularity)" % _g(ang))
    gap = fb["point"] - fa["point"]
    dist = abs(gap.dot(na))
    if dist < 1e-6:
        raise tl.ToleranceError("the two faces are coplanar: there is no distance between them")
    opposed = na.dot(nb) < 0
    return {"kind": "width" if opposed else "step", "internal": (gap.dot(na) > 0) if opposed else None,
            "size": dist, "count": 1, "ref": " ↔ ".join(refs), "short": "%s ↔ %s" % (
                _selector(refs[0]), _selector(refs[1])),
            "desc": "%s ↔ %s, %s apart" % (_selector(refs[0]), _selector(refs[1]), _g(dist))}


def implicit_fits(o):
    """The ISO 286 fits model.py recorded on part o, as size entries: FcFit on fc.holes Hole features,
    FcFits (by diameter) on fc.turned bodies. [entry]."""
    out, seen = [], set()
    label = o.Label
    for h in getattr(o, "Group", None) or []:
        if h.TypeId != "PartDesign::Hole" or not getattr(h, "FcFit", ""):
            continue
        d = float(h.Diameter.Value)
        if (round(d, 3), "hole") in seen:
            continue
        seen.add((round(d, 3), "hole"))
        out.append({"id": "fit-%s" % _id_num(d), "type": "size", "feature": "%s.holes(d=%s)" % (label, _g(d)),
                    "class": str(h.FcFit), "envelope": True, "implicit": True,
                    "origin": "%s '%s'" % (h.Label, getattr(h, "FcSpec", "") or h.FcFit)})
    if "FcFits" in getattr(o, "PropertiesList", []):
        try:
            fits = json.loads(o.FcFits or "{}")
        except ValueError:
            fits = {}
        for key, cls in sorted(fits.items(), key=lambda kv: float(kv[0])):
            d = float(key)
            if (round(d, 3), "boss") in seen:
                continue
            seen.add((round(d, 3), "boss"))
            out.append({"id": "fit-%s" % _id_num(d), "type": "size", "feature": "%s.bosses(d=%s)" % (label, _g(d)),
                        "class": str(cls), "envelope": True, "implicit": True,
                        "origin": "fc.turned step Ø%s %s" % (_g(d), cls)})
    for e in out:
        e["source"] = "fit from model.py (%s)" % e["origin"]
    return out


# ------------------------------------------------------------------ resolution

def _status(findings):
    lv = [f["level"] for f in findings]
    return "error" if "error" in lv else ("warn" if "warn" in lv else "ok")


def _process(project, label):
    cfg = (project.get("parts") or {}).get(label) or {}
    return mf.norm_process(cfg.get("process") or project.get("process") or processes.DEFAULT)


def resolve(doc, project, scheme):
    """Resolve a read() scheme against a built document. Returns {"errors": [text], "parts": [part]}; a
    part: {label, role, process, general, general_ra, datums: {letter: feature}, records: [{entry, feature,
    nominal, findings, status}], problems: [finding], counts: {ok, warn, error}}."""
    project = project or {}
    out = {"errors": list((scheme or {}).get("errors") or []), "parts": []}
    if not scheme:
        return out
    labels = [o.Label for o in an.results(doc)]
    for label, p in (scheme.get("parts") or {}).items():
        part = {"label": label, "role": None, "process": None, "general": None, "general_ra": None, "datums": {},
                "records": [], "problems": list(p.get("problems") or []), "counts": {}}
        out["parts"].append(part)
        try:
            o = an.find(doc, label)
        except an.RefError:
            near = difflib.get_close_matches(label, labels, 1)
            part["problems"].append(tl._finding("error", "part", "no part %s in the build%s (parts: %s)" % (
                label, " — did you mean %s?" % near[0] if near else "", ", ".join(labels) or "none")))
            for e in p.get("entries") or []:
                part["records"].append({"entry": e, "feature": {}, "nominal": None, "status": "error",
                                        "findings": [tl._finding("error", "part", "its part is not in the build")]})
            _count(part)
            continue
        part["role"] = an.role(o)
        part["process"] = _process(project, label)
        try:
            part["general"], part["general_ra"] = tl.general_spec(project, label, part["process"])
        except tl.ToleranceError as e:
            part["general"] = tl.general_spec({"drawing": dict(project.get("drawing") or {}, general_surface=None)},
                                              None, part["process"])[0]
            part["problems"].append(tl._finding("error", "general-surface", str(e)))
        reps = {}                                    # signature → the reference the rules see for that feature

        def rep(sig, ref):
            return reps.setdefault(sig, ref)
        for letter, ref in sorted((p.get("datums") or {}).items()):
            try:
                feat, sig = _resolve(doc, ref, label)
            except tl.ToleranceError as e:
                part["problems"].append(tl._finding("error", "datum-ref", "datum %s: %s" % (letter, e)))
                continue
            if feat["kind"] not in ("plane", "hole", "boss"):
                part["problems"].append(tl._finding("error", "datum-kind", "datum %s (%s) is %s: a datum feature is a "
                                                    "planar face (a datum plane) or a hole or shaft (a datum axis)" % (
                                                        letter, ref, tl._kind_words(feat["kind"]))))
                continue
            feat["ref"] = rep(sig, ref)
            feat["sig"] = sig
            part["datums"][letter] = feat
        if part["role"] == "ref" and part["datums"]:
            part["problems"].append(tl._finding("warn", "bought-out", "%s is a bought-out part (fc.ref_part): its "
                                                "datums are not drawn or inspected; stacks use its size tolerances" % label))
        recs = []
        for b in p.get("bad") or []:
            recs.append({"entry": {"id": b["id"], "type": "?"}, "feature": {}, "nominal": None,
                         "findings": [tl._finding("error", "entry", b["text"])], "sig": None})
        for e in p.get("entries") or []:
            r = {"entry": e, "feature": {}, "nominal": None, "findings": [], "sig": None}
            recs.append(r)
            try:
                if e.get("between"):
                    r["feature"] = _between(doc, e["between"], label)
                    r["nominal"] = r["feature"]["size"]
                    if e.get("class") and r["feature"]["kind"] == "step":
                        r["findings"].append(tl._finding("error", "class-step", "an ISO 286 class needs a feature of "
                                                         "size; these faces face the same way (a step): give tol "
                                                         "instead, e.g. \"±0.05\""))
                else:
                    r["feature"], r["sig"] = _resolve(doc, e["feature"], label)
                    r["feature"]["ref"] = rep(r["sig"], e["feature"])
                    if r["feature"]["kind"] in ("plane", "surface", "revolution"):
                        r["feature"]["short"] = _selector(r["feature"]["ref"])    # the face, not datum(A)
                    if e["type"] == "size":
                        r["nominal"] = r["feature"].get("size")
            except tl.ToleranceError as ex:
                r["findings"].append(tl._finding("error", "ref", str(ex)))
                r["failed"] = True
            if part["role"] == "ref" and e["type"] != "size":
                r["findings"].append(tl._finding("error", "bought-out", "%s is a bought-out part (fc.ref_part): give it "
                                                 "size tolerances from its datasheet for stacks; geometric tolerances "
                                                 "and surfaces belong to the parts you make" % label))
        if part["role"] != "ref":
            used = set(r["entry"]["id"] for r in recs)
            for fe in implicit_fits(o):
                try:
                    feat, sig = _resolve(doc, fe["feature"], label)
                except tl.ToleranceError as ex:
                    part["problems"].append(tl._finding("warn", "fit-model", "the %s fit model.py records on Ø%s is "
                                                        "not found as a feature: %s" % (fe["class"], _g(_kw(
                                                            fe["feature"], "d") or 0), ex)))
                    continue
                same = [r for r in recs if r.get("sig") == sig and r["entry"]["type"] == "size"]
                if same:
                    for r in same:
                        c = r["entry"].get("class")
                        if c != fe["class"]:
                            r["findings"].append(tl._finding("error", "fit-model", (
                                "the model makes this %s %s (%s); this entry says %s: change one so the drawing and "
                                "the analysis agree" % (feat["short"], fe["class"], fe["origin"], c)) if c else (
                                "the model already tolerances %s with its %s fit (%s): drop this entry, or write "
                                "\"class\": \"%s\" in it" % (feat["short"], fe["class"], fe["origin"], fe["class"]))))
                    continue
                if fe["id"] in used:
                    fe = dict(fe, id=fe["id"] + "-model")
                used.add(fe["id"])
                feat["ref"] = rep(sig, fe["feature"])
                recs.append({"entry": fe, "feature": feat, "nominal": feat.get("size"), "findings": [], "sig": sig})
        # the rules: references the rules see are one per feature, so a face named two ways is one feature
        ok_recs = [r for r in recs if r["entry"].get("type") != "?" and not r.get("failed")]
        entries = [dict(r["entry"], feature=r["feature"]["ref"]) if r["entry"].get("feature") else r["entry"]
                   for r in ok_recs]
        feats = {r["entry"]["id"]: r["feature"] for r in ok_recs}
        res = tl.check_scheme(entries, feats, part["datums"], part=label)
        part["problems"] += res.pop("_part", [])
        claimed = set()
        for r in ok_recs:
            eid = r["entry"]["id"]
            if eid in res and eid not in claimed:       # a duplicate id's findings go to its first entry
                r["findings"] += res[eid]
                claimed.add(eid)
        for r in recs:
            r["status"] = _status(r["findings"])
            r.pop("sig", None)
            r.pop("failed", None)
        part["records"] = recs
        _count(part)
    return out


def _count(part):
    c = {"ok": 0, "warn": 0, "error": 0}
    for r in part["records"]:
        c[r["status"]] += 1
    part["counts"] = c


def problems(res):
    """Number of errors: file, part and entry level, and stacks that do not resolve or close (stackup.summaries,
    set by the build)."""
    return len(res["errors"]) + sum(sum(1 for f in p["problems"] if f["level"] == "error") + p["counts"]["error"]
                                    for p in res["parts"]) + sum(1 for s in res.get("stacks") or [] if not s["ok"])


# ------------------------------------------------------------------ text

def _text(r, datums):
    e = r["entry"]
    if e.get("type") == "?":
        return "(not read)"
    try:
        return tl.entry_text(e, r["feature"] or None, datums, r["nominal"])
    except (tl.ToleranceError, ValueError, KeyError):
        return e["type"]


def _counts_text(c):
    bits = ["%d %s" % (c[k], MARK[k]) for k in ("ok", "warn", "error") if c.get(k)]
    return " · ".join(bits) or "no entries"


def _datums_text(part, long=False):
    if part["role"] == "ref" and not (long and part["datums"]):
        return "bought-out"
    if not part["datums"]:
        return "no datums"
    return "datums " + " · ".join("%s %s" % (k, f["desc"] if long else f["short"])
                                  for k, f in sorted(part["datums"].items()))


def report_lines(res):
    """The build report's section: one line per part, then every problem."""
    gens = set((p["general"], p["general_ra"]) for p in res["parts"] if p["general"] and p["role"] != "ref")
    head = "tolerances  (%s" % FILE
    if len(gens) == 1:
        g, ra = gens.pop()
        head += " · general %s%s" % (g, " · Ra %s" % _g(ra) if ra else "")
    lines = [head + ")"]
    lines += ["  ✗ %s" % e for e in res["errors"]]
    w = max([len(p["label"]) for p in res["parts"]] + [6])
    for p in res["parts"]:
        dt = _datums_text(p)
        lines.append("  %-*s  %-44s %s" % (w, p["label"], dt, _counts_text(p["counts"])))
        for f in p["problems"]:
            lines.append("    %s %s" % (MARK["error" if f["level"] == "error" else "warn"], f["text"]))
        for r in p["records"]:
            for f in r["findings"]:
                lines.append("    %s %-10s %-22s %s" % (MARK["error" if f["level"] == "error" else "warn"],
                                                       r["entry"]["id"], _text(r, p["datums"]), f["text"]))
    lines += ["  " + s["line"] for s in res.get("stacks") or []]
    return lines


def inspect_lines(res):
    """inspect(level="tolerances"): every datum and entry resolved, with its feature and source."""
    lines = ["TOLERANCES  %s" % FILE]
    lines += ["  ✗ %s" % e for e in res["errors"]]
    if not res["parts"]:
        lines.append("  no parts in %s" % FILE)
    for p in res["parts"]:
        gen = ""
        if p["general"] and p["role"] != "ref":
            gen = "  general %s%s" % (p["general"], " · Ra %s" % _g(p["general_ra"]) if p["general_ra"] else "")
        lines.append("%s  %s%s  %s" % (p["label"], "bought-out" if p["role"] == "ref" else p["process"] or "", gen,
                                        _counts_text(p["counts"])))
        if p["role"] != "ref" or p["datums"]:
            lines.append("  %s" % _datums_text(p, long=True))
        for f in p["problems"]:
            lines.append("  %s %s (%s)" % (MARK["error" if f["level"] == "error" else "warn"], f["text"], f["rule"]))
        for r in p["records"]:
            e = r["entry"]
            src = e.get("source") or ""
            lines.append("  %s %-12s %-28s %-34s %s" % (MARK[r["status"]], e["id"], _text(r, p["datums"]),
                                                       (r["feature"] or {}).get("desc", ""), src))
            for f in r["findings"]:
                lines.append("      %s %s (%s)" % (MARK["error" if f["level"] == "error" else "warn"], f["text"],
                                                  f["rule"]))
    if res.get("stacks"):
        lines.append("STACKS  (stackup(stack=…) reports one in full)")
        lines += ["  " + s["line"] for s in res["stacks"]]
    return lines


def summary(res):
    """JSON-safe record for report.json (the release and later tools read it)."""
    parts = {}
    for p in res["parts"]:
        parts[p["label"]] = {
            "role": p["role"], "process": p["process"], "general": p["general"], "general_ra": p["general_ra"],
            "counts": p["counts"], "problems": p["problems"],
            "datums": {k: {"ref": f["ref"], "kind": f["kind"], "desc": f["desc"]} for k, f in p["datums"].items()},
            "entries": [{"id": r["entry"]["id"], "type": r["entry"].get("type"), "text": _text(r, p["datums"]),
                         "feature": (r["feature"] or {}).get("desc"), "nominal": r["nominal"],
                         "source": r["entry"].get("source", ""), "implicit": bool(r["entry"].get("implicit")),
                         "status": r["status"], "findings": r["findings"]} for r in p["records"]]}
    out = {"file": FILE, "errors": res["errors"], "problems": problems(res), "parts": parts}
    if res.get("stacks"):
        out["stacks"] = res["stacks"]
    return out


def dfm_findings(res, label, process, project=None):
    """check_manufacturing's tolerance capability findings for one part (tolerancing.capability_findings)."""
    for p in (res or {}).get("parts") or []:
        if p["label"] != label or p["role"] == "ref" or not p["general"]:
            continue
        items = [{"entry": r["entry"], "feature": r["feature"], "nominal": r["nominal"], "datums": p["datums"],
                  "where": (r["feature"] or {}).get("short") or "the part"}
                 for r in p["records"] if r["status"] != "error" and r["entry"].get("type") != "?"]
        table = ((project or {}).get("dfm") or {}).get("capability")
        gen, ra = p["general"], p["general_ra"]
        if process != p["process"]:
            try:
                gen, ra = tl.general_spec(project, label, process)
            except tl.ToleranceError:
                pass
        return tl.capability_findings(items, process, table, gen, ra)
    return []
