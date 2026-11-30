#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""M6.3, tolerance stack-up: stacks of tolerances.json against a real build (tests/fixtures/stacklab/, the plan's
running example, docs/tolerancing-plan.md §3 and §5.7; z = 0 where cover and housing meet):

  Housing  60 × 60 × 30, Ø22 H7 seat bore_depth (10.2) deep with a flat floor, 4× M5 tapped
  Bearing  bought-out 608 envelope on the floor (bearing_lift raises it off)
  Cover    60 × 60 × 6 with a Ø20 spigot 3 into the bore, 4× M5 clearance on a cover_pitch square
  end play from the bearing's top to the spigot: 0.200 as modelled, required 0.05 … 0.30

- the first run reproduces §5.7: the links with their nominals, signs and tolerance sources, the chain closing,
  worst case, RSS and its share out of spec, the shares, allocation (IT10, centring 10.20 → 10.12);
- links in any order are ordered by continuity; broken and non-closing chains name where they break (§5.1);
- the stackup and joint_fit checks run on every build and release gates on them (§5.6), joint_fit with the
  bolted-joint rule at the scheme's or the general tolerance's zones and the patterns' nominal alignment (§5.5);
- tolerance sources (§5.2): scheme sizes, geometric zones, a fit recorded in the model halved for a radius, the
  bearing table, the general tolerance; Monte Carlo on request;
- save moves inline tolerances into the scheme, keeping the file's layout; the floor selector follows a depth
  change that a coordinate reference does not; auto proposes the chain, or lists the ambiguous ones.

    python3 tests/test_stackup.py
"""
import glob
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mcp_client import Client, check, fails  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "stacklab")
GAP = ["Bearing.face(+Z)", "Cover.face(-Z)"]
SPIGOT = {"id": "spigot", "part": "Cover", "from": "Cover.datum(A)", "to": "Cover.face(-Z)"}

# a pin standing on a base between two equal blocks that carry a lid: two chains from the pin to the lid are as
# short (through either block); the floater touches nothing
AMBIG_MODEL = """base = fc.body('Base')
fc.pad(base, fc.sketch(base, 'XY', fc.rect(40, 20)), 5)
for nm, x in (('BlockA', -10), ('BlockB', 10)):
    b = fc.body(nm)
    fc.pad(b, fc.sketch(b, 'XY', fc.rect(10, 10, center=(x, 0)), offset=5), 10)
