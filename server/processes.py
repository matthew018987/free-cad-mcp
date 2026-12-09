# SPDX-License-Identifier: Apache-2.0
"""
The process registry: one entry per manufacturing process — stdlib only, used by
the MCP server (tool schemas, create_project, release) and by fclib, manufacture,
tolerancing and the drawing worker inside FreeCAD, like standards.py.

A new process is one entry here plus its handlers (a DFM function, and later a
cost model and a simulation), a create_project starter model in freecad_mcp.py,
and its section in the references. Everything else (tool-schema enums, release
formats, drawing rules, notes) reads the entry.

Fields of every entry (FIELDS; tests/test_processes.py checks each one):
  id                 the canonical name, the key of PROCESSES
  aliases            other names users write; resolve() maps them to the id
                     (lower case, without spaces or dashes)
  label              short label in the server's release summary
  name               the process in the release README and BOM
  words              the process in prose ("tighter than typical CNC milling")
  family             one of FAMILIES
  material           default project material: {"name", "density_g_cm3"}
  min_wall           mm; check_manufacturing warns below it (project.json
                     dfm.min_wall_mm overrides it)
  rules              design rules lookup_standard(process=…) lists
  release_formats    the files release exports for a part
  needs_drawing      True when the part ships with a PDF drawing
  general_tolerance  what governs untoleranced sizes: a typical ± for prints
                     (quoted in the release notes), else the ISO 2768 class a
                     tolerance scheme takes; a geometrical class (the K of
                     'ISO 2768-mK') is added to a project's 'ISO 2768-m'
  general_surface    general surface Ra (µm) of the drawing note and the
                     scheme, or None
  capability         what the process holds per tolerance kind (rule, typical
                     job-shop values; project.json dfm.capability overrides):
                     kind → (smallest at standard price, smallest with a price
                     premium, the operation needed below that or None when the
                     process cannot). linear: ± mm · position: zone ⌀ mm ·
                     form, orientation: mm per 100 mm · runout: mm · it: ISO 286
                     grade · ra: µm
  drawing_style      the drawing style the process decides ("plate",
                     "turned"), or None to detect it from the shape
  template           create_project: the starter model ("scaffold", a key of
                     freecad_mcp.STARTERS) and what it is ("summary"), the
                     default clearance (clearance_mm), the project exports, and
                     the diametral hole compensation (hole_compensation_mm, None
                     when the process needs none)
  send               the release README's "Send:" line: the files, what a
                     drawing adds, and a closing note
  handlers           "module.function" names of the process's handlers: dfm
                     (manufacture.dfm calls it with a DfmContext), cost and
                     simulate (None until those land)
"""
import importlib

FAMILIES = ("print", "subtractive", "sheet", "formative", "fabricated")
FIELDS = ("id", "aliases", "label", "name", "words", "family", "material", "min_wall", "rules",
          "release_formats", "needs_drawing", "general_tolerance", "general_surface", "capability",
          "drawing_style", "template", "send", "handlers")
TEMPLATE_KEYS = ("scaffold", "summary", "clearance_mm", "exports", "hole_compensation_mm")
SEND_KEYS = ("files", "drawing", "note")
HANDLER_KINDS = ("dfm", "cost", "simulate")


def _entry(**kw):
    """One registry entry; "{min_wall:g}" in a rule is the entry's minimum wall."""
    kw["rules"] = [r.format(min_wall=kw["min_wall"]) for r in kw["rules"]]
    return kw


