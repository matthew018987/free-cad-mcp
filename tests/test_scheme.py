#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""M6.2, the tolerancing scheme in the loop: tolerances.json resolved against a real build
(tests/fixtures/gdtlab/, parts with known features):

  Housing  60 × 60 × 30 (z −30 … 0), Ø22 H7 bore (FcFit), 4× M5 tapped Ø4.2 ↧10, a pocket floor at z −8
  Cover    60 × 60 × 8 (z 0 … 8), 4× M5 clearance normal Ø5.5
  Shaft    fc.turned Ø20 / Ø12 k6 / Ø8 (FcFits)
  Bearing  bought-out 608 envelope

- tolerances.json (all ✓): the report section, inspect(level="tolerances") with the implicit fits,
  Part.datum(A) in measure and checks, the tolerance capability in check_manufacturing and its
  dfm.capability override, the revision moving when only tolerances.json changes;
- bad_tolerances.json: every rule triggered at least once, the build still ✓;
- no tolerances.json: nothing changes.

    python3 tests/test_scheme.py
"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mcp_client import Client, check, fails  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "gdtlab")

# every rule a finding can name: tolerancing.check_entry / check_scheme, and the build's own (scheme.py)
RULES = ["size-on-fos", "envelope", "class-case", "ra-series", "applies-to", "datums", "datum-defined", "datum-axis",
         "datum-modifier", "self-datum", "material", "projected", "all-around", "zone", "tol-size", "joint",
         "duplicate-id", "hierarchy", "fit-ra", "datum-form",
         "part", "datum-letter", "datum-ref", "datum-kind", "entry", "ref", "class-step", "fit-model", "bought-out",
         "general-surface"]


def write(pdir, name, data):
    with open(os.path.join(pdir, name), "w") as fh:
        json.dump(data, fh, indent=1) if not isinstance(data, str) else fh.write(data)


