#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""server/processes.py, the process registry (roadmap F1): every entry has every field, well formed;
aliases resolve; the handlers it names exist; the tool-schema enums, create_project's templates and the
standards tables are read from it. Stdlib only, no FreeCAD.

    python3 tests/test_processes.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "server")
sys.path.insert(0, HERE)
sys.path.insert(0, SERVER)
from mcp_client import check, fails  # noqa: E402
import freecad_mcp as fm  # noqa: E402
import processes as P  # noqa: E402
import standards  # noqa: E402


def source(module):
    with open(os.path.join(SERVER, module + ".py")) as fh:
        return fh.read()


def enums(schema, path=""):
    """(path, enum) of every "process" property in a tool's input schema."""
    out = []
    for k, v in (schema.get("properties") or {}).items():
        if k == "process" and "enum" in v:
            out.append((path + k, v["enum"]))
        if isinstance(v, dict) and v.get("type") == "object":
            out += enums(v, path + k + ".")
    return out


def main():
    formats = re.search(r"^ALL_FORMATS = \(([^)]*)\)", source("manufacture"), re.M)
    all_formats = set(re.findall(r'"(\w+)"', formats.group(1))) if formats else set()
    check("the registry is not empty and its ids are its keys, in order",
          P.PROCESSES and P.IDS == tuple(P.PROCESSES) and all(p.get("id") == k for k, p in P.PROCESSES.items()),
          P.IDS)
    for pid, p in P.PROCESSES.items():
        missing = [f for f in P.FIELDS if f not in p]
        extra = sorted(set(p) - set(P.FIELDS))
        check("%s has every field (and no other)" % pid, not missing and not extra, (missing, extra))
        if missing:
            continue
        check("%s: family is one of %s" % (pid, ", ".join(P.FAMILIES)), p["family"] in P.FAMILIES, p["family"])
        check("%s: label, name and words are text" % pid,
              all(isinstance(p[k], str) and p[k].strip() for k in ("label", "name", "words")))
        m = p["material"]
        check("%s: default material has a name and a density > 0" % pid,
              isinstance(m, dict) and set(m) == {"name", "density_g_cm3"} and str(m["name"]).strip()
              and m["density_g_cm3"] > 0, m)
        check("%s: min_wall is a number ≥ 0" % pid, isinstance(p["min_wall"], (int, float)) and p["min_wall"] >= 0)
        check("%s: rules are text with every placeholder filled" % pid,
              p["rules"] and all(isinstance(r, str) and r.strip() and "{" not in r for r in p["rules"]), p["rules"])
        check("%s: release formats are export formats" % pid,
              p["release_formats"] and set(p["release_formats"]) <= all_formats, (p["release_formats"], all_formats))
        check("%s: needs_drawing is a bool" % pid, isinstance(p["needs_drawing"], bool))
        check("%s: general tolerance is text" % pid, isinstance(p["general_tolerance"], str) and p["general_tolerance"])
        check("%s: general surface is None or an Ra in the preferred series" % pid,
              p["general_surface"] is None or p["general_surface"] in standards.RA_SERIES, p["general_surface"])
        cap = p["capability"]
        check("%s: capability has every kind, each (standard, premium, operation)" % pid,
              isinstance(cap, dict) and set(cap) == set(standards.CAPABILITY_KINDS)
              and all(len(v) == 3 and v[0] > 0 and v[1] > 0 and (v[2] is None or isinstance(v[2], str))
                      for v in cap.values()), cap)
        check("%s: drawing style is None, plate or turned" % pid, p["drawing_style"] in (None, "plate", "turned"))
        t = p["template"]
        check("%s: template has %s" % (pid, ", ".join(P.TEMPLATE_KEYS)),
              isinstance(t, dict) and set(t) == set(P.TEMPLATE_KEYS), t)
        check("%s: template names a starter model and exports known formats" % pid,
              t.get("scaffold") in fm.STARTERS and set(t.get("exports") or ["?"]) <= all_formats
              and t.get("clearance_mm", 0) > 0
              and (t.get("hole_compensation_mm") is None or t["hole_compensation_mm"] > 0), t)
        s = p["send"]
        check("%s: send has %s, files given" % (pid, ", ".join(P.SEND_KEYS)),
              isinstance(s, dict) and set(s) == set(P.SEND_KEYS) and s.get("files"), s)
        h = p["handlers"]
        check("%s: handlers has %s" % (pid, ", ".join(P.HANDLER_KINDS)),
              isinstance(h, dict) and set(h) == set(P.HANDLER_KINDS), h)
        for kind, name in sorted((h or {}).items()):
            if name is None:
                check("%s: %s handler is a placeholder (None) until it lands" % (pid, kind), kind != "dfm")
                continue
            mod, _, fn = name.rpartition(".")
            ok = os.path.isfile(os.path.join(SERVER, mod + ".py")) and re.search(
                r"^def %s\(ctx\):" % re.escape(fn), source(mod), re.M)
            check("%s: %s handler %s exists (def %s(ctx) in server/%s.py)" % (pid, kind, name, fn, mod), bool(ok))

    # aliases
    seen = {}
    for pid, p in P.PROCESSES.items():
        for a in p.get("aliases", ()):
            seen.setdefault(a, []).append(pid)
    check("aliases are lower case without spaces or dashes, and none is an id or claimed twice",
          all(a == a.lower() and not re.search(r"[\s-]", a) and a not in P.PROCESSES and len(v) == 1
              for a, v in seen.items()), seen)
    check("resolve maps ids and aliases to the id",
          all(P.resolve(pid) == pid for pid in P.IDS) and all(P.resolve(a) == v[0] for a, v in seen.items()))
    check("resolve ignores case, spaces and dashes, and keeps an unknown name",
          (P.resolve("Sheet-Metal"), P.resolve("LATHE"), P.resolve(" mill "), P.resolve("Die Cast"), P.resolve(None))
          == ("sheet", "turning", "cnc", "diecast", ""))
    check("the default process is a registered one", P.DEFAULT in P.IDS)
    check("lookups: an unknown id has no entry, family or field",
          P.get("diecast") is None and P.family("diecast") is None and P.field("diecast", "label", "?") == "?"
          and P.handler("diecast", "dfm") is None and P.hole_compensation("cnc") is None)
    check("ids() filters by family and drawing",
          set(P.ids("print")) | set(P.ids(needs_drawing=True)) == set(P.IDS)
          and not set(P.ids("print")) & set(P.ids(needs_drawing=True)))

    # every reader of the registry
    found = [(t["name"], path, e) for t in fm.TOOLS for path, e in enums(t.get("inputSchema") or {})]
    check("every tool schema's process enum is generated from the registry (registry or sorted order)",
          found and all(e in (list(P.IDS), sorted(P.IDS)) for _, _, e in found), found)
    check("the tools with a process enum: create_project, lookup_standard, drawing, check_manufacturing, release",
          sorted(set(n for n, _, _ in found)) == sorted(["check_manufacturing", "create_project", "drawing",
                                                         "lookup_standard", "release"]), found)
    look = fm.TOOLS_BY_NAME["lookup_standard"]["description"]
    check("lookup_standard's description lists the processes from the registry",
          "process=%s → design rules" % "|".join("'%s'" % p for p in P.IDS) in look)
    check("create_project's scaffolds and materials are the registry's",
          list(fm.SCAFFOLDS) == list(P.IDS) and fm.MATERIALS == P.table("material")
          and all(fm.SCAFFOLDS[p][2] == P.PROCESSES[p]["template"]["summary"] for p in P.IDS))
    check("standards re-exports the registry's MIN_WALL, PROCESS_RULES and CAPABILITY",
          standards.MIN_WALL == P.table("min_wall") and standards.PROCESS_RULES == P.table("rules")
          and standards.CAPABILITY == P.table("capability"))
    hard = []
    for mod in ("freecad_mcp", "manufacture", "standards", "tolerancing", "drawing_worker", "worker", "fclib",
                "scheme"):
        for i, line in enumerate(source(mod).splitlines(), 1):
            if re.search(r'(in|enum"?:?) [(\[]"(fdm|sla|cnc|turning|laser|sheet)", "(fdm|sla|cnc|turning|laser|sheet)"',
                         line):
                hard.append("%s.py:%d %s" % (mod, i, line.strip()))
    check("no hard-coded list of processes is left in the server modules", not hard, "\n".join(hard))
    print("\n%d failure(s)" % len(fails) if fails else "\nall checks passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