PROCESSES = {
    "fdm": _entry(
        id="fdm", aliases=("3dp", "print", "fff"),
        label="3D print (FDM)", name="3D print (FDM)", words="FDM printing", family="print",
        material={"name": "PETG", "density_g_cm3": 1.27},
        min_wall=1.2,
        rules=["holes print 0.1–0.3 mm undersize: fc.holes enlarges clearance and plain Ø holes of fdm parts by "
               "project.json dfm.hole_compensation_mm (create_project sets 0.2; the build warns when it is missing) "
               "— don't add it again by hand (rule)",
               "sliding fit ≈ 0.3–0.4 mm diametral clearance; press fit ≈ 0.05–0.1 interference (rule, test-print)",
               "min wall ≥ {min_wall:g} mm (≈ 3 perimeters at 0.4–0.45 mm) — check_manufacturing warns below "
               "{min_wall:g} mm, or below project.json dfm.min_wall_mm when set; 2 mm+ around screw bosses and "
               "inserts (rule)",
               "overhangs ≤ 45° unsupported; horizontal holes > Ø6 need a teardrop or flat top (rule)",
               "tapped threads in plastic are weak: prefer heat-set inserts or nut traps (rule)",
               "general tolerance ≈ ±0.2 mm; test-print critical fits (rule)"],
        release_formats=["3mf", "stl", "step"], needs_drawing=False,
        general_tolerance="±0.2 mm", general_surface=None,
        capability={"linear": (0.2, 0.1, None), "position": (0.4, 0.2, None), "form": (0.3, 0.15, None),
                    "orientation": (0.3, 0.15, None), "runout": (0.3, 0.15, None), "it": (14, 12, None),
                    "ra": (25, 12.5, None)},
        drawing_style=None,
        template={"scaffold": "part", "summary": "a plate with M3 clearance holes", "clearance_mm": 0.3,
                  "exports": ["step", "3mf"], "hole_compensation_mm": 0.2},
        send={"files": "the 3MF (or STL) to the print service", "drawing": "; the PDF drawing for reference",
              "note": None},
        handlers={"dfm": "manufacture.dfm_print", "cost": None, "simulate": None}),
    "sla": _entry(
        id="sla", aliases=("resin",),
        label="3D print (SLA)", name="3D print (resin/SLA)", words="resin printing", family="print",
        material={"name": "Standard resin", "density_g_cm3": 1.15},
        min_wall=0.8,
        rules=["holes print ~0.05–0.1 undersize: fc.holes enlarges clearance and plain Ø holes of sla parts by "
               "project.json dfm.hole_compensation_mm (create_project sets 0.1; the build warns when it is missing) "
               "— don't add it again by hand (rule)",
               "min wall ≥ {min_wall:g} mm — check_manufacturing warns below {min_wall:g} mm, or below project.json "
               "dfm.min_wall_mm when set; ≥ 1 mm for large unsupported walls (rule)",
               "general tolerance ≈ ±0.1 mm (rule)"],
        release_formats=["3mf", "stl", "step"], needs_drawing=False,
        general_tolerance="±0.1 mm", general_surface=None,
        capability={"linear": (0.1, 0.05, None), "position": (0.2, 0.1, None), "form": (0.15, 0.08, None),
                    "orientation": (0.15, 0.08, None), "runout": (0.15, 0.08, None), "it": (12, 11, None),
                    "ra": (3.2, 1.6, None)},
        drawing_style=None,
        template={"scaffold": "part", "summary": "a plate with M3 clearance holes", "clearance_mm": 0.3,
                  "exports": ["step", "3mf"], "hole_compensation_mm": 0.1},
        send={"files": "the 3MF (or STL) to the resin print service", "drawing": "; the PDF drawing for reference",
              "note": None},
        handlers={"dfm": "manufacture.dfm_print", "cost": None, "simulate": None}),
    "cnc": _entry(
        id="cnc", aliases=("milling", "mill"),
        label="CNC milling", name="CNC milling", words="CNC milling", family="subtractive",
        material={"name": "Aluminium 6061-T6", "density_g_cm3": 2.70},
        min_wall=0.8,
        rules=["internal corner radius ≥ tool radius; vertical internal corners cannot be sharp (rule)",
               "pocket depth ≤ 4 × tool diameter: an R3 corner allows an Ø6 end mill → pocket ≤ 24 deep (rule)",
               "min wall ≥ {min_wall:g} mm in metal — check_manufacturing warns below {min_wall:g} mm, or below "
               "project.json dfm.min_wall_mm when set; thicker in plastics (rule)",
               "untoleranced sizes follow the general tolerance, usually ISO 2768-m: ±0.1 up to 6 mm, ±0.2 6–30, "
               "±0.3 30–120, ±0.5 120–400 (lookup_standard tolerance='m' with d)",
               "use ISO 286 fits for bearing/pin seats (lookup_standard fit='H7/g6' or a single class 'k6' with d)"],
        release_formats=["step"], needs_drawing=True,
        general_tolerance="ISO 2768-mK", general_surface=3.2,
        capability={"linear": (0.05, 0.01, "grinding or jig boring"),
                    "position": (0.1, 0.025, "jig boring and CMM inspection"),
                    "form": (0.05, 0.01, "grinding or lapping"), "orientation": (0.05, 0.01, "grinding"),
                    "runout": (0.05, 0.01, "grinding"), "it": (8, 6, "honing or grinding"),
                    "ra": (3.2, 0.8, "grinding or lapping")},
        drawing_style=None,
        template={"scaffold": "cnc", "summary": "a block with an R3-cornered pocket and M4 tapped holes",
                  "clearance_mm": 0.1, "exports": ["step"], "hole_compensation_mm": None},
        send={"files": "the STEP model",
              "drawing": " and the PDF drawing (the drawing governs tolerances and threads)", "note": None},
        handlers={"dfm": "manufacture.dfm_milled", "cost": None, "simulate": None}),
    "turning": _entry(
        id="turning", aliases=("lathe", "turn"),
        label="CNC turning", name="CNC turning", words="CNC turning", family="subtractive",
        material={"name": "Stainless steel 303", "density_g_cm3": 8.0},
        min_wall=0.8,
        rules=["length/diameter ≤ 3 held in the chuck alone; ≤ 6 with a tailstock centre; longer needs a "
               "steady rest — or shorten / split the part (rule)",
               "internal corners (shoulders) get the tool nose radius 0.2–0.8 mm: model a radius ≥ R0.4, or an "
               "undercut where a mating part must seat against the shoulder (rule)",
               "thread relief / undercut ≥ 1.5 × pitch long (≈ DIN 76) where an external thread runs up to a "
               "shoulder; chamfer the thread start (rule)",
               "chamfer both ends and the outer edge of every step (0.3–0.5 × 45° typical) (rule)",
               "bar stock = next standard bar ≥ finished OD + ~1 mm (e.g. Ø18 bar for Ø16 OD — "
               "lookup via bar_for); cut length ≥ finished length + 3 mm for facing and parting off (rule)",
               "cross holes, flats, slots and keyways are secondary drilling/milling operations — keep them few "
               "(rule)",
               "fits only where needed (bearing seat k6/j6, sliding h6/g6); all else to the general tolerance "
               "(rule)"],
        release_formats=["step"], needs_drawing=True,
        general_tolerance="ISO 2768-mK", general_surface=3.2,
        capability={"linear": (0.05, 0.01, "grinding"), "position": (0.1, 0.025, "jig boring"),
                    "form": (0.02, 0.005, "grinding"), "orientation": (0.05, 0.01, "grinding"),
                    "runout": (0.03, 0.01, "grinding between centres"), "it": (8, 6, "grinding"),
                    "ra": (1.6, 0.4, "grinding or polishing")},
        drawing_style="turned",
        template={"scaffold": "turned", "summary": "a turned collar + shaft (fc.turned) with chamfered ends",
                  "clearance_mm": 0.1, "exports": ["step"], "hole_compensation_mm": None},
        send={"files": "the STEP model",
              "drawing": " and the PDF drawing (the drawing governs diameters, fits and threads)", "note": None},
        handlers={"dfm": "manufacture.dfm_turned", "cost": None, "simulate": None}),
    "laser": _entry(
        id="laser", aliases=("waterjet", "router"),
        label="laser/waterjet", name="laser / waterjet cutting", words="laser cutting", family="sheet",
        material={"name": "Acrylic (PMMA)", "density_g_cm3": 1.19},
        min_wall=0.0,
        rules=["kerf ≈ 0.1–0.2 mm: the cutter offsets the path — draw nominal sizes; adjust only press-fit tabs "
               "and slots (rule)",
               "min hole Ø ≥ material thickness in metal (≥ 0.5 × t in plastics/wood) (rule)",
               "hole edge distance ≥ 1–1.5 × thickness from any edge or other hole (rule)",
               "webs, tabs and slots ≥ material thickness wide (rule)",
               "inside corners come out with the beam radius: add a small relief or radius (≥ 0.5 mm) where a "
               "mating part needs the corner (rule)",
               "flat blanks only: every feature goes through the full thickness — no pockets, steps or edge "
               "chamfers (rule)",
               "state material and thickness with the order — the DXF (1:1, mm) carries only the outline (rule)"],
        release_formats=["dxf", "svg", "step"], needs_drawing=True,
        general_tolerance="ISO 2768-m", general_surface=None,
        capability={"linear": (0.1, 0.05, None), "position": (0.2, 0.1, None), "form": (0.5, 0.2, None),
                    "orientation": (0.5, 0.2, None), "runout": (0.5, 0.2, None), "it": (12, 11, None),
                    "ra": (12.5, 3.2, None)},
        drawing_style="plate",
        template={"scaffold": "plate", "summary": "a uniform 3 mm plate with M4 clearance holes",
                  "clearance_mm": 0.1, "exports": ["step"], "hole_compensation_mm": None},
        send={"files": "the DXF profile (1:1, mm)", "drawing": " and the PDF drawing",
              "note": "; state material and thickness"},
        handlers={"dfm": "manufacture.dfm_cut", "cost": None, "simulate": None}),
    "sheet": _entry(
        id="sheet", aliases=("sheetmetal",),
        label="sheet metal", name="sheet metal", words="sheet metal work", family="sheet",
        material={"name": "Mild steel", "density_g_cm3": 7.85},
        min_wall=0.0,
        rules=["bent parts: build them with fc.sheet_metal — base outline = the outside footprint, flange lengths "
               "outside dimensions — so the folded STEP and the flat-pattern DXF come from the same numbers (rule)",
               "inside bend radius ≥ material thickness (≈ 1 × t for mild steel and 5052 aluminium; 6061-T6 cracks — "
               "use ≥ 2–3 × t or 5052); one radius for every bend keeps it to one punch (rule)",
               "K-factor (where the neutral axis lies in the bend) ≈ 0.33 for air bending (0.3–0.45): bend allowance "
               "BA = π/180 · angle · (r + K·t) sets the flat length — confirm the shop's K or bend deduction when the "
               "flat size matters (rule)",
               "flange length (outside) ≥ 3 × t + r: the die needs a flat of ≥ 2 × t beyond the bend (rule)",
               "holes ≥ t in diameter; hole edge ≥ 2 × t + r from a bend line, or the hole distorts when bent (rule)",
               "a bend that ends inside an edge (a flange narrower than its edge) needs a relief slot ≥ t wide running "
               "past the bend (relief= in fc.sheet_metal); flanges that meet at a corner need inset + relief (rule)",
               "hole and outline edge distance ≥ 1–1.5 × t; tabs and slots ≥ t wide (rule)",
               "release ships the flat-pattern DXF (outline and holes on layer CUT, bend lines with angle, "
               "direction and inside radius on layer BEND), the folded STEP and the drawing; state material and "
               "thickness (rule)"],
        release_formats=["dxf", "step"], needs_drawing=True,
        general_tolerance="ISO 2768-m", general_surface=None,
        capability={"linear": (0.2, 0.1, None), "position": (0.4, 0.2, None), "form": (0.5, 0.3, None),
                    "orientation": (0.5, 0.3, None), "runout": (0.5, 0.3, None), "it": (13, 12, None),
                    "ra": (3.2, 1.6, None)},
        drawing_style="plate",
        template={"scaffold": "sheet", "summary": "a 2 mm bent L bracket (fc.sheet_metal: base + one 90° flange) "
                                                  "with M4 clearance holes",
                  "clearance_mm": 0.1, "exports": ["step"], "hole_compensation_mm": None},
        send={"files": "the DXF flat pattern and the STEP model", "drawing": " and the PDF drawing",
              "note": "; state material and thickness"},
        handlers={"dfm": "manufacture.dfm_cut", "cost": None, "simulate": None}),
}