lid = fc.body('Lid')
fc.pad(lid, fc.sketch(lid, 'XY', fc.rect(40, 20), offset=15), 3)
pin = fc.body('Pin')
fc.pad(pin, fc.sketch(pin, 'XY', fc.circle(d=4), offset=5), 7)
fl = fc.body('Floater')
fc.pad(fl, fc.sketch(fl, 'XY', fc.rect(10, 10), offset=30), 3)
"""


def write(pdir, name, data):
    with open(os.path.join(pdir, name), "w") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data, indent=1, ensure_ascii=False))


def rev_of(txt):
    m = re.search(r"BUILD . +\S+ +(r\d+)", txt)
    return m.group(1) if m else None


def main():
    home = os.path.realpath(tempfile.mkdtemp(prefix="fcmcp-m63-"))
    try:
        pdir = os.path.join(home, "stacklab")
        shutil.copytree(FIX, pdir)
        tol_text = open(os.path.join(FIX, "tolerances.json")).read()
        tol0 = json.loads(tol_text)
        c = Client(home)
        c.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        tools = {t["name"]: t for t in c.rpc("tools/list")["result"]["tools"]}
        st = tools.get("stackup") or {}
        props = (st.get("inputSchema") or {}).get("properties") or {}
        check("stackup is a tool with a short description and the plan's arguments",
              st and len(st["description"]) <= 700 and all(k in props for k in (
                  "stack", "direction", "gap", "links", "method", "target", "allocate", "auto", "params", "save")),
              (len(st.get("description", "")), sorted(props)))
        check("…and build lists the two new check types", "stackup, joint_fit" in tools["build"]["description"])

        def stackup(args, **kw):
            return c.tool("stackup", dict({"project": "stacklab"}, **args), **kw)

        print("the first run (docs/tolerancing-plan.md §5.7): the bore 10.20 deep, the spigot on the general tolerance")
        err, txt, _ = stackup({"stack": "end-play", "allocate": True})
        check("the header: direction, revision, the verdicts against the requirement from checks.json",
              not err and txt.startswith("STACKUP end-play  along +Z  r0001  worst case ✗ · RSS ✗  (0.05 … 0.3)"), txt)
        check("link 1: Bearing face(+Z) → face(-Z), −7.000 0/−0.12, from Bearing.width (ISO 492 normal)",
              re.search(r"\n 1  Bearing\s+face\(\+Z\) → face\(-Z\)\s+-7\.000  0/-0\.12\s+Bearing\.width \(ISO 492 normal\)\n",
                        txt), txt)
        check("link 2: Housing face(+Z, at=-10.2) → face(+Z), +10.200 +0.05/0, from Housing.depth",
              re.search(r"\n 2  Housing\s+face\(\+Z, at=-10\.2\) → face\(\+Z\)\s+\+10\.200  \+0\.05/0\s+Housing\.depth\n", txt),
              txt)
        check("link 3: Cover datum(A) → face(-Z), −3.000 ±0.1, from ISO 2768-m at 3 mm ⚠ not specified",
              re.search(r"\n 3  Cover\s+datum\(A\) → face\(-Z\)\s+-3\.000  ±0\.1\s+ISO 2768-m at 3 mm  ⚠ not specified\n", txt),
              txt)
        check("gap 0.200 · the chain closes ✓ (model gap 0.200)", "gap        0.200 · chain closes ✓ (model gap 0.200)"
              in txt, txt)
        check("worst case 0.100 … 0.470 ✗ above 0.30", "worst case 0.100 … 0.470   ✗ above 0.3\n" in txt, txt)
        check("RSS ±3σ 0.166 … 0.404 ✗, ≈ 35 % of assemblies above 0.30 (normal, Cp 1)",
              "RSS ±3σ    0.166 … 0.404   ✗ above 0.3  ≈ 35 % above 0.3 (normal, Cp 1)" in txt, txt)
        check("shares: WC Cover 54 % · Bearing 32 % · Housing 14 %, RSS Cover 70 % · Bearing 25 % · Housing 4 %",
              "share      WC Cover.spigot 54 % · Bearing.width 32 % · Housing.depth 14 %     RSS Cover.spigot 70 % · "
              "Bearing.width 25 % · Housing.depth 4 %" in txt, txt)
        check("allocate: the bearing fixed (0.12 of the 0.25 band), IT10 → 0.23 ✓ (IT11 0.29 ✗)",
              "allocate   Bearing.width fixed (0.12 of the 0.25 band) · IT10: Housing.depth ±0.035, Cover.spigot ±0.02 → "
              "0.23 ≤ 0.25 ✓ (IT11 0.29 ✗)" in txt, txt)
        check("…centre the mean: 10.20 → 10.12 → worst case 0.065 … 0.295 ✓, as the parameter to change",
              "centre the mean: Housing.depth 10.2 → 10.12 → worst case 0.065 … 0.295 ✓" in txt
              and "params.json bore_depth 10.2 → 10.12, if it sets Housing.depth" in txt, txt)
        check("…and the coordinate reference the change would break, with the floor selector to use instead",
              "⚠ Housing.face(+Z, at=-10.2) names a coordinate: after the change it no longer finds the face — write it "
              "Housing.holes(d=22).floor" in txt, txt)
        check("…the general tolerance can't hide: a note names the link", "note       Cover.spigot on the general "
              "tolerance" in txt, txt)
        check("a saved stack run unchanged writes nothing", open(os.path.join(pdir, "tolerances.json")).read() == tol_text
              and "saved" not in txt, txt[-300:])
        first = txt

        print("links in any order: ordered by continuity from the first gap face, signs from the traversal")
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": [SPIGOT, "Housing.depth", "Bearing.width"],
                               "target": [0.05, 0.30]})
        rows = re.findall(r"^ (\d)  (\w+)\s.*?([+-]\d+\.\d{3})  ", txt, re.M)
        check("the same chain: Bearing −7, Housing +10.2, Cover −3, closing on 0.200, worst case 0.100 … 0.470",
              not err and rows == [("1", "Bearing", "-7.000"), ("2", "Housing", "+10.200"), ("3", "Cover", "-3.000")]
              and "chain closes ✓ (model gap 0.200)" in txt and "worst case 0.100 … 0.470" in txt
              and txt.startswith("STACKUP (unnamed)"), txt)

        print("broken and non-closing chains (§5.1)")
        params_text = open(os.path.join(pdir, "params.json")).read()
        err, txt, _ = stackup({"stack": "end-play", "params": {"bearing_lift": 0.08}})
        check("the bearing not seated: names where the chain breaks, and it does not close",
              not err and "✗ Bearing.face(-Z) at z −10.120 ≠ Housing.face(+Z, at=-10.2) at z −10.200: something sits "
              "between them, or Bearing is not seated against Housing" in txt
              and "chain closes ✗ (model gap 0.120)" in txt and "chain ✗ · worst case" in txt.splitlines()[0], txt)
        check("…a what-if on a variant: params.json and tolerances.json untouched",
              "what-if    params bearing_lift=0.08 — built as variant 'stackup'" in txt
              and open(os.path.join(pdir, "params.json")).read() == params_text
              and open(os.path.join(pdir, "tolerances.json")).read() == tol_text, txt)
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": ["Bearing.width", SPIGOT]})
        check("a missing link: the break names the part that touches there, and the end that misses the gap",
              not err and "Bearing.face(-Z) at z −10.200 ≠ Cover.face(-Z) at z −3.000: something sits between them" in txt
              and "(Housing touches Bearing there: is a link of Housing missing?)" in txt
              and "the chain does not reach the second gap face: Cover.datum(A) at z 0.000 ≠ Cover.face(-Z) at z −3.000"
              in txt, txt)
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": ["Bearing.width", "Housing.dpth"]})
        check("a link to a missing entry is an error that names it and its likely meaning", err and
              "Housing.dpth (link 2): Housing has no entry 'dpth' in tolerances.json (did you mean 'depth'?)" in txt, txt)
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": [
            "Bearing.width", {"part": "Housing", "from": "Housing.face(+X)", "to": "Housing.face(+Z)"}]})
        check("…a face that is not square to the direction too", err and "Housing.face(+X) faces +X: a stack's faces "
              "are square to its direction" in txt, txt)
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": [
            "Bearing.width", {"part": "Housing", "from": "Cover.face(+Z)", "to": "Housing.face(+Z)"}]})
        check("…and a link whose faces are on another part", err and "Cover.face(+Z) is on Cover, not Housing" in txt, txt)
        err, txt, _ = stackup({"stack": "endplay"})
        check("an unknown stack lists the saved ones", err and "no stack 'endplay' in tolerances.json (did you mean "
              "'end-play'?) (stacks: end-play)" in txt, txt)
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": [{"part": "Cover", "frm": "x", "to": "y"}]})
        check("a malformed link names the field", err and "unknown field 'frm' (did you mean 'from'?)" in txt, txt)

        print("checks (§5.6): every build runs them, release gates on them")
        err, txt, _ = c.tool("build", {"project": "stacklab", "views": []})
        check("build: end-play ✗ (worst case 0.100 … 0.470 against 0.05 … 0.30)", not err
              and re.search(r"✗ end-play\s+stackup\s+0\.100 … 0\.470 mm \(≥ 0\.050, ≤ 0\.300\)\s+worst case, gap 0\.200; "
                            r"Cover\.spigot 54 % of the range; Cover\.spigot on the general tolerance", txt), txt)
        check("…end-play-rss ✗: ≈ 35 % outside the band, more than 0.27 %, its limits from the end-play check",
              re.search(r"✗ end-play-rss\s+stackup\s+≈ 35 % outside 0\.050 … 0\.300 \(≤ 0\.27 %\)\s+RSS ±3σ 0\.166 … 0\.404 "
                        r"\(normal, Cp 1\)", txt), txt)
        check("…cover-screws ✓: fixed M5, ⌀0.25 + ⌀0.25 within T = 5.5 − 5, Ⓟ6 on the tapped holes, patterns aligned",
              re.search(r"✓ cover-screws\s+joint_fit\s+⌀0\.25 \+ ⌀0\.25 = ⌀0\.5 \(≤ ⌀0\.5\)\s+fixed M5 in Ø5\.5 normal: "
                        r"T₁ \+ T₂ = 5\.5 − 5; Cover\.m5-clear ⌖ ⌀0\.25 Ⓜ \| A; Housing\.m5-tapped ⌖ ⌀0\.25 Ⓟ6 \| A \| B; "
                        r"4 pairs aligned as modelled, max offset 0\.0000 mm", txt)
              and "· checks 1/3 ✗" in txt.splitlines()[0], txt)
        check("…and the tolerances section has a line for the stack",
              re.search(r"\n  stack end-play\s+\+Z  gap 0\.200 · chain closes ✓ · worst case 0\.100 … 0\.470 · "
                        r"RSS ±3σ 0\.166 … 0\.404\n", txt), txt)
        rev1 = rev_of(txt)
        err, txt, _ = c.tool("inspect", {"project": "stacklab", "level": "tolerances"})
        check("inspect(level=tolerances) lists the stacks too", not err and "STACKS  (stackup(stack=…) reports one in "
              "full)\n  stack end-play   +Z  gap 0.200 · chain closes ✓" in txt, txt[-400:])
        err, txt, _ = c.tool("release", {"project": "stacklab", "drawings": "none"}, timeout=900)
        check("release refuses while a stackup check fails", err and "RELEASE STOPPED — 2 of 3 acceptance checks fail"
              in txt, txt[:300])
        err, txt, _ = c.tool("build", {"project": "stacklab", "views": [], "params": {"bearing_lift": 0.08}})
        check("the bearing not seated: the stackup checks fail on the break, and the scheme's count is ✗", not err
              and re.search(r"✗ end-play\s+stackup\s+chain ✗\s+Bearing\.face\(-Z\) at z −10\.120 ≠ Housing\.face\(\+Z, "
                            r"at=-10\.2\) at z −10\.200", txt)
              and re.search(r"\n  stack end-play\s+chain ✗ Bearing\.face\(-Z\) at z −10\.120", txt)
              and re.search(r"· tolerances 9/9 ✗\)", txt.splitlines()[0]), txt)
        err, txt, _ = c.tool("build", {"project": "stacklab", "views": [], "params": {"cover_pitch": 40.1}})
        check("joint_fit: patterns that don't line up as modelled fail (0.07 mm off on a 40.1 pitch)",
              re.search(r"✗ cover-screws\s+joint_fit\s+⌀0\.25 \+ ⌀0\.25 = ⌀0\.5 \(≤ ⌀0\.5\).*max offset 0\.0707 mm ✗ "
                        r"\(≤ 0\.010\)", txt), txt)
        tol = json.loads(tol_text)
        clear = tol["parts"]["Cover"]["tolerances"]
        clear[1]["tol"] = 0.3
        write(pdir, "tolerances.json", tol)
        write(pdir, "checks.json", json.load(open(os.path.join(FIX, "checks.json"))) + [
            {"id": "screws-floating", "type": "joint_fit", "a": "Cover.holes(d=5.5)", "b": "Housing.holes(d=4.2)",
             "mount": "floating"}])
        err, txt, _ = c.tool("build", {"project": "stacklab", "views": []})
        check("joint_fit: ⌀0.3 + ⌀0.25 is more than the fixed M5 leaves (⌀0.5)",
              re.search(r"✗ cover-screws\s+joint_fit\s+⌀0\.3 \+ ⌀0\.25 = ⌀0\.55 \(≤ ⌀0\.5\).*✗ the zones need more than the "
                        r"screw clearance leaves", txt), txt)
        check("…a floating mount on tapped holes is an error that says to use fixed (the screw comes from the spec)",
              re.search(r"✗ screws-floating\s+joint_fit\s+error\s+mount floating needs clearance holes in both parts, but "
                        r"Housing\.holes\(d=4\.2\) are smaller than the M5 screw: use mount fixed", txt), txt)
        del clear[1]
        write(pdir, "tolerances.json", tol)
        err, txt, _ = c.tool("build", {"project": "stacklab", "views": []})
        check("joint_fit: holes left to the general tolerance count as its ⌀ zone (ISO 2768-m ±0.3 on x and y → ⌀0.849)",
              re.search(r"✗ cover-screws\s+joint_fit\s+⌀0\.849 \+ ⌀0\.25 = ⌀1\.099 \(≤ ⌀0\.5\).*Cover\.holes\(d=5\.5\) on the "
                        r"general tolerance ISO 2768-m: ±0\.3 on x \(50 mm from the edge\) and ±0\.3 on y", txt), txt)
        write(pdir, "tolerances.json", tol_text)
        shutil.copyfile(os.path.join(FIX, "checks.json"), os.path.join(pdir, "checks.json"))

        print("tolerance sources (§5.2) and methods (§5.3)")
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "links": [
            {"part": "Bearing", "from": "Bearing.face(+Z)", "to": "Bearing.face(-Z)"}, "Housing.depth", SPIGOT]})
        check("a bought-out bearing without an entry: its width from ISO 492 (608: 7 0/−0.12)", not err
              and re.search(r" 1  Bearing\s+face\(\+Z\) → face\(-Z\)\s+-7\.000  0/-0\.12\s+ISO 492 normal \(608 width\)", txt)
              and "worst case 0.100 … 0.470" in txt, txt)
        err, txt, _ = stackup({"stack": "end-play", "method": "monte_carlo"})
        m = re.search(r"Monte Carlo (\d\.\d{3}) … (\d\.\d{3}) \(0\.135 … 99\.865 %, 100000 samples\)  ≈ (\d+) % above 0\.3", txt)
        check("Monte Carlo on request: 100 000 samples, agreeing with RSS (≈ 35 % above, 0.166 … 0.404 ± 0.01)",
              not err and m and abs(float(m.group(1)) - 0.166) < 0.01 and abs(float(m.group(2)) - 0.404) < 0.01
              and m.group(3) in ("34", "35", "36") and "Monte Carlo ✗" in txt.splitlines()[0], txt)
        tol = json.loads(tol_text)
        tol["parts"]["Bearing"]["tolerances"].append({"id": "od", "type": "size", "feature": "Bearing.bosses(d=22)",
                                                      "tol": "0/-0.009", "source": "ISO 492 normal"})
        tol["parts"]["Housing"]["tolerances"].append({"id": "top-prof", "type": "surface_profile",
                                                      "feature": "Housing.face(+Z)", "tol": 0.1, "datums": "A"})
        tol["stacks"].update({
            "seat-fit": {"direction": "+X", "gap": ["Bearing.bosses(d=22)", "Housing.holes(d=22)"], "links": [
                {"entry": "Housing.fit-22", "radius": True}, {"entry": "Bearing.od", "radius": True}]},
            "height": {"direction": "+Z", "gap": ["Housing.face(-Z)", "Cover.face(+Z)"], "links": [
                "Housing.top-prof", {"id": "plate", "part": "Cover", "from": "Cover.datum(A)", "to": "Cover.face(+Z)",
                                     "tol": "±0.05"}]}})
        write(pdir, "tolerances.json", tol)
        err, txt, _ = stackup({"stack": "seat-fit", "target": [0, 0.02], "save": False})
        check("a radial stack: the H7 fit model.py records and the bearing's OD, each halved (\"radius\": true)",
              not err and re.search(r" 1  Bearing\s+Ø22 \+X → axis\s+-11\.000  0/-0\.0045\s+Bearing\.od \(ISO 492 normal\) ÷ 2",
                                    txt)
              and re.search(r" 2  Housing\s+axis → Ø22 \+X\s+\+11\.000  \+0\.0105/0\s+Housing\.fit-22 \(H7, fit from "
                            r"model\.py\) ÷ 2", txt)
              and "chain closes ✓ (model gap 0.000)" in txt and "worst case 0.000 … 0.015   ✓" in txt, txt)
        err, txt, _ = stackup({"stack": "height", "save": False})
        check("a geometric zone contributes ±t/2: the top's profile 0.1 to datum A, located from the datum",
              not err and re.search(r" 1  Housing\s+datum\(A\) → face\(\+Z\)\s+\+30\.000  ±0\.05\s+Housing\.top-prof "
                                    r"\(⌓ 0\.1, ±0\.05\)", txt)
              and "chain closes ✓ (model gap 36.000)" in txt and "worst case 35.900 … 36.100" in txt, txt)
        err, txt, _ = stackup({"direction": "+Z", "gap": ["Housing.face(-Z)", "Cover.face(+Z)"], "links": [
            {"entry": "Housing.top-prof", "from": "Housing.face(-Z)", "to": "Housing.face(+Z)"},
            {"part": "Cover", "from": "Cover.datum(A)", "to": "Cover.face(+Z)", "tol": "±0.05", "cp": 1.33}]})
        check("…an entry's features picked with from/to, and a link's own Cp shows in the RSS line", not err
              and re.search(r" 1  Housing\s+face\(-Z\) → face\(\+Z\)\s+\+30\.000  ±0\.05\s+Housing\.top-prof", txt)
              and "worst case 35.900 … 36.100" in txt and re.search(r"RSS ±3σ\s+\S+ … \S+", txt), txt)
        write(pdir, "tolerances.json", tol_text)

        print("auto: the chain from the contacts")
        err, txt, _ = stackup({"direction": "+Z", "gap": GAP, "auto": True, "target": [0.05, 0.3]})
        check("auto proposes the shortest chain through the contacts, naming the scheme's entries",
              not err and "auto       Bearing.width · Housing.depth · Cover [datum(A) → face(-Z)]  (the shortest chain "
              "through the contacts along +Z)" in txt and "worst case 0.100 … 0.470   ✗ above 0.3" in txt
              and "chain closes ✓ (model gap 0.200)" in txt, txt)
        apdir = os.path.join(home, "ambig")
        os.makedirs(apdir)
        write(apdir, "model.py", AMBIG_MODEL)
        write(apdir, "project.json", {"name": "ambig", "process": "cnc"})
        err, txt, _ = c.tool("stackup", {"project": "ambig", "stack": "pin", "direction": "+Z",
                                         "gap": ["Pin.face(+Z)", "Lid.face(-Z)"], "auto": True})
        check("two chains as short: auto lists both, ready to pass as links, and saves nothing",
              not err and "auto: 2 chains through the contacts are as short — none chosen" in txt
              and " 1  Pin [face(+Z) → face(-Z)] · BlockA [face(-Z) → face(+Z)]" in txt
              and " 2  Pin [face(+Z) → face(-Z)] · BlockB [face(-Z) → face(+Z)]" in txt
              and 'links=[{"part": "Pin", "from": "Pin.face(+Z)", "to": "Pin.face(-Z)"}' in txt
              and not os.path.exists(os.path.join(apdir, "tolerances.json")), txt)
        err, txt, _ = c.tool("stackup", {"project": "ambig", "stack": "pin", "direction": "+Z",
                                         "gap": ["Pin.face(+Z)", "Lid.face(-Z)"], "links": [
                                             {"part": "Pin", "from": "Pin.face(+Z)", "to": "Pin.face(-Z)", "tol": "±0.05"},
                                             {"part": "BlockA", "from": "BlockA.face(-Z)", "to": "BlockA.face(+Z)"}]})
        saved = json.load(open(os.path.join(apdir, "tolerances.json"))) if os.path.isfile(
            os.path.join(apdir, "tolerances.json")) else {}
        check("one of them as links: the chain closes through the base and lid the parts stand on, and without a "
              "tolerances.json the stack creates one", not err and "chain closes ✓ (model gap 3.000)" in txt
              and saved.get("stacks", {}).get("pin", {}).get("links", [None])[0] == "Pin.pin-1"
              and saved["parts"]["Pin"]["tolerances"][0]["tol"] == "±0.05", (txt, saved))
        err, txt, _ = c.tool("stackup", {"project": "ambig", "direction": "+Z", "gap": ["Pin.face(+Z)",
                                                                                      "Floater.face(-Z)"], "auto": True})
        check("…and parts that touch nothing on the way: no chain", err and "auto: no chain of parts touching along +Z "
              "joins Pin to Floater" in txt, txt)

        print("save: inline tolerances move into the scheme; the allocation applied passes the checks")
        err, txt, _ = stackup({"stack": "end-play", "links": ["Bearing.width", "Housing.depth",
                                                              dict(SPIGOT, tol="±0.02")]})
        now = open(os.path.join(pdir, "tolerances.json")).read()
        sj = json.loads(now)
        cover = {e["id"]: e for e in sj["parts"]["Cover"]["tolerances"]}
        check("the spigot's ±0.02 becomes the entry Cover.spigot (source: the stack), linked by name", not err
              and "saved      tolerances.json stacks.end-play · Cover.spigot ±0.02 moved into the scheme" in txt
              and cover.get("spigot") == {"id": "spigot", "type": "size", "between": ["Cover.datum(A)", "Cover.face(-Z)"],
                                          "tol": "±0.02", "source": "stack end-play"}
              and sj["stacks"]["end-play"]["links"] == ["Bearing.width", "Housing.depth", "Cover.spigot"], (txt, now))
        check("…the file's layout is kept (the Housing part as written) and the old one backed up",
              tol_text.split('"Cover"')[0] == now.split('"Cover"')[0]
              and glob.glob(os.path.join(pdir, ".history", "backups", "tolerances.json.*.bak")), now)
        write(pdir, "tolerances.json", now.replace('"between": ["Housing.face(+Z, at=-10.2)", "Housing.face(+Z)"],\n'
                                                   '         "tol": "+0.05/0"',
                                                   '"between": ["Housing.holes(d=22).floor", "Housing.face(+Z)"],\n'
                                                   '         "tol": "±0.035", "source": "stack end-play"'))
        pj = json.load(open(os.path.join(pdir, "params.json")))
        pj["bore_depth"]["value"] = 10.12
        write(pdir, "params.json", pj)
        err, txt, _ = c.tool("build", {"project": "stacklab", "views": []})
        check("the allocation applied (IT10, bore 10.12 deep): every check passes, in a new revision", not err
              and "· checks 3/3 ·" in txt.splitlines()[0] and rev_of(txt) != rev1
              and re.search(r"✓ end-play\s+stackup\s+0\.065 … 0\.295 mm", txt)
              and re.search(r"✓ end-play-rss\s+stackup\s+≈ ", txt) and re.search(r"✓ cover-screws\s+joint_fit", txt), txt)
        err, txt, _ = c.tool("measure", {"project": "stacklab", "a": "Housing.holes(d=22).floor"})
        check("the floor selector follows the depth: the seat's floor is now at z −10.12", not err
              and "plane normal +Z through (0.00, 0.00, -10.12)" in txt and "(floor)" in txt, txt)
        err, txt, _ = c.tool("measure", {"project": "stacklab", "a": "Housing.face(+Z, at=-10.2)"})
        check("…where the coordinate reference no longer finds a face", "✗" in txt and "no planar face facing +Z" in txt,
              txt)
        err, txt, _ = c.tool("measure", {"project": "stacklab", "a": "Housing.holes(d=12).floor"})
        check("…and a Ø that runs out of the part has no floor", "✗" in txt and "no flat floor" in txt, txt)
        err, txt, _ = stackup({"stack": "end-play"})
        check("the stack-up now: worst case ✓ · RSS ✓, 0.065 … 0.295", not err
              and txt.startswith("STACKUP end-play  along +Z") and "worst case ✓ · RSS ✓  (0.05 … 0.3)" in txt
              and "worst case 0.065 … 0.295   ✓" in txt
              and re.search(r" 2  Housing\s+holes\(d=22\)\.floor → face\(\+Z\)\s+\+10\.120  ±0\.035", txt), txt)
        err, txt, _ = c.tool("release", {"project": "stacklab", "drawings": "none"}, timeout=900)
        check("…and release goes through", not err and txt.startswith("RELEASE stacklab"), txt[:600])

        print("no tolerances.json")
        ppdir = os.path.join(home, "plain")
        shutil.copytree(FIX, ppdir, ignore=shutil.ignore_patterns("tolerances.json"))
        err, txt, _ = c.tool("stackup", {"project": "plain", "direction": "+Z", "gap": GAP, "links": [
            {"part": "Bearing", "from": "Bearing.face(+Z)", "to": "Bearing.face(-Z)"},
            {"part": "Housing", "from": "Housing.holes(d=22).floor", "to": "Housing.face(+Z)"},
            {"part": "Cover", "from": "Cover.face(-Z, contains=[25, 0, 0])", "to": "Cover.face(-Z)"}]})
        check("inline links work without a scheme (general tolerance ISO 2768-m, the bearing table)", not err
              and "ISO 2768-m at 10.2 mm  ⚠ not specified" in txt and "ISO 492 normal (608 width)" in txt
              and "chain closes ✓" in txt and not os.path.exists(os.path.join(ppdir, "tolerances.json")), txt)
        err, txt, _ = c.tool("build", {"project": "plain", "views": []})
        check("…a stackup check there says where stacks go; joint_fit still runs on the general tolerance", not err
              and re.search(r"✗ end-play\s+stackup\s+error\s+no tolerances\.json: stacks go under \"stacks\"", txt)
              and re.search(r"✗ cover-screws\s+joint_fit\s+⌀0\.849 \+ ⌀0\.849", txt), txt)
        c.close()
        check("(the first run, for the record)", bool(first), "")
        print("\n" + first)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    print("\n%d failure(s)" % len(fails) if fails else "\nall checks passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