def main():
    home = os.path.realpath(tempfile.mkdtemp(prefix="fcmcp-m62-"))
    try:
        pdir = os.path.join(home, "gdtlab")
        shutil.copytree(FIX, pdir, ignore=shutil.ignore_patterns("bad_tolerances.json"))
        plain = os.path.join(home, "plain")
        shutil.copytree(FIX, plain, ignore=shutil.ignore_patterns("*tolerances.json"))
        c = Client(home)
        c.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        tools = {t["name"]: t for t in c.rpc("tools/list")["result"]["tools"]}
        check("inspect takes level=tolerances", "tolerances" in
              tools["inspect"]["inputSchema"]["properties"]["level"]["enum"], tools["inspect"]["inputSchema"])

        print("no tolerances.json: nothing changes")
        err, txt, _ = c.tool("build", {"project": "plain", "views": []})
        check("the build reports no tolerances section and no count", not err and "BUILD ✓" in txt
              and "tolerances" not in txt, txt)
        rep = json.load(open(os.path.join(plain, ".history", "r0001", "report.json")))
        check("…and report.json has none", rep.get("tolerances") is None, rep.get("tolerances"))
        err, txt, _ = c.tool("inspect", {"project": "plain", "level": "tolerances"})
        check("inspect(level=tolerances) says where the scheme goes", err and "no tolerances.json" in txt
              and "guide(topic='tolerancing')" in txt, txt)
        err, txt, _ = c.tool("measure", {"project": "plain", "a": "Housing.datum(A)", "b": "Housing.face(+Z)"})
        check("Part.datum(A) without a scheme: ✗ saying where datums are defined", "✗" in txt and "Housing has no datums in "
              "tolerances.json" in txt and "parts.Housing" in txt, txt)

        print("tolerances.json: every entry resolves")
        err, txt, _ = c.tool("build", {"project": "gdtlab", "views": []})
        check("build ✓ with the count in its header: 11 entries (9 written + 2 fits from model.py)",
              not err and re.search(r"BUILD ✓ .*· tolerances 11/11\)", txt), txt)
        check("the section: the general tolerance and surface, a line per part with its datums and counts",
              "tolerances  (tolerances.json · general ISO 2768-mK · Ra 3.2)" in txt
              and re.search(r"Housing\s+datums A face\(-Z\) · B Ø22 bore\s+6 ✓", txt)
              and re.search(r"Cover\s+datums A face\(-Z\)\s+2 ✓", txt)
              and re.search(r"Shaft\s+datums A Ø12 shaft\s+2 ✓", txt) and re.search(r"Bearing\s+bought-out\s+1 ✓", txt)
              and "✗" not in txt.split("tolerances  (")[1] and "⚠" not in txt.split("tolerances  (")[1], txt)
        rep = json.load(open(os.path.join(pdir, ".history", "r0001", "report.json")))
        tol = rep.get("tolerances") or {}
        hs = (tol.get("parts") or {}).get("Housing") or {}
        check("report.json: the resolved scheme (no problems, datums, entries with their text and features)",
              tol.get("problems") == 0 and hs.get("datums", {}).get("B", {}).get("kind") == "hole"
              and any(e["id"] == "fit-22" and e["implicit"] and e["text"] == "⌀22 H7 Ⓔ (+0.021/0)"
                      for e in hs.get("entries", [])), tol)
        check("the snapshot of the revision keeps tolerances.json",
              os.path.isfile(os.path.join(pdir, ".history", "r0001", "tolerances.json")), "")

        err, txt, _ = c.tool("inspect", {"project": "gdtlab", "level": "tolerances"})
        check("inspect: datums in full (face -Z 60 × 60 at z −30 · B Ø22 bore, axis +Z)",
              not err and "datums A face -Z 60 × 60 at z −30 · B Ø22 bore, axis +Z" in txt, txt)
        check("…every entry with its text, feature and source",
              re.search(r"✓ seat-perp\s+⟂ ⌀0\.02 \| A\s+Ø22 bore", txt)
              and re.search(r"✓ depth\s+8 ±0\.05\s+face\(\+Z\) ↔ face\(\+Z, at=-8\), 8 apart\s+pocket depth", txt)
              and re.search(r"✓ m5-tapped\s+⌖ ⌀0\.25 Ⓟ8 \| A \| B\s+4× M5 tapped holes\s+fixed M5", txt)
              and re.search(r"✓ m5-clear\s+⌖ ⌀0\.25 Ⓜ \| A\s+4× M5 clearance normal holes", txt)
              and re.search(r"✓ width\s+7 0/-0\.12\s+face\(-Z\) ↔ face\(\+Z\), 7 apart\s+ISO 492", txt), txt)
        check("…and the fits model.py recorded, as size entries with Ⓔ: Ø22 H7 (fc.holes), Ø12 k6 (fc.turned)",
              re.search(r"✓ fit-22\s+⌀22 H7 Ⓔ \(\+0\.021/0\)\s+Ø22 bore, axis \+Z\s+fit from model\.py \(Bore 'Ø22 H7'\)",
                        txt)
              and re.search(r"✓ fit-12\s+⌀12 k6 Ⓔ \(\+0\.012/\+0\.001\)\s+Ø12 shaft.*fc\.turned step Ø12 k6", txt)
              and "Shaft  turning  general ISO 2768-mK" in txt and "Bearing  bought-out  1 ✓" in txt, txt)

        print("Part.datum(A) as a reference")
        err, txt, _ = c.tool("measure", {"project": "gdtlab", "a": "Housing.datum(A)", "b": "Housing.face(+Z)"})
        check("measure datum A ↔ the top face: 30 apart, named as the datum", not err and "Housing.datum(A)" in txt
              and re.search(r"30\.000?", txt), txt)
        err, txt, _ = c.tool("measure", {"project": "gdtlab", "a": "Housing.datum(B)", "b": "Shaft.datum(A)"})
        check("…axes: the Ø22 bore (Housing B) and the Ø12 seat (Shaft A), 100 apart", not err
              and re.search(r"100\.000?", txt), txt)
        err, txt, _ = c.tool("measure", {"project": "gdtlab", "a": "Housing.datum(C)"})
        check("an undefined letter: ✗ naming the ones there are", "✗" in txt and "datum C is not defined on Housing in "
              "tolerances.json (it has A, B)" in txt, txt)
        write(pdir, "checks.json", [{"id": "A-par", "type": "parallel", "a": "Housing.datum(A)", "b": "Housing.face(+Z)",
                                     "max_angle": 0.01},
                                    {"id": "A-top", "type": "distance", "a": "Housing.datum(A)",
                                     "b": "Housing.face(+Z)", "min": 29.9, "max": 30.1}])
        err, txt, _ = c.tool("build", {"project": "gdtlab", "views": []})
        check("checks.json takes Part.datum(A) too", not err and re.search(r"✓ A-par\s+parallel", txt)
              and re.search(r"✓ A-top\s+distance", txt), txt)

        print("check_manufacturing: what the tolerances cost")
        err, txt, _ = c.tool("check_manufacturing", {"project": "gdtlab"})
        check("precision requirements are info lines naming the typical value: flatness 0.02 over 60 mm, Ra 1.6, "
              "the H7 fit (IT8 standard)",
              not err and "A-flat ⏥ 0.02 on face(-Z): tighter than typical CNC milling (0.05 per 100 mm): precision work"
              in txt and "seat-Ra √ Ra 1.6 on Ø22 bore: tighter than typical CNC milling (Ra 3.2)" in txt
              and "fit-22 ⌀22 H7 Ⓔ (+0.021/0) on Ø22 bore: tighter than typical CNC milling (IT8)" in txt, txt)
        check("…standard ones say nothing (⌀0.25 positions, depth ±0.05)", "m5-tapped" not in txt
              and "m5-clear" not in txt and "depth 8" not in txt, txt)
        check("…a count per part, the turned shaft judged as turning, the bought-out bearing not at all",
              "6 of 6 toleranced characteristics are tighter than the general tolerance ISO 2768-mK" in txt
              and "collar-runout ↗ 0.02 | A on Ø20 shaft: tighter than typical CNC turning (0.03)" in txt
              and "Bearing" not in txt, txt)
        tolj = json.load(open(os.path.join(pdir, "tolerances.json")))
        tolj["parts"]["Housing"]["tolerances"][0]["tol"] = 0.004
        write(pdir, "tolerances.json", tolj)
        err, txt, _ = c.tool("check_manufacturing", {"project": "gdtlab"})
        check("flatness 0.004: beyond milling, needs grinding or lapping (a warning)", not err
              and "⚠ A-flat ⏥ 0.004 on face(-Z): beyond typical CNC milling (0.01 per 100 mm at best): needs grinding "
              "or lapping" in txt and "⚠ Housing — cnc: review the warnings" in txt, txt)
        proj = json.load(open(os.path.join(pdir, "project.json")))
        write(pdir, "project.json", dict(proj, dfm={"capability": {"form": [0.001, 0.0005, "lapping"]}}))
        err, txt, _ = c.tool("check_manufacturing", {"project": "gdtlab"})
        check("project.json dfm.capability overrides the table (this shop laps: 0.004 is standard)", not err
              and "A-flat" not in txt, txt)
        write(pdir, "project.json", proj)

        print("revisions: tolerances.json is a design input")
        err, txt, _ = c.tool("build", {"project": "gdtlab", "views": []})
        rev = re.search(r"BUILD . +gdtlab +(r\d+)", txt).group(1)
        err, txt2, _ = c.tool("build", {"project": "gdtlab", "views": []})
        check("unchanged inputs: the same revision", "inputs unchanged — still %s" % rev in txt2, txt2)
        tolj["parts"]["Housing"]["tolerances"][0]["tol"] = 0.01
        write(pdir, "tolerances.json", tolj)
        err, txt3, _ = c.tool("build", {"project": "gdtlab", "views": []})
        rev3 = re.search(r"BUILD . +gdtlab +(r\d+)", txt3).group(1)
        snap = json.load(open(os.path.join(pdir, ".history", rev3, "tolerances.json")))
        check("only tolerances.json changed: a new revision, its snapshot holding the new value", rev3 != rev
              and "still" not in txt3 and snap["parts"]["Housing"]["tolerances"][0]["tol"] == 0.01, (rev, rev3, txt3))

        print("bad_tolerances.json: every rule")
        shutil.copyfile(os.path.join(FIX, "bad_tolerances.json"), os.path.join(pdir, "tolerances.json"))
        write(pdir, "checks.json", [])
        write(pdir, "project.json", dict(proj, parts=dict(proj["parts"], Cover={"general_surface": "Rz 6.3"})))
        err, txt, _ = c.tool("build", {"project": "gdtlab", "views": []})
        check("a bad scheme never stops the build: BUILD ✓ with the tolerance count ✗", not err
              and re.search(r"BUILD ✓ .*· tolerances \d+/\d+ ✗\)", txt), txt.splitlines()[0])
        check("…the file-level problem with its likely meaning, and every problem listed under its part",
              "✗ unknown key 'stack' in tolerances.json (did you mean 'stacks'?)" in txt
              and re.search(r"✗ dia-plane\s+⟂ ⌀0\.05 \| A\s+a ⌀ zone needs an axis", txt)
              and "✗ no part Housng in the build — did you mean Housing?" in txt, txt)
        err, txt, _ = c.tool("inspect", {"project": "gdtlab", "level": "tolerances"})
        seen = set(re.findall(r"\(([a-z-]+)\)$", txt, re.M))
        missing = [r for r in RULES if r not in seen]
        check("inspect names the rule behind each finding: all %d rules are triggered" % len(RULES), not missing,
              "missing: %s\n%s" % (missing, txt))
        check("the joint rule: ⌀0.8 Ⓜ on M5 normal clearance holes is more than a floating screw allows (⌀0.5)",
              "⌀0.8 Ⓜ is more than a floating M5 screw allows in ⌀5.5 normal clearance holes (⌀0.5 = 5.5 − 5)" in txt,
              txt)
        check("the model's fit is the authority: k5 on the k6 seat is ✗ and names where k6 comes from",
              "the model makes this Ø12 shaft k6 (fc.turned step Ø12 k6); this entry says k5" in txt, txt)
        check("a general surface that is not an Ra is ✗ on its part, which keeps its general tolerance",
              "✗ a general surface is written 'Ra 3.2' (µm, ISO 21920-1), got 'Rz 6.3' (general-surface)" in txt
              and "Cover  cnc  general ISO 2768-mK  " in txt, txt)
        check("one face named two ways is one feature: seat-Ra on datum(B) sees the bore's H7 fit",
              re.search(r"⚠ seat-Ra\s+√ Ra 3\.2\s+Ø22 bore", txt) and "Ra 3.2 on the H7 fit" in txt, txt)
        write(pdir, "tolerances.json", "{\"parts\": ")
        err, txt, _ = c.tool("build", {"project": "gdtlab", "views": []})
        check("a tolerances.json that is not JSON: ✗ in the section, the build still ✓", not err and "BUILD ✓" in txt
              and "✗ tolerances.json is not valid JSON" in txt, txt)
        c.close()
    finally:
        shutil.rmtree(home, ignore_errors=True)
    print("\n%d failure(s)" % len(fails) if fails else "\nall checks passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