IDS = tuple(PROCESSES)                  # registry order: the order of the tool-schema enums
DEFAULT = "fdm"                         # a project or part that names no process
ALIASES = {a: pid for pid, p in PROCESSES.items() for a in p["aliases"]}


def resolve(name):
    """The process id for a name as a user writes it: lower case, without spaces or dashes, aliases
    mapped ('Lathe' → 'turning', 'sheet-metal' → 'sheet'). An unknown name comes back normalised."""
    p = str(name or "").lower().replace("-", "").replace(" ", "")
    return ALIASES.get(p, p)


def get(pid):
    """The entry of one process id (exact, no aliases), or None."""
    return PROCESSES.get(pid)


def field(pid, key, default=None):
    """One field of a process (exact id), or default for an unknown process."""
    p = PROCESSES.get(pid)
    return p[key] if p is not None else default


def family(pid):
    """The family of a process id, or None for an unknown process."""
    return field(pid, "family")


def table(key):
    """{id: field} over every process, in registry order."""
    return {pid: p[key] for pid, p in PROCESSES.items()}


def ids(family=None, needs_drawing=None):
    """Process ids in registry order, optionally only one family or only those that do (or don't) need
    a drawing."""
    return tuple(pid for pid, p in PROCESSES.items()
                 if (family is None or p["family"] == family)
                 and (needs_drawing is None or bool(p["needs_drawing"]) == needs_drawing))


def hole_compensation(pid):
    """create_project's diametral hole compensation (mm) for a process, or None."""
    return (field(pid, "template") or {}).get("hole_compensation_mm")


def handler(pid, kind):
    """The function a process names for one handler kind (dfm, cost, simulate), imported on first use;
    None for an unknown process or a handler it doesn't have."""
    name = (field(pid, "handlers") or {}).get(kind)
    if not name:
        return None
    mod, _, fn = name.rpartition(".")
    return getattr(importlib.import_module(mod), fn)
