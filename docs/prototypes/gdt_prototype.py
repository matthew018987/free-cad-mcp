#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
M6.0 spike (docs/tolerancing-plan.md §8): how FreeCAD 1.1 TechDraw can carry
GD&T, surface texture symbols and inspection balloons.

Run it on the Mac; it starts FreeCAD's GUI in the background with a private
user.cfg, exactly like the drawing worker, so your FreeCAD settings are never
touched (about 10 s):

    /Applications/FreeCAD.app/Contents/Resources/bin/python docs/prototypes/gdt_prototype.py [out_dir]

(any Python 3 works as the launcher; out_dir defaults to ./gdt_spike_out).
It prints a summary and writes into out_dir:

  findings.json        every measurement: send it back
  spike.pdf            the test sheet as a shop would get it: look at it
  spike.svg/.png/.dxf  the other exports
  crop_*.png           zoomed crops, a red cross where each symbol should touch
  spike.FCStd          the drawing, saved and reopened once
  reopened.pdf/.svg    the reopened drawing exported again
  schema.svg           the sheet once more under a unit schema that keeps mm (E2b)
  moved.svg            the sheet with Front2 moved 10 mm right (E3c)
  timing.pdf           the timing sheet (E8)
  frame.svg, datum.svg, surface.svg, position.svg (+ _whole)   the symbols on their own

Experiments
  E1  TechDraw object types: is there a native frame or datum object?
  E2  a basic dimension (TheoreticalExact) and the tolerance properties;
      E2b: the same sheet under a unit schema that keeps mm
  E3  DrawViewSymbol with the frame, datum and surface SVGs of server/
      tolerancing.py: where X/Y put a symbol (hypothesis H1: its centre;
      H2: its top-left corner), at what scale, what survives each export.
      Symbol text is exported as glyph outlines, so each symbol is found by
      its own path data in the exported SVG. The "_whole" copies (on a
      second pair of views) test padding the SVG so FreeCAD 1.1 draws it 1:1;
      E3c: a symbol whose Owner is a view, and whether it follows that view
  E4  DrawViewBalloon from Python: OriginX/Y and X/Y conventions, shapes
  E5  DrawLeaderLine + DrawRichAnno (the fallback for frames)
  E6  osifont coverage of the GD&T characters (the font file itself, and
      with Qt's fallback fonts)
  E7  save and reopen, exported again and measured again
  E8  time per object: 20 balloons and 20 symbols on a sheet of their own
  E9  FreeCAD's own surface finish command: which object does it make?
"""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SERVER = os.path.join(ROOT, "server")
PAGE = (420.0, 297.0)              # A3 landscape
SCALE = 0.5                        # not 1:1, so view units and paper mm differ
TOKENS = {"frame": "0.137", "frame_K": "K", "datum": "W", "surface": "Ra 6.3", "basic": "100",
          "toleranced": "60", "balloon41": "41", "balloon42": "42", "balloon43": "43", "balloon44": "44",
          "balloon45": "45"}


# ======================================================================== launcher (any Python 3)

def find_gui():
    env = (os.environ.get("FREECAD_APP") or "").strip().rstrip("/")
    cands = []
    if env:
        cands.append(env)
    for d in ("/Applications", os.path.expanduser("~/Applications")):
        main = os.path.join(d, "FreeCAD.app")
        if os.path.isdir(main):
            cands.append(main)
        try:
            cands += sorted((os.path.join(d, n) for n in os.listdir(d) if n.startswith("FreeCAD") and
                             n.endswith(".app") and os.path.join(d, n) != main), reverse=True)
        except OSError:
            pass
    for c in cands:
        m = re.match(r"^(.*?\.app)(/|$)", c)
        if m:
            g = os.path.join(m.group(1), "Contents", "Resources", "bin", "freecad")
            if os.path.isfile(g):
                return g
        elif os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return shutil.which("freecad") or shutil.which("FreeCAD")


USER_CFG = """<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<FCParameters>
  <FCParamGroup Name="Root">
    <FCParamGroup Name="BaseApp">
      <FCParamGroup Name="Preferences">
        <FCParamGroup Name="General">
          <FCBool Name="ShowSplasher" Value="0"/>
        </FCParamGroup>
      </FCParamGroup>
    </FCParamGroup>
  </FCParamGroup>
</FCParameters>
"""


def launch(out):
    gui = find_gui()
    if not gui:
        sys.exit("FreeCAD's GUI binary not found: install FreeCAD 1.x in /Applications or set FREECAD_APP")
    os.makedirs(out, exist_ok=True)
    run = tempfile.mkdtemp(prefix="gdt-spike-")
    try:
        cfg = os.path.join(run, "user.cfg")
        with open(cfg, "w") as fh:
            fh.write(USER_CFG)
        env = dict(os.environ)
        for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "FCMCP_REQ", "FCMCP_RESP"):
            env.pop(k, None)
        env.update(FCMCP_SPIKE_OUT=os.path.abspath(out), FCMCP_SERVER_DIR=SERVER,
                   FREECAD_USER_DATA=os.path.join(run, "user_data"))
        os.makedirs(env["FREECAD_USER_DATA"])
        if sys.platform == "darwin":
            env["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"      # no Dock icon, no focus taken
        cmd = [gui, "-u", cfg, os.path.abspath(__file__)]
        if shutil.which("perl"):
            cmd = ["perl", "-e", "alarm 300; exec @ARGV"] + cmd
        lock = os.path.join(os.path.expanduser("~"), ".cache", "freecad-mcp", "gui", "gui.lock")
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        if os.path.isfile(os.path.join(out, "findings.json")):
            os.remove(os.path.join(out, "findings.json"))
        print("running %s (the server's GUI lock keeps drawing workers out of the way)…" % gui)
        t0 = time.time()
        with open(lock, "a") as lk:
            try:
                import fcntl
                fcntl.flock(lk, fcntl.LOCK_EX)
            except ImportError:
                pass
            r = subprocess.run(cmd, env=env, cwd=run, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        with open(os.path.join(out, "freecad.log"), "wb") as fh:
            fh.write(r.stdout)
        print("FreeCAD exited %s after %.1f s" % (r.returncode, time.time() - t0))
    finally:
        shutil.rmtree(run, ignore_errors=True)
    path = os.path.join(out, "findings.json")
    if not os.path.isfile(path):
        sys.exit("no findings.json: see %s" % os.path.join(out, "freecad.log"))
    with open(path, encoding="utf-8") as fh:
        summary(json.load(fh), out)


def summary(F, out):
    ex = F.get("experiments", {})
    print("\nFreeCAD %s" % ".".join(F.get("freecad", [])[:3]))
    e1 = ex.get("E1_types") or {}
    print("E1 TechDraw types: %d; GD&T-like: %s" % (len(e1.get("techdraw", [])), ", ".join(e1.get("gdt_like", []))
                                                   or "none"))
    e2 = ex.get("E2_dimensions") or {}
    print("E2 TheoreticalExact property: %s; basic dimension value %s" % (e2.get("has_theoretical_exact"),
                                                                          e2.get("basic_value")))
    an = ex.get("analysis") or {}
    print("E2 tolerance texts in the SVG: %s" % an.get("dimension_texts"))
    e2b = ex.get("E2b_unit_schema") or {}
    print("E2b under schema %s: %s" % (e2b.get("set"), e2b.get("dimension_texts")))
    for name, s in sorted((an.get("symbols") or {}).items()):
        print("E3 %-14s found: %-5s centre off %s mm · anchor off %s mm · H2 off %s mm · scale %s (model %s)" % (
            name, s.get("found"), s.get("centre_error"), s.get("anchor_error"), s.get("h2_error"), s.get("scale"),
            s.get("predicted_scale")))
    print("E3 verdict: %s; symbol text exported as text: %s" % (an.get("symbol_verdict", "-"),
                                                               an.get("symbol_text_as_text")))
    print("E3 LegacyScaling: %s" % (ex.get("E3_symbols") or {}).get("legacy_scaling"))
    print("E3c Owner = a view: X/Y read as %s; after moving the view: %s" % (
        ((an.get("symbols") or {}).get("owner") or {}).get("alt_errors"),
        (ex.get("E3c_owner_move") or {}).get("symbol_moved_by")))
    for name, b in sorted((an.get("balloons") or {}).items()):
        print("E4 %s bubble %s: %s · arrow tip: %s %s" % (name, b.get("bubble_centre"), b.get("best_xy"),
                                                         b.get("best_origin"), b.get("origin_errors")))
    e4 = ex.get("E4_balloons") or {}
    print("E4 BubbleShape %s · EndType %s" % (e4.get("bubble_shapes"), e4.get("end_types")))
    e5 = ex.get("E5_leader_richanno") or {}
    print("E5 leader + rich annotation made: %s; leader in the SVG: %s" % (bool(e5.get("made")), an.get("leader")))
    e6 = ex.get("E6_fonts") or {}
    print("E6 osifont file %s: GD&T glyphs present: %s; missing: %s; with Qt's fallback fonts: %s" % (
        e6.get("family"), "".join(e6.get("present") or []), "".join(e6.get("missing") or []) or "none",
        "".join(e6.get("with_qt_fallback") or [])))
    e7 = ex.get("E7_reopen") or {}
    print("E7 after reopening: %s; moved in the new export (mm): %s" % (e7.get("summary"),
                                                                       e7.get("reexport_moved_mm")))
    e8 = ex.get("E8_timing") or {}
    print("E8 timing: %s" % {k: v for k, v in e8.items() if k != "files"})
    e9 = ex.get("E9_surface_command") or {}
    print("E9 FreeCAD's surface finish command made: %s (accepted by %s)" % (
        [(m.get("name"), m.get("type")) for m in e9.get("made") or []], e9.get("accepted_by")))
    dx = an.get("dxf") or {}
    print("DXF entities %s; texts %s" % (dx.get("entities"), dx.get("texts")))
    if F.get("errors"):
        print("\nERRORS in: %s (details in findings.json)" % ", ".join(sorted(F["errors"])))
    print("\nLook at %s and the crop_*.png files (the red cross is where each symbol should touch); "
          "send back findings.json." % os.path.join(out, "spike.pdf"))


# ======================================================================== inside FreeCAD's GUI

def save_findings(F, out):
    F["seconds"] = round(time.time() - F["started"], 2)
    with open(os.path.join(out, "findings.json"), "w", encoding="utf-8") as fh:
        json.dump(F, fh, indent=1, default=str, ensure_ascii=False)


def inside():
    out = os.environ["FCMCP_SPIKE_OUT"]
    F = {"started": time.time(), "experiments": {}, "errors": {}, "timings": {}, "files": {}}
    try:
        body(F, out, os.environ.get("FCMCP_SERVER_DIR") or SERVER)
    except Exception:  # noqa: BLE001
        F["errors"]["fatal"] = traceback.format_exc()[-4000:]
    finally:
        save_findings(F, out)
        sys.stdout.flush()
        os._exit(0)


def settings_groups(server):
    """The drawing worker's SETTINGS_GROUPS, read from its source (one list for both)."""
    with open(os.path.join(server, "drawing_worker.py")) as fh:
        src = fh.read()
    m = re.search(r"^SETTINGS_GROUPS = (.*?)\n\n", src, re.S | re.M)
    ns = {}
    exec("SETTINGS_GROUPS = " + m.group(1), ns)      # our own source: a list built from literals
    return ns["SETTINGS_GROUPS"]


def body(F, out, server):
    sys.path.insert(0, server)
    import FreeCAD as App
    import FreeCADGui as Gui
    import Part
    from PySide6 import QtCore, QtGui, QtSvg, QtWidgets
    import tolerancing as tol
    V = App.Vector
    F["freecad"] = list(App.Version()[:4])

    def pump(n=5, dt=0.02):
        for _ in range(n):
            QtWidgets.QApplication.processEvents()
            time.sleep(dt)

    def val(q):
        return float(getattr(q, "Value", q))

    def step(name, fn):
        t0 = time.time()
        try:
            F["experiments"][name] = fn()
        except Exception:  # noqa: BLE001
            F["errors"][name] = traceback.format_exc()[-3000:]
        F["timings"][name] = round(time.time() - t0, 3)
        save_findings(F, out)               # a hang in a later step still leaves what was measured

    def close_modal():
        """A modal message box (e.g. from a GUI command) would block this hidden GUI until the launcher's alarm."""
        w = QtWidgets.QApplication.activeModalWidget()
        if w is not None:
            F["errors"].setdefault("modal", []).append("%s: %s" % (w.windowTitle(), getattr(w, "text", str)()))
            w.reject() if hasattr(w, "reject") else w.close()
    guard = QtCore.QTimer()
    guard.timeout.connect(close_modal)
    guard.start(500)

    for g in settings_groups(server):           # before any view computes (the drawing worker's crash fix)
        App.ParamGet("User parameter:BaseApp/Preferences/" + g)
    dims = App.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/Dimensions")
    dims.SetInt("StandardAndStyle", 1)
    dims.SetBool("ShowUnits", False)
    dims.SetFloat("FontSize", 3.5)
    App.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/General").SetInt("ProjectionAngle", 1)
    mw = Gui.getMainWindow()
    if mw is not None:
        mw.setWindowOpacity(0.0)

    doc = App.newDocument("GdtSpike")

    def e1():
        import TechDraw  # noqa: F401 — the GUI starts without the module: its types register on import
        types = sorted(t for t in doc.supportedTypes() if t.startswith("TechDraw::"))
        like = [t for t in types if re.search(r"(?i)datum|gdt|toleran|feature|frame|symbol|balloon|leader|rich|"
                                             r"weld|tile|surface", t)]
        return {"techdraw": types, "gdt_like": like}
    step("E1_types", e1)

    # a 100 × 60 × 10 plate: Ø22 bore at (50, 30), 4 × Ø5.5 at 10 mm from the edges
    shape = Part.makeBox(100, 60, 10)
    for x, y, d in [(50, 30, 22)] + [(x, y, 5.5) for x in (10, 90) for y in (10, 50)]:
        shape = shape.cut(Part.makeCylinder(d / 2.0, 12, V(x, y, -1)))
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = shape

    page = doc.addObject("TechDraw::DrawPage", "Spike_Sheet")
    page_name = page.Name                       # E7 closes this document: its objects go with it
    tpl = doc.addObject("TechDraw::DrawSVGTemplate", "Spike_Template")
    template = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                            "A3_Landscape_ISO5457_minimal.svg")
    tpl.Template = template
    page.Template = tpl

    def add_view(name, direction, x, y):
        v = doc.addObject("TechDraw::DrawViewPart", "View_" + name)
        v.Label = name
        page.addView(v)
        v.Source = [plate]
        v.Direction = direction
        v.XDirection = V(1, 0, 0)
        v.ScaleType = "Custom"
        v.Scale = SCALE
        v.X, v.Y = x, y
        return v
    top = add_view("Top", V(0, 0, 1), 140, 200)
    front = add_view("Front", V(0, -1, 0), 140, 110)
    top2 = add_view("Top2", V(0, 0, 1), 300, 200)           # E3b: the padded symbols
    front2 = add_view("Front2", V(0, -1, 0), 300, 110)
    views = (top, front, top2, front2)
    doc.recompute()
    t0 = time.time()
    while time.time() - t0 < 90 and not all(v.getVisibleEdges() for v in views):
        pump(3)
    pump(5)
    F["experiments"]["views"] = {"computed": all(v.getVisibleEdges() for v in views),
                                 "seconds": round(time.time() - t0, 2)}

    def vertices(view):
        out_ = []
        for i in range(2000):
            try:
                x = view.getVertexByIndex(i)
            except Exception:  # noqa: BLE001
                break
            if x is None:
                break
            out_.append((x.Point.x, x.Point.y))
        return out_

    def view_map(view):
        """Model point → view coordinates (model units about the projected geometric centre), the way the
        drawing worker's view_map confirms it against the view's own vertices."""
        geom = vertices(view)
        pts = [v.Point for v in shape.Vertexes]
        c = view.getGeometricCenter()
        best = (-1, None, None)
        for inv in (False, True):
            o = view.projectPoint(c, inv)

            def f(p, inv=inv, o=o):
                q = view.projectPoint(p, inv)
                return q.x - o.x, q.y - o.y
            proj = [f(p) for p in pts]
            hits = sum(1 for u, w in proj if any(abs(u - x) < 1e-3 and abs(w - y) < 1e-3 for x, y in geom))
            if hits > best[0]:
                best = (hits, f, inv)
        F["experiments"].setdefault("view_map", {})[view.Label] = {"hits": best[0], "of": len(pts), "inv": best[2]}
        return best[1]
    maps = {v.Label: view_map(v) for v in views}

    def page_pt(view, p):
        """Paper position (mm, Y up from the bottom-left) of model point p, as the drawing worker places
        dimensions: the view's X/Y plus view coordinates × scale."""
        u, v = maps[view.Label](p)
        return (val(view.X) + u * view.Scale, val(view.Y) + v * view.Scale)

    ctx = {"symbols": {}, "balloons": {}, "targets": {}, "svgs": {}}

    def e2():
        res = {}
        line = next(i for i, e in enumerate(shape.Edges) if e.Curve.__class__.__name__ in ("Line", "LineSegment")
                    and abs(e.Length - 100) < 1e-6 and abs(e.Vertexes[0].Point.y - 60) < 1e-6
                    and abs(e.Vertexes[0].Point.z - 10) < 1e-6)
        side = next(i for i, e in enumerate(shape.Edges) if e.Curve.__class__.__name__ in ("Line", "LineSegment")
                    and abs(e.Length - 60) < 1e-6 and abs(e.Vertexes[0].Point.x) < 1e-6
                    and abs(e.Vertexes[0].Point.z - 10) < 1e-6)
        d = doc.addObject("TechDraw::DrawViewDimension", "Dim_basic")
        d.Type = "DistanceX"
        d.References3D = [(plate, "Edge%d" % (line + 1))]
        d.References2D = [(top, "")]
        page.addView(d)
        d.X, d.Y = 0, 22
        res["properties"] = sorted(p for p in d.PropertiesList if re.search(r"(?i)toler|exact|format|arbitr|invert",
                                                                            p))
        res["has_theoretical_exact"] = "TheoreticalExact" in d.PropertiesList
        if res["has_theoretical_exact"]:
            d.TheoreticalExact = True
        d2 = doc.addObject("TechDraw::DrawViewDimension", "Dim_tol")
        d2.Type = "DistanceY"
        d2.References3D = [(plate, "Edge%d" % (side + 1))]
        d2.References2D = [(top, "")]
        page.addView(d2)
        d2.X, d2.Y = -36, 0
        d2.EqualTolerance = True
        d2.OverTolerance = 0.05
        bottom = next(i for i, e in enumerate(shape.Edges) if e.Curve.__class__.__name__ in ("Line", "LineSegment")
                      and abs(e.Length - 100) < 1e-6 and abs(e.Vertexes[0].Point.y) < 1e-6
                      and abs(e.Vertexes[0].Point.z - 10) < 1e-6)
        d3 = doc.addObject("TechDraw::DrawViewDimension", "Dim_tol_arb")     # the tolerance as typed
        d3.Type = "DistanceX"
        d3.References3D = [(plate, "Edge%d" % (bottom + 1))]
        d3.References2D = [(top, "")]
        page.addView(d3)
        d3.X, d3.Y = 0, -22
        d3.EqualTolerance = True
        d3.OverTolerance = 0.05
        d3.ArbitraryTolerances = True
        d3.FormatSpecOverTolerance = "0.05"
        doc.recompute()
        pump(5)
        res["basic_value"] = d.getRawValue()
        res["toleranced_value"] = d2.getRawValue()
        res["arbitrary_tolerance_value"] = d3.getRawValue()
        res["state"] = [list(d.State), list(d2.State), list(d3.State)]
        return res
    step("E2_dimensions", e2)

    def place(name, view, info, target, measure_token):
        """A DrawViewSymbol placed by hypothesis H1 (TechDraw centres the symbol's box on X/Y): its
        anchor lands on target (paper mm, Y up)."""
        o = doc.addObject("TechDraw::DrawViewSymbol", "Sym_" + name)
        o.Symbol = info["svg"]
        o.addProperty("App::PropertyString", "FcGdt", "fclib", "the scheme entry this symbol draws (JSON)")
        o.FcGdt = json.dumps({"symbol": name, "token": measure_token})
        page.addView(o)
        W, H = info["width"], info["height"]
        ax, ay = info["anchor"]
        X, Y = target[0] + W / 2.0 - ax, target[1] - H / 2.0 + ay
        o.X, o.Y = X, Y
        tx, ty = symbol_text_pos(info["svg"], measure_token)
        ctx["symbols"][name] = {"object": o.Name, "X": X, "Y": Y, "W": W, "H": H, "anchor": [ax, ay],
                                "decl": info.get("decl") or [W, H], "target": list(target), "token": measure_token,
                                "token_in_symbol": [tx, ty]}
        ctx["svgs"][name] = info["svg"]
        ctx["targets"][name] = target
        with open(os.path.join(out, name + ".svg"), "w") as fh:
            fh.write(info["svg"])
        return o

    def whole(info):
        """E3b, the recipe under test: the same symbol with its viewBox padded (right and bottom) to a whole
        number of mm wide and a multiple of 0.1 mm high, declared at exactly 10 px per mm at Qt's 90 dpi
        (3.543307 px/mm, +0.5 px against truncation), so FreeCAD 1.1's scale, viewBox().width() (rounded) over
        defaultSize().width() (truncated px), is exact and the content is not stretched."""
        W2 = float(math.ceil(info["width"] - 1e-6))
        H2 = math.ceil(info["height"] * 10 - 1e-6) / 10.0
        dw, dh = (10 * W2 + 0.5) / 3.543307, (10 * H2 + 0.5) / 3.543307
        svg = re.sub(r'width="[^"]*" height="[^"]*" viewBox="[^"]*"',
                     'width="%.4fmm" height="%.4fmm" viewBox="0 0 %g %g"' % (dw, dh, W2, H2), info["svg"], count=1)
        return dict(info, svg=svg, width=W2, height=H2, decl=[dw, dh])

    def symbols(sfx, tv, fv, fix):
        par = tol.normalize({"id": "par", "type": "parallelism", "feature": "Plate.face(+Z)", "tol": 0.137,
                             "datums": "J K"})
        tf = page_pt(fv, V(70, 0, 10))                             # the top face, edge-on in the front view
        attach = (tf[0] + 15.0, tf[1] + 12.0)
        fr = tol.frame_svg(par, {"kind": "plane"}, h=3.5, leader={"to": (tf[0] - attach[0], -(tf[1] - attach[1])),
                                                                  "side": "left"})
        place("frame" + sfx, fv, fix(fr), tf, TOKENS["frame"])
        ctx["symbols"]["frame" + sfx]["token2"] = TOKENS["frame_K"]
        ctx["symbols"]["frame" + sfx]["token2_in_symbol"] = list(symbol_text_pos(fr["svg"], TOKENS["frame_K"]))
        bf = page_pt(fv, V(30, 0, 0))                               # the bottom face: datum below it
        dt = tol.datum_svg("W", h=3.5, direction=(0.0, 1.0))
        place("datum" + sfx, fv, fix(dt), bf, TOKENS["datum"])
        sf = page_pt(fv, V(20, 0, 10))
        su = tol.surface_svg({"ra": 6.3}, h=3.5, orient="up", process="cnc")
        place("surface" + sfx, fv, fix(su), sf, TOKENS["surface"])
        hp = page_pt(tv, V(92.75, 50, 10))                           # the Ø5.5 hole's rightmost point
        pos = tol.normalize({"id": "pos", "type": "position", "feature": "Plate.holes(d=5.5)", "tol": 0.25,
                             "material": "M", "datums": "J K"})
        attach = (hp[0] + 14.0, hp[1] + 10.0)
        pf = tol.frame_svg(pos, {"kind": "hole"}, h=3.5, leader={"to": (hp[0] - attach[0], -(hp[1] - attach[1])),
                                                                 "side": "left"})
        place("position" + sfx, tv, fix(pf), hp, "0.25")

    def e3():
        res = {}
        symbols("", top, front, lambda info: info)
        symbols("_whole", top2, front2, whole)
        # E3c: with Owner = a view, are X/Y relative to that view (so the symbol moves with it)?
        tgt = page_pt(front2, V(85, 0, 10))                          # Front2's top face: the box above it
        o = place("owner", front2, whole(tol.datum_svg("Z", h=3.5, direction=(0.0, -1.0))), tgt, "Z")
        X, Y, vc = val(o.X), val(o.Y), (val(front2.X), val(front2.Y))
        o.Owner = front2
        o.X, o.Y = X - vc[0], Y - vc[1]                              # as offsets from the owner's centre
        res["owner_xy_after_set"] = [val(o.X), val(o.Y)]
        ctx["symbols"]["owner"]["alt"] = {
            "X/Y paper mm from the owner's centre": (X, Y), "X/Y absolute": (X - vc[0], Y - vc[1]),
            "X/Y view units from the owner's centre": (vc[0] + (X - vc[0]) * front2.Scale,
                                                       vc[1] + (Y - vc[1]) * front2.Scale)}
        doc.recompute()
        pump(10)
        sym = doc.getObject(ctx["symbols"]["frame"]["object"])
        res["properties"] = sorted(sym.PropertiesList)
        vo = getattr(sym, "ViewObject", None)
        res["view_provider_properties"] = sorted(vo.PropertiesList) if vo is not None else None
        res["legacy_scaling"] = getattr(vo, "LegacyScaling", None) if vo is not None else None
        res["placed"] = ctx["symbols"]
        return res
    step("E3_symbols", e3)

    def e4():
        res = {}
        probe = doc.addObject("TechDraw::DrawViewBalloon", "Balloon_probe")
        res["properties"] = sorted(probe.PropertiesList)
        res["bubble_shapes"] = probe.getEnumerationsOfProperty("BubbleShape") if "BubbleShape" in \
            probe.PropertiesList else None
        res["end_types"] = probe.getEnumerationsOfProperty("EndType") if "EndType" in probe.PropertiesList else None
        doc.removeObject(probe.Name)
        bore = maps["Top"](V(50, 30, 10))
        hole = maps["Top"](V(10, 10, 10))
        hole2 = maps["Top"](V(90, 10, 10))      # off the view centre (the bore is on it), so the two units differ
        s = top.Scale
        specs = [("41", bore, (bore[0], bore[1]), (25.0, 15.0), None, "OriginX/Y in view units (model mm)"),
                 ("42", hole2, (hole2[0] * s, hole2[1] * s), (25.0, -15.0), None, "OriginX/Y in paper mm"),
                 ("43", hole, (hole[0], hole[1]), (-20.0, -15.0), "Inspection", "view units, Inspection shape"),
                 ("44", (-30.0, 15.0), (-30.0, 15.0), (-30.0, 15.0), None, "no leader: origin on the bubble"),
                 ("45", (-2.0, 20.0), (-2.0, 20.0), (-2.0, 20.0), None, "no leader: origin on the bubble, leader "
                                                                        "hidden (LineVisible), EndType None")]
        for text, model_uv, origin, xy, shape_name, why in specs:
            b = doc.addObject("TechDraw::DrawViewBalloon", "Balloon_" + text)
            b.addProperty("App::PropertyString", "FcGdt", "fclib", "the characteristic this balloon numbers (JSON)")
            b.FcGdt = json.dumps({"balloon": text})
            b.SourceView = top
            if "OriginIsSet" in b.PropertiesList:
                b.OriginIsSet = True
            b.OriginX, b.OriginY = origin
            b.Text = text
            if shape_name and res["bubble_shapes"] and shape_name in res["bubble_shapes"]:
                b.BubbleShape = shape_name
            page.addView(b)
            b.X, b.Y = xy
            vo = getattr(b, "ViewObject", None)
            res.setdefault("view_provider_properties", sorted(vo.PropertiesList) if vo is not None else None)
            if text == "45":
                b.EndType = "None"
                if vo is not None and "LineVisible" in vo.PropertiesList:
                    vo.LineVisible = False
                    res["line_visible_set"] = True
            target = (val(top.X) + model_uv[0] * s, val(top.Y) + model_uv[1] * s)
            ctx["balloons"]["balloon" + text] = {"object": b.Name, "origin": list(origin), "X": xy[0], "Y": xy[1],
                                                 "hypothesis": why, "target": list(target),
                                                 "view_xy": [val(top.X), val(top.Y)], "scale": s}
            ctx["targets"]["balloon" + text] = target
        doc.recompute()
        pump(10)
        res["made"] = ctx["balloons"]
        return res
    step("E4_balloons", e4)

    def e5():
        res = {}
        ld = doc.addObject("TechDraw::DrawLeaderLine", "Leader")
        res["leader_properties"] = sorted(ld.PropertiesList)
        ld.LeaderParent = front
        page.addView(ld)
        tgt = maps["Front"](V(85, 0, 10))
        ld.X, ld.Y = tgt[0] * front.Scale, tgt[1] * front.Scale
        ld.WayPoints = [V(0, 0, 0), V(12, 10, 0), V(22, 10, 0)]
        for p in ("StartSymbol", "EndSymbol"):
            if p in ld.PropertiesList:
                try:
                    res[p] = ld.getEnumerationsOfProperty(p)
                except Exception:  # noqa: BLE001
                    res[p] = str(getattr(ld, p))
        ra = doc.addObject("TechDraw::DrawRichAnno", "RichAnno")
        res["rich_properties"] = sorted(ra.PropertiesList)
        ra.AnnoParent = ld
        ra.AnnoText = ('<html><body><table border="1" cellspacing="0" cellpadding="2"><tr><td>∥</td><td>0.05</td>'
                       '<td>A</td></tr></table></body></html>')
        if "ShowFrame" in ra.PropertiesList:
            ra.ShowFrame = False
        page.addView(ra)
        ra.X, ra.Y = 22, 10
        ctx["targets"]["leader"] = (val(front.X) + tgt[0] * front.Scale, val(front.Y) + tgt[1] * front.Scale)
        ctx["leader"] = {"X": val(ld.X), "Y": val(ld.Y), "waypoints": [[0, 0], [12, 10], [22, 10]],
                         "view_xy": [val(front.X), val(front.Y)], "scale": front.Scale}
        doc.recompute()
        pump(10)
        res["made"] = True
        return res
    step("E5_leader_richanno", e5)

    def e6():
        import importlib
        importlib.import_module("TechDrawGui")          # registers osifont with Qt
        f = QtGui.QFont("osifont")
        fm = QtGui.QFontMetrics(f)
        chars = "⏤⏥○⌭⌒⌓∥⟂∠⌖◎⌯↗⌰ⓂⓁⓅⒺⒻ⌀√⊥"
        with_fallback = [c for c in chars if fm.inFontUcs4(ord(c))]
        # QFontMetrics answers for Qt's whole fallback chain (system fonts too): ask osifont's own file
        ttf = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Resources", "fonts", "osifont-lgpl3fe.ttf")
        raw = QtGui.QRawFont(ttf, 10.0)
        have = [c for c in chars if raw.supportsCharacter(ord(c))] if raw.isValid() else None
        return {"family": QtGui.QFontInfo(f).family(), "font_file": ttf, "present": have,
                "missing": [c for c in chars if c not in (have or [])], "with_qt_fallback": with_fallback}
    step("E6_fonts", e6)

    def export():
        import TechDraw
        import TechDrawGui
        page.ViewObject.doubleClicked()
        pump(25)
        base = os.path.join(out, "spike")
        TechDrawGui.exportPageAsPdf(page, base + ".pdf")
        TechDrawGui.exportPageAsSvg(page, base + ".svg")
        try:
            TechDraw.writeDXFPage(page, base + ".dxf")
        except Exception as e:  # noqa: BLE001
            F["errors"]["dxf"] = str(e)
        r = QtSvg.QSvgRenderer(base + ".svg")
        sz = r.defaultSize()
        w = 2800
        img = QtGui.QImage(w, int(w * sz.height() / max(sz.width(), 1)), QtGui.QImage.Format_ARGB32)
        img.fill(QtCore.Qt.white)
        pa = QtGui.QPainter(img)
        r.render(pa)
        pa.end()
        img.save(base + ".png")
        return {"files": [base + x for x in (".pdf", ".svg", ".dxf", ".png")]}
    step("export", export)

    def analysis():
        res = analyse_positions(os.path.join(out, "spike.svg"), os.path.join(out, "spike.dxf"), ctx)
        res["crops"] = render_crops(os.path.join(out, "spike.svg"), ctx, res["svg_root"]["units_per_mm"], QtCore,
                                    QtGui, QtSvg, out)
        return res
    step("analysis", analysis)

    def e7():
        import TechDrawGui
        names = [v["object"] for v in list(ctx["symbols"].values()) + list(ctx["balloons"].values())] + [
            "Dim_basic", "Dim_tol", "Dim_tol_arb", "Leader", "RichAnno"]
        path = os.path.join(out, "spike.FCStd")
        doc.saveAs(path)
        App.closeDocument(doc.Name)
        d2 = App.openDocument(path)
        ctx["doc2"] = d2
        pump(10)
        res = {}
        for n in names:
            o = d2.getObject(n)
            if o is None:
                res[n] = "missing"
                continue
            rec = {"type": o.TypeId, "X": val(getattr(o, "X", 0)), "Y": val(getattr(o, "Y", 0))}
            if hasattr(o, "Symbol"):
                rec["symbol_chars"] = len(o.Symbol or "")
            if hasattr(o, "Text") and o.TypeId == "TechDraw::DrawViewBalloon":
                rec["text"] = o.Text
            if hasattr(o, "TheoreticalExact"):
                rec["theoretical_exact"] = bool(o.TheoreticalExact)
            if hasattr(o, "FcGdt"):
                rec["fcgdt"] = o.FcGdt
            if "LineVisible" in (getattr(getattr(o, "ViewObject", None), "PropertiesList", None) or []):
                rec["line_visible"] = bool(o.ViewObject.LineVisible)
            res[n] = rec
        res["summary"] = "%d of %d objects back" % (sum(1 for n in names if res[n] != "missing"), len(names))
        # the reopened sheet, drawn and exported again, measured like the first export
        pg = d2.getObject(page_name)
        vs = [o for o in d2.Objects if o.TypeId == "TechDraw::DrawViewPart"]
        t0 = time.time()
        while time.time() - t0 < 60 and not all(v.getVisibleEdges() for v in vs):
            pump(3)
        pg.ViewObject.doubleClicked()
        pump(25)
        base = os.path.join(out, "reopened")
        TechDrawGui.exportPageAsPdf(pg, base + ".pdf")
        TechDrawGui.exportPageAsSvg(pg, base + ".svg")
        again = analyse_positions(base + ".svg", None, ctx)
        first = F["experiments"].get("analysis") or {}
        moved = {}
        for kind, key in (("symbols", "anchor"), ("balloons", "bubble_centre")):
            for n, r in again[kind].items():
                a, b = r.get(key), ((first.get(kind) or {}).get(n) or {}).get(key)
                moved[n] = round(math.hypot(a[0] - b[0], a[1] - b[1]), 4) if a and b else None
        res["reexport_moved_mm"] = moved
        res["reexport_dimension_texts"] = again.get("dimension_texts")
        res["reexport_leader_start"] = (again.get("leader") or {}).get("points", [None])[0]
        return res
    step("E7_reopen", e7)

    def e2b():
        """Dim_tol shows '± 50' for 0.05 mm: the Standard unit schema writes lengths under 0.1 mm in µm, and
        ShowUnits = False hides the unit. The reopened sheet once more under a schema that keeps mm."""
        import TechDrawGui
        d2 = ctx["doc2"]
        names = list(App.Units.listSchemas())
        res = {"schemas": names}
        try:
            res["active"] = App.Units.getSchema()
        except Exception as e:  # noqa: BLE001
            res["active"] = None
            res["get_schema_error"] = str(e)
        idx = next((i for i, n in enumerate(names) if re.search(r"(?i)cnc|small parts|mmmin|mm/min", str(n))), None)
        if idx is None:
            res["error"] = "no schema that keeps mm (Metric small parts & CNC) in this list"
            return res
        res["set"] = [idx, names[idx]]
        if "UnitSystem" in d2.PropertiesList:
            res["document_unit_system"] = str(d2.UnitSystem)
            try:
                d2.UnitSystem = names[idx]
            except Exception as e:  # noqa: BLE001
                res["document_unit_system_error"] = str(e)
        App.Units.setSchema(idx)
        for o in d2.Objects:
            if o.TypeId == "TechDraw::DrawViewDimension":
                o.touch()
        d2.recompute()
        pump(15)
        svg = os.path.join(out, "schema.svg")
        TechDrawGui.exportPageAsSvg(d2.getObject(page_name), svg)
        with open(svg, encoding="utf-8") as fh:
            res["dimension_texts"] = [t for t in re.findall(r"<text[^>]*>([^<]*)</text>", fh.read()) if "±" in t]
        if res["active"] is not None:
            App.Units.setSchema(res["active"])
        return res
    step("E2b_unit_schema", e2b)

    def e3c():
        """Move Front2 10 mm right on the reopened sheet: does the symbol it owns follow, and do the others stay?"""
        import TechDrawGui
        d2 = ctx["doc2"]
        f2 = next(o for o in d2.Objects if o.TypeId == "TechDraw::DrawViewPart" and o.Label == "Front2")
        f2.X = val(f2.X) + 10.0
        d2.recompute()
        pump(15)
        svg = os.path.join(out, "moved.svg")
        TechDrawGui.exportPageAsSvg(d2.getObject(page_name), svg)
        again = analyse_positions(svg, None, ctx)
        first = F["experiments"].get("analysis") or {}
        moved = {}
        for n in ("owner", "datum_whole", "frame_whole"):
            a, b = again["symbols"][n].get("centre"), ((first.get("symbols") or {}).get(n) or {}).get("centre")
            moved[n] = [round(a[0] - b[0], 3), round(a[1] - b[1], 3)] if a and b else None
        f2.X = val(f2.X) - 10.0
        d2.recompute()
        return {"view_moved_by": [10.0, 0.0], "symbol_moved_by": moved}
    step("E3c_owner_move", e3c)

    def e8():
        """Time per object: 20 balloons and 20 symbols added to a sheet of their own, drawn and exported."""
        import TechDrawGui
        n = 20
        d3 = App.newDocument("GdtTiming")
        ctx["doc3"] = d3
        pl = d3.addObject("Part::Feature", "Plate")
        pl.Shape = shape
        pg = d3.addObject("TechDraw::DrawPage", "Timing_Sheet")
        tp = d3.addObject("TechDraw::DrawSVGTemplate", "Timing_Template")
        tp.Template = template
        pg.Template = tp
        v = d3.addObject("TechDraw::DrawViewPart", "View_T")
        pg.addView(v)
        v.Source = [pl]
        v.Direction = V(0, 0, 1)
        v.XDirection = V(1, 0, 0)
        v.ScaleType = "Custom"
        v.Scale = SCALE
        v.X, v.Y = 110, 170
        d3.recompute()
        t0 = time.time()
        while time.time() - t0 < 60 and not v.getVisibleEdges():
            pump(3)
        pump(5)
        ctx["timing_view"] = v.Name
        pg.ViewObject.doubleClicked()
        pump(25)
        base = os.path.join(out, "timing")
        t0 = time.time()
        TechDrawGui.exportPageAsPdf(pg, base + "_empty.pdf")
        pdf0 = time.time() - t0
        f = view_map(v)
        holes = [f(V(x, y, 10)) for x, y in ((10, 10), (90, 10), (10, 50), (90, 50), (50, 30))]
        t0 = time.time()
        for i in range(n):
            b = d3.addObject("TechDraw::DrawViewBalloon", "B%02d" % i)
            b.SourceView = v
            b.OriginX, b.OriginY = holes[i % len(holes)]
            b.Text = str(i + 1)
            pg.addView(b)
            b.X, b.Y = -95 + 10 * i, (55 if i % 2 else -55)
        t_bal = time.time() - t0
        dsvg = tol.datum_svg("A", h=3.5, direction=(0.0, 1.0))["svg"]
        t0 = time.time()
        for i in range(n):
            s = d3.addObject("TechDraw::DrawViewSymbol", "S%02d" % i)
            s.Symbol = dsvg
            pg.addView(s)
            s.X, s.Y = 230 + 15 * (i % 10), 240 - 30 * (i // 10)
        t_sym = time.time() - t0
        t0 = time.time()
        d3.recompute()
        t_rec = time.time() - t0
        t0 = time.time()
        for _ in range(10):
            QtWidgets.QApplication.processEvents()
        t_gui = time.time() - t0
        t0 = time.time()
        TechDrawGui.exportPageAsPdf(pg, base + ".pdf")
        pdf1 = time.time() - t0
        t0 = time.time()
        TechDrawGui.exportPageAsSvg(pg, base + ".svg")
        svg1 = time.time() - t0
        return {"objects": 2 * n, "create_balloon_ms": round(1000 * t_bal / n, 2),
                "create_symbol_ms": round(1000 * t_sym / n, 2),
                "recompute_ms_per_object": round(1000 * t_rec / (2 * n), 2), "gui_events_s": round(t_gui, 3),
                "pdf_s_view_only": round(pdf0, 3), "pdf_s_with_objects": round(pdf1, 3),
                "pdf_ms_per_object": round(1000 * (pdf1 - pdf0) / (2 * n), 2), "svg_s_with_objects": round(svg1, 3)}
    step("E8_timing", e8)

    def e9():
        """Which object does FreeCAD's own surface finish command make? Run it on a view, accept its task dialog."""
        d3 = ctx["doc3"]
        v = d3.getObject(ctx["timing_view"])
        before = set(o.Name for o in d3.Objects)
        App.setActiveDocument(d3.Name)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(d3.Name, v.Name)
        res = {"command": "TechDraw_SurfaceFinishSymbols"}
        Gui.runCommand("TechDraw_SurfaceFinishSymbols", 0)
        pump(10)
        how = None
        try:
            dlg = Gui.Control.activeTaskDialog()
            res["task_dialog"] = repr(dlg)
            if dlg is not None and hasattr(dlg, "accept"):
                dlg.accept()
                how = "Gui.Control.activeTaskDialog().accept()"
        except Exception as e:  # noqa: BLE001
            res["accept_error"] = str(e)
        if how is None:
            for box in Gui.getMainWindow().findChildren(QtWidgets.QDialogButtonBox):
                ok = box.button(QtWidgets.QDialogButtonBox.Ok)
                if ok is not None:
                    ok.click()
                    how = "the task panel's OK button"
                    break
        pump(10)
        try:
            if Gui.Control.activeDialog():
                Gui.Control.closeDialog()
        except Exception:  # noqa: BLE001
            pass
        res["accepted_by"] = how
        new = [o for o in d3.Objects if o.Name not in before]
        res["made"] = [{"name": o.Name, "type": o.TypeId, "svg_chars": len(getattr(o, "Symbol", "") or ""),
                        "svg_root": (re.search(r"<svg[^>]*>", getattr(o, "Symbol", "") or "") or [None])[0]}
                       for o in new]
        return res
    step("E9_surface_command", e9)


def symbol_text_pos(svg, token):
    """(x, y) of the text element `token` in a generated symbol, in the symbol's own mm."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(svg)
    g = root.find("{http://www.w3.org/2000/svg}g")
    m = re.match(r"translate\((-?[\d.]+),(-?[\d.]+)\)", g.get("transform") or "translate(0,0)")
    dx, dy = float(m.group(1)), float(m.group(2))
    for t in root.iter("{http://www.w3.org/2000/svg}text"):
        if (t.text or "").strip() == token:
            return float(t.get("x")) + dx, float(t.get("y")) + dy
    return None, None


# --------------------------------------------------------------- reading the exported page back

def _mul(a, b):
    """3×3 affine matrices as (a, b, c, d, e, f): x' = a x + c y + e, y' = b x + d y + f."""
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3],
            a[1] * b[2] + a[3] * b[3], a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


def _parse_transform(s):
    import math
    m_ = (1, 0, 0, 1, 0, 0)
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", s or ""):
        v = [float(x) for x in re.split(r"[\s,]+", args.strip()) if x]
        if name == "translate":
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "matrix":
            t = tuple(v[:6])
        elif name == "rotate":
            a = math.radians(v[0])
            t = (math.cos(a), math.sin(a), -math.sin(a), math.cos(a), 0, 0)
            if len(v) == 3:
                t = _mul(_mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        else:
            continue
        m_ = _mul(m_, t)
    return m_


def _length_mm(s):
    m = re.match(r"^\s*(-?[\d.]+)\s*([a-z%]*)\s*$", s or "")
    if not m:
        return None, None
    return float(m.group(1)), m.group(2) or "px"


_CMD = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])([^MmLlHhVvCcSsQqTtAaZz]*)")
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
QT_PX_PER_MM = 3.543307         # Qt SVG converts mm at 90 dpi


def _path_numbers(d):
    """(numbers, is_polyline) of an SVG path's d: only absolute M/L/Z make a polyline."""
    nums, poly = [], True
    for c, args in _CMD.findall(d or ""):
        nums += [float(x) for x in _NUM.findall(args)]
        if c not in "MLZz":
            poly = False
    return nums, poly


def _symbol_paths(svg):
    """The numbers of each path of a generated symbol, in its inner group's coordinates, and that group's
    translate (the exporter keeps the path coordinates and writes the transform beside them)."""
    import xml.etree.ElementTree as ET
    ns = "{http://www.w3.org/2000/svg}"
    root = ET.fromstring(svg)
    g = root.find(ns + "g")
    m = re.match(r"translate\((-?[\d.]+),(-?[\d.]+)\)", g.get("transform") or "translate(0,0)")
    return [_path_numbers(p.get("d"))[0] for p in g.iter(ns + "path")], (float(m.group(1)), float(m.group(2)))


def _same_path(got, ref, tol=2e-3):
    """got (exported, a closing Z written as a line back to the start) is ref."""
    if len(got) not in (len(ref), len(ref) + 2):
        return False
    pairs = list(zip(got[:len(ref)], ref)) + (list(zip(got[len(ref):], ref[:2])) if len(got) > len(ref) else [])
    return all(abs(a - b) <= tol * max(1.0, abs(b)) for a, b in pairs)


def td_symbol_scale(W, H, decl):
    """The scale FreeCAD 1.1 draws a symbol at (QGIViewSymbol's symbolScaler, from its source): the viewBox's
    width, rounded (QRect), over defaultSize()'s width, truncated px at Qt's 90 dpi; the content fills the
    defaultSize rectangle. W, H: the viewBox; decl: the declared width and height in mm."""
    wpx, hpx = int(decl[0] * QT_PX_PER_MM), int(decl[1] * QT_PX_PER_MM)
    s = round(W) / float(wpx)
    return [round(wpx * s / W, 5), round(hpx * s / H, 5)]


def analyse_positions(svg_path, dxf_path, ctx):
    """Find each symbol, balloon and the leader in the exported page SVG, in paper mm (Y up), and compare with
    the placement hypotheses (pure Python: tested without FreeCAD). Symbol text is exported as glyph outlines,
    so a symbol is found by its own path data."""
    import math
    import xml.etree.ElementTree as ET
    ns = "{http://www.w3.org/2000/svg}"
    tree = ET.parse(svg_path)
    root = tree.getroot()
    vb = [float(x) for x in re.split(r"[\s,]+", (root.get("viewBox") or "").strip()) if x]
    k = (vb[2] / PAGE[0]) if len(vb) == 4 else 1.0            # user units per paper mm
    res = {"svg_root": {"width": root.get("width"), "height": root.get("height"), "viewBox": root.get("viewBox"),
                        "units_per_mm": k}, "symbols": {}, "balloons": {}, "texts": {}}
    found = {}
    paths = []
    pm_texts = []

    def page(m_, x, y):
        return (m_[0] * x + m_[2] * y + m_[4]) / k, PAGE[1] - (m_[1] * x + m_[3] * y + m_[5]) / k

    def dist(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    def r3(p):
        return [round(p[0], 3), round(p[1], 3)]

    def walk(el, m_, path):
        m2 = _mul(m_, _parse_transform(el.get("transform")))
        if el.tag == ns + "svg" and el is not root:          # a nested viewport
            x, y = float(el.get("x") or 0), float(el.get("y") or 0)
            vb2 = [float(v) for v in re.split(r"[\s,]+", (el.get("viewBox") or "").strip()) if v]
            m2 = _mul(m2, (1, 0, 0, 1, x, y))
            if len(vb2) == 4:
                w2, _ = _length_mm(el.get("width"))
                h2, _ = _length_mm(el.get("height"))
                sx, sy = (w2 or vb2[2]) / vb2[2], (h2 or vb2[3]) / vb2[3]
                m2 = _mul(m2, (sx, 0, 0, sy, -vb2[0] * sx, -vb2[1] * sy))
        if el.tag == ns + "text":
            txt = "".join(el.itertext()).strip()
            if "±" in txt:
                pm_texts.append(txt)
            if txt in TOKENS.values() or txt in ("0.25",):
                x = float((el.get("x") or "0").split()[0])
                y = float((el.get("y") or "0").split()[0])
                if x == 0 and y == 0:
                    ts = el.find(ns + "tspan")
                    if ts is not None:
                        x, y = float((ts.get("x") or "0").split()[0]), float((ts.get("y") or "0").split()[0])
                px, py = m2[0] * x + m2[2] * y + m2[4], m2[1] * x + m2[3] * y + m2[5]
                found.setdefault(txt, []).append({"page": [round(px / k, 3), round(PAGE[1] - py / k, 3)],
                                                  "path": path})
        elif el.tag == ns + "path":
            nums, poly = _path_numbers(el.get("d"))
            paths.append({"nums": nums, "m": m2, "poly": poly,
                          "pts": [page(m2, x, y) for x, y in zip(nums[0::2], nums[1::2])]})
        for i, ch in enumerate(list(el)):
            walk(ch, m2, path + [ch.tag.replace(ns, "") + str(i)])
    walk(root, (1, 0, 0, 1, 0, 0), [])
    res["texts"] = found
    res["dimension_texts"] = pm_texts
    res["symbol_text_as_text"] = any(found.get(s["token"]) for s in ctx["symbols"].values())

    # symbols: the matrix written beside one of the symbol's own paths places every point of it
    for name, s in ctx["symbols"].items():
        refs, (tx, ty) = _symbol_paths(ctx["svgs"][name])
        ref = max(refs, key=len)
        cands = [p for p in paths if _same_path(p["nums"], ref)]
        W, H = s["W"], s["H"]
        rec = {"found": bool(cands), "path_matches": len(cands), "predicted_scale": td_symbol_scale(W, H, s["decl"])}
        if cands:
            cx, cy = W / 2.0 - tx, H / 2.0 - ty
            best = min(cands, key=lambda p: dist(page(p["m"], cx, cy), (s["X"], s["Y"])))
            m_ = best["m"]
            centre = page(m_, cx, cy)
            if s.get("alt"):
                rec["alt_errors"] = {c: round(dist(centre, v), 3) for c, v in s["alt"].items()}
            anchor = page(m_, s["anchor"][0] - tx, s["anchor"][1] - ty)
            h2 = (s["X"] + s["anchor"][0], s["Y"] - s["anchor"][1])
            rec.update(centre=r3(centre), centre_error=round(dist(centre, (s["X"], s["Y"])), 3), anchor=r3(anchor),
                       target=r3(s["target"]), anchor_error=round(dist(anchor, s["target"]), 3),
                       anchor_dxdy=[round(anchor[0] - s["target"][0], 3), round(anchor[1] - s["target"][1], 3)],
                       h2_error=round(dist(anchor, h2), 3),
                       scale=[round(math.hypot(m_[0], m_[1]) / k, 5), round(math.hypot(m_[2], m_[3]) / k, 5)])
        res["symbols"][name] = rec
    got = [r for r in res["symbols"].values() if r.get("found")]
    if got:
        c = max(r["centre_error"] for r in got)
        h2 = min(r["h2_error"] for r in got)
        res["symbol_verdict"] = ("H1: X/Y is the centre of the symbol's box (all within %.3f mm)" % c if c < 0.05 else
                                 "H2: X/Y is the symbol's top-left corner" if h2 < 0.05 else
                                 "neither: centres off by up to %.2f mm" % c)
    else:
        res["symbol_verdict"] = "no symbol paths found in the exported SVG: check the PDF"

    # balloons: the bubble is the closed curve round the number; the arrow ends on a polyline's end
    curves = [p for p in paths if not p["poly"] and len(p["pts"]) >= 4]
    ends = [q for p in paths if p["poly"] and len(p["pts"]) >= 2 for q in (p["pts"][0], p["pts"][-1])]
    for name, b in ctx["balloons"].items():
        hits = found.get(TOKENS[name]) or []
        rec = {"found": bool(hits)}
        if hits:
            p = hits[0]["page"]
            boxes = []
            for c in curves:
                xs, ys = [q[0] for q in c["pts"]], [q[1] for q in c["pts"]]
                if min(xs) <= p[0] <= max(xs) and min(ys) <= p[1] <= max(ys) and 3 < max(xs) - min(xs) < 30:
                    boxes.append((max(xs) - min(xs), ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)))
            bubble = min(boxes)[1] if boxes else None
            ref_pt = bubble or p
            vx, vy = b["view_xy"]
            sc = b["scale"]
            cands = {"X/Y absolute paper mm": (b["X"], b["Y"]),
                     "X/Y paper mm from the view centre": (vx + b["X"], vy + b["Y"]),
                     "X/Y view units from the view centre": (vx + b["X"] * sc, vy + b["Y"] * sc)}
            ox, oy = b["origin"]
            tips = {"OriginX/Y absolute paper mm": (ox, oy),
                    "OriginX/Y paper mm from the view centre": (vx + ox, vy + oy),
                    "OriginX/Y view units from the view centre": (vx + ox * sc, vy + oy * sc)}
            tip_err = {c: round(min(dist(e, v) for e in ends), 3) for c, v in tips.items()} if ends else {}
            rec.update(text_start=p, bubble_centre=r3(bubble) if bubble else None,
                       best_xy=min(cands, key=lambda c: dist(ref_pt, cands[c])),
                       xy_errors={c: round(dist(ref_pt, v), 3) for c, v in cands.items()},
                       best_origin=min(tip_err, key=tip_err.get) if tip_err else None, origin_errors=tip_err,
                       target=b["target"])
        res["balloons"][name] = rec

    # the leader: the polyline whose segments are the WayPoints' (scaled by the view or not, Y up or down)
    ld = ctx.get("leader")
    if ld:
        wps = ld["waypoints"]
        best = None
        for p in paths:
            if not p["poly"] or len(p["pts"]) < len(wps):
                continue
            for pts in (p["pts"], p["pts"][::-1]):
                d = [(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(wps) - 1)]
                for c in sorted({1.0, ld["scale"]}):
                    for ys in (1, -1):
                        want = [((w2[0] - w1[0]) * c, (w2[1] - w1[1]) * c * ys) for w1, w2 in zip(wps, wps[1:])]
                        e = max(dist(a, b) for a, b in zip(d, want))
                        if best is None or e < best[0]:
                            best = (e, pts, c, ys)
        if best:
            vx, vy = ld["view_xy"]
            xy = {"X/Y paper mm from the view centre": (vx + ld["X"], vy + ld["Y"]),
                  "X/Y view units from the view centre": (vx + ld["X"] * ld["scale"], vy + ld["Y"] * ld["scale"])}
            res["leader"] = {"points": [r3(q) for q in best[1][:len(wps)]], "waypoint_error": round(best[0], 3),
                             "waypoints_scaled_by_view": best[2] != 1.0, "waypoint_y": "up" if best[3] == 1 else "down",
                             "start_errors": {c: round(dist(best[1][0], v), 3) for c, v in xy.items()}}

    if dxf_path and os.path.isfile(dxf_path):
        with open(dxf_path, errors="replace") as fh:
            lines = fh.read().splitlines()
        ents, texts, cur = {}, [], None
        for c, v in zip(lines[0::2], lines[1::2]):
            c, v = c.strip(), v.strip()
            if c == "0":
                cur = v
                ents[v] = ents.get(v, 0) + 1
            elif c in ("1", "3") and cur in ("TEXT", "MTEXT", "DIMENSION", "ATTRIB", "INSERT"):
                texts.append(v)
        res["dxf"] = {"entities": {e: n for e, n in ents.items() if e in (
            "LINE", "CIRCLE", "ARC", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE", "SOLID", "HATCH", "TEXT", "MTEXT",
            "DIMENSION", "INSERT")}, "texts": texts,
            "tokens": {name: any(tok in t for t in texts) for name, tok in TOKENS.items()}}
    return res


def render_crops(svg_path, ctx, k, QtCore, QtGui, QtSvg, out):
    """60 × 40 mm around each target at 12 px/mm, with a red cross on the target: where the arrow tip,
    triangle base, symbol apex or balloon leader should be."""
    r = QtSvg.QSvgRenderer(svg_path)
    files = []
    for name, (tx, ty) in ctx["targets"].items():
        img = QtGui.QImage(720, 480, QtGui.QImage.Format_ARGB32)
        img.fill(QtCore.Qt.white)
        r.setViewBox(QtCore.QRectF((tx - 30) * k, (PAGE[1] - ty - 20) * k, 60 * k, 40 * k))
        pa = QtGui.QPainter(img)
        r.render(pa)
        pen = QtGui.QPen(QtGui.QColor(230, 0, 0))
        pen.setWidth(2)
        pa.setPen(pen)
        pa.drawLine(350, 240, 370, 240)
        pa.drawLine(360, 230, 360, 250)
        pa.end()
        path = os.path.join(out, "crop_%s.png" % name)
        img.save(path)
        files.append(path)
    return files


if __name__ == "__main__" or os.environ.get("FCMCP_SPIKE_OUT"):
    if os.environ.get("FCMCP_SPIKE_OUT"):
        inside()
    else:
        launch(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.getcwd(), "gdt_spike_out"))
