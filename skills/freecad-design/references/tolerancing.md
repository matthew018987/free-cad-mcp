# tolerances.json reference

`tolerances.json`, beside `checks.json`, holds each part's tolerancing scheme
to ISO GPS: datums, geometric tolerances (ISO 1101), functional sizes, and
surface texture (ISO 21920-1); and the stack-ups of the assembly's functional
gaps (`stacks`, below). Write it for cnc and turning parts, and for any
part with fits. Nominals always come from the model; the scheme holds only
tolerances. Every `build` resolves each entry against the geometry and checks
it against the rules below. Without the file, nothing changes.

```json
{
  "parts": {
    "Housing": {
      "datums": {"A": "Housing.face(-Z)", "B": "Housing.holes(d=22)"},
      "tolerances": [
        {"id": "A-flat", "type": "flatness", "feature": "Housing.datum(A)", "tol": 0.02},
        {"id": "seat-perp", "type": "perpendicularity", "feature": "Housing.datum(B)", "tol": 0.02, "datums": "A"},
        {"id": "seat-Ra", "type": "surface", "feature": "Housing.holes(d=22)", "ra": 1.6,
         "source": "bearing housing seat"},
        {"id": "depth", "type": "size", "between": ["Housing.face(+Z)", "Housing.face(+Z, at=-8)"],
         "tol": "±0.05", "source": "end play stack"},
        {"id": "m5", "type": "position", "feature": "Housing.holes(d=4.2)", "tol": 0.25, "projected": 8,
         "datums": "A B", "source": "fixed M5 with Cover (bolted-joint rule)"}
      ]
    },
    "Cover": {
      "datums": {"A": "Cover.face(-Z)"},
      "tolerances": [
        {"id": "A-flat", "type": "flatness", "feature": "Cover.datum(A)", "tol": 0.05},
        {"id": "m5-clear", "type": "position", "feature": "Cover.holes(d=5.5)", "tol": 0.25, "material": "M",
         "datums": "A"}
      ]
    },
    "Bearing": {
      "tolerances": [{"id": "width", "type": "size", "between": ["Bearing.face(-Z)", "Bearing.face(+Z)"],
                      "tol": "0/-0.12", "source": "ISO 492 normal class (608)"}]
    }
  }
}
```

| Field | Meaning |
|---|---|
| `datums` | Letter → datum feature: a planar face (a datum plane) or a hole or shaft (a datum axis). Letters A … Z without I, O and Q |
| `id` | Unique per part: letters, digits, `-`, `_`. Stacks refer to it as `Part.id` |
| `type` | `size`, `surface`, or one of the 14 ISO 1101 characteristics: `straightness`, `flatness`, `roundness`, `cylindricity`, `line_profile`, `surface_profile`, `parallelism`, `perpendicularity`, `angularity`, `position`, `coaxiality`, `symmetry`, `circular_runout`, `total_runout` |
| `feature` | The toleranced feature: `Part.face(…)`, `Part.holes(…)` (a pattern counts as `n×`), `Part.bosses(…)`, `Part.datum(A)` |
| `between` | A size between two parallel planar faces. Opposed faces are a slot or tab (a feature of size, which can take a class); faces facing the same way are a step (`tol` only) |
| `tol` | Geometric: the zone width in mm (⌀ is added for axis zones). Size: `±0.05`, `+0.1/0`, `0/-0.12`, or `"limits": [10.00, 10.05]` |
| `class` | An ISO 286 class on a hole or shaft (`H7`, `k6`), from the `lookup_standard` tables. Ⓔ is added unless `"envelope": false` |
| `datums` | `"A"`, `"A B C"`, `"A B(M)"`, or a common datum `"A-B"` |
| `material`, `projected`, `envelope`, `all_around`, `zone`, `angle` | Ⓜ or Ⓛ (`"M"`/`"L"`), the Ⓟ height in mm, Ⓔ on a size, profile all around, `"dia"`/`"width"` to force the zone shape, and the basic angle for angularity |
| `ra` / `rz`, `removal`, `lay`, `method` | `surface` entries: the upper limit in µm, whether material removal is required (`true`/`false`/`"any"`), the lay symbol (`=` `⊥` `X` `M` `C` `R` `P`), and a process note such as `"ground"` |
| `source` | Why this value: a requirement, a fit, the bolted-joint rule, a stack. Shown in `inspect` |

**Choosing them:**
1. Take the datums from the function: A is what the part sits on, B what
   locates it (a bore, a pin hole, an edge), C what stops it rotating. Give
   each datum feature a form tolerance (flatness, or cylindricity, or Ⓔ on its
   size).
2. Take fits from `lookup_standard`. Fits that `model.py` already records
   (`fc.holes(spec="Ø22 H7")`, and `fc.turned` steps such as `(12, 28, "k6")`)
   join the scheme by themselves as `fit-22`, `fit-12`, with Ⓔ. Don't repeat
   them; an entry on the same feature with another class is ✗.
3. Size bolt patterns with the bolted-joint rule: `lookup_standard(joint="M5")`
   gives the position zones (Ⓜ on the clearance holes, Ⓟ on tapped holes); a
   `joint_fit` check per bolted joint keeps them honest.
4. Give each functional gap (end play, a clearance at the limits) a stack and a
   `stackup` check: worst case first, then `allocate` (below).
5. Put surface texture on the surfaces that do work (bearing seats, seal faces,
   sliding faces): `lookup_standard(surface="Ra 1.6")`.
6. Leave everything else on the general tolerance and surface. Tight
   requirements cost money, so specify only what the function needs.
7. `check_manufacturing` then grades each tolerance against the process: tell
   the user what drives the cost.

`lookup_standard(gdt="position")` describes one characteristic,
`gdt="all"` lists them all, and `tolerance="ISO 2768-mK"` with `d` gives the
general values.

## General tolerance and surface
With a scheme, cnc and turning parts take **ISO 2768-mK**:
`project.json` → `drawing.general_tolerance` (default `ISO 2768-m`) gets the
geometrical class K when it names none. The general surface is
`parts.<Part>.general_surface`, else `drawing.general_surface`, else `Ra 3.2` on
cnc and turning parts.

## In the build
```
tolerances  (tolerances.json · general ISO 2768-mK · Ra 3.2)
  Housing  datums A face(-Z) · B Ø22 bore               6 ✓
  Cover    datums A face(-Z)                            1 ⚠ · 1 ✗
    ⚠ datum A (Cover.face(-Z)) has no form tolerance: add a flatness …
    ✗ m5-clear   ⌖ ⌀0.25 Ⓜ | C           datum C is not defined on Cover (has A)
  Bearing  bought-out                                   1 ✓
  stack end-play   +Z  gap 0.200 · chain closes ✓ · worst case 0.100 … 0.470 · RSS ±3σ 0.166 … 0.404
```
- The header counts entries without errors: `· tolerances 10/11 ✗`. A bad
  entry never stops the build. Fix every ✗; read every ⚠. A stack that does
  not resolve or close is a ✗ too.
- `inspect(project, level="tolerances")` lists every datum and entry with the
  feature it resolved to, its source, and the rule behind each finding.
- `Part.datum(A)` is a reference everywhere: `measure`, `checks.json`,
  `analyze` loads and supports, and drawing ops.
- `tolerances.json` is a design input: changing it makes a new revision.
- Bought-out parts (`fc.ref_part`) take size tolerances only, from their
  datasheet or `lookup_standard(bearing=…)`, for stacks.
- `inspect(level="tolerances")` and the build list every stack (below) on one
  line each.

## Rules
| Rule | ✗ / ⚠ when |
|---|---|
| `entry` | the entry is malformed: an unknown type or field, or a bad `tol` (the message says what to write) |
| `ref` | the reference doesn't resolve, lies on another part, is an edge or a point, or a size's two faces are not parallel |
| `part` | the part is not in the build, or `parts.<Part>` has an unknown key |
| `datum-letter`, `datum-ref`, `datum-kind` | a letter outside A … Z (or I, O, Q); a datum that doesn't resolve; a datum that is not a plane or an axis |
| `datum-defined` | a frame names a datum the part doesn't define |
| `datums` | a form tolerance with datums; an orientation, run-out, coaxiality or symmetry without one; ⚠ a position without datums |
| `datum-axis` | run-out or coaxiality whose primary datum is not an axis |
| `datum-modifier` | Ⓜ or Ⓛ on a datum that is not a feature of size |
| `self-datum` | a feature toleranced relative to itself |
| `applies-to` | the characteristic doesn't suit the feature (flatness on a hole, roundness on a plane …) |
| `material` | Ⓜ or Ⓛ on a characteristic that takes none, or on a feature that is not a feature of size |
| `projected`, `all-around`, `zone` | Ⓟ off a hole's position or perpendicularity; all around off a profile; a ⌀ zone off an axis |
| `size-on-fos`, `envelope`, `class-case`, `class-step` | a size `feature` that is not a hole, shaft, slot or tab (use `between`); Ⓔ off a feature of size; a hole class on a shaft or the reverse; a class on a step |
| `fit-model` | an entry on a feature whose fit `model.py` records, with another class or none |
| `tol-size` | ⚠ a zone larger than the feature |
| `joint` | ⚠ a position Ⓜ on clearance holes looser than a floating screw allows (bolted-joint rule) |
| `hierarchy` | ⚠ a form tolerance looser than the orientation of the same feature, or an orientation looser than its location |
| `datum-form` | ⚠ a datum feature without a form tolerance of its own |
| `fit-ra` | ⚠ a fit surface rougher than its grade wants (IT7 Ra 1.6, IT6 Ra 0.8: rule) |
| `ra-series` | ⚠ an Ra outside the preferred series |
| `duplicate-id` | two entries of a part with one id |
| `bought-out` | a geometric tolerance or surface on a bought-out part; ⚠ datums on one |
| `general-surface` | a part's general surface in `project.json` that is not written `Ra 3.2` |

## Cost: check_manufacturing
Each requirement is graded against the part's process (rule: typical job-shop
values). A requirement the process holds at standard price says nothing; one
that needs precision work is an info line; one that needs another operation
(grinding, lapping, jig boring) or that the process can't reach is a ⚠. A
last line counts the characteristics tighter than the general tolerance or
surface, which is what a quote prices. A shop's own values go in
`project.json` → `dfm.capability`: `{"form": [0.02, 0.005, "lapping"]}` (the
standard value, the finest at a premium, the operation below that), for the kinds `linear` (±
mm), `position` (zone mm), `form` and `orientation` (mm per 100 mm), `runout`,
`it` (ISO 286 grade), and `ra` (µm).

## Stack-ups (`stacks`)
A stack checks a functional gap (end play, a clearance at the limits) against
the tolerances that make it. It runs along `direction` from the first gap face
to the second; the gap is the second's position minus the first's.

```json
"stacks": {
  "end-play": {"direction": "+Z", "gap": ["Bearing.face(+Z)", "Cover.face(-Z)"],
               "links": ["Bearing.width", "Housing.depth",
                         {"id": "spigot", "part": "Cover", "from": "Cover.datum(A)", "to": "Cover.face(-Z)"}]}
}
```

- **Links** are dimensions on one part each, in any order: the build orders
  them by continuity from the first gap face and takes each one's nominal and
  sign from the model. `"Part.id"` names a scheme entry: a size `between` two
  faces, a size on a hole or shaft (the fits `model.py` records count, as
  `fit-22`), or a geometric zone (position, profile …: ±t/2, located from its
  first datum that has a position along the direction).
  `{"entry": "Part.id", "from": …, "to": …}` picks an entry's features (one
  hole of a pattern). Inline `{"part", "from", "to", "tol"?, "id"?}` are for
  exploring: saving the stack moves their tolerances into the scheme.
- **Features**: planar faces square to the direction, axes across it (holes,
  shafts, `axis(…)`), points. A hole or shaft as a gap end is its surface on
  the +direction side (a radial stack).
- **Options** on a link object: `fixed` (allocation keeps it; bought-out parts
  are fixed), `cp` (default 1), `dist` (`normal`/`uniform`), `radius` (halve
  a hole's or shaft's Ø and tolerance for a radial stack). `cp` and `radius`
  also go on the stack.
- **`Part.holes(d=22).floor`** is the flat floor of a blind bore or
  counterbore: a link to it survives a depth change, which `face(+Z, at=-10.2)`
  does not. Prefer it, and datums, to `at=` and `contains=`.

Each link's tolerance comes from, in order: its scheme entry (`size` limits or
an ISO 286 class; a geometric zone ±t/2), a fit recorded in the model, the
standard table of a bought-out bearing (its width, ISO 492 normal class), or
the part's general tolerance (ISO 2768-1 at that length, marked `⚠ not
specified`). A bought-out part has no general tolerance: give it an entry.

`stackup(project, stack="end-play", allocate=true)` rebuilds, then:
```
STACKUP end-play  along +Z  r0012  worst case ✗ · RSS ✗  (0.05 … 0.3)
 #  part      link                                   nominal  tolerance   from
 1  Bearing   face(+Z) → face(-Z)                     -7.000  0/-0.12     Bearing.width (ISO 492 normal)
 2  Housing   face(+Z, at=-10.2) → face(+Z)          +10.200  +0.05/0     Housing.depth
 3  Cover     datum(A) → face(-Z)                     -3.000  ±0.1        ISO 2768-m at 3 mm  ⚠ not specified
gap        0.200 · chain closes ✓ (model gap 0.200)
worst case 0.100 … 0.470   ✗ above 0.3
RSS ±3σ    0.166 … 0.404   ✗ above 0.3  ≈ 35 % above 0.3 (normal, Cp 1)
share      WC Cover.spigot 54 % · Bearing.width 32 % · Housing.depth 14 %     RSS Cover.spigot 70 % · …
allocate   Bearing.width fixed (0.12 of the 0.25 band) · IT10: Housing.depth ±0.035, Cover.spigot ±0.02 → 0.23 ≤ 0.25 ✓ (IT11 0.29 ✗)
           centre the mean: Housing.depth 10.2 → 10.12 → worst case 0.065 … 0.295 ✓
           params.json bore_depth 10.2 → 10.12, if it sets Housing.depth (then rebuild and run the stack again)
```
- The target band is `target=[min, max]`, else the stack's `stackup` checks.
  Worst case is always reported; RSS takes band centres and σ = T/6 (Cp 1)
  and gives the share of assemblies out of spec; `method="monte_carlo"` adds
  100 000 samples. `share` says which tolerance to tighten first.
- **Closure**: the signed nominals must add up to the gap measured in the
  model. Where they don't, the report names the two faces that should meet:
  `✗ Bearing.face(-Z) at z −10.120 ≠ Housing.face(+Z, at=-10.2) at z −10.200:
  something sits between them, or Bearing is not seated against Housing`, and
  a part touching there whose link is missing.
- **Allocation** (`allocate=true`, method `worst_case` or `rss`): fixed links
  keep their tolerance; the others get one ISO 286 grade, the coarsest that
  fits the band; then the nominal shift that centres the stack, with the
  parameter to change. Nothing is applied: change `params.json` and the
  entries, rebuild, run the stack again.
- `save` (default for a named stack) writes the stack into `tolerances.json`,
  inline tolerances as size entries (`"source": "stack end-play"`); the file's
  layout is kept and the old one backed up. `params` is a what-if on a variant,
  never saved.
- `auto=true` with `direction` and `gap` proposes the links: the chain through
  the parts' planar contacts along the direction with the fewest links, named
  by the scheme's entries where they exist. When several chains are as short,
  it lists them as `links` to choose from instead of guessing.

Then make it a requirement in `checks.json`, checked by every build and gating
`release`: `{"id": "end-play", "type": "stackup", "stack": "end-play", "min":
0.05, "max": 0.30}` (worst case by default; `"method": "rss", "max_out_pct":
0.27` for a statistical one), and one `joint_fit` per bolted joint (the
bolted-joint rule at the scheme's position zones, holes on the general
tolerance at its equivalent ⌀ zone, and the two patterns lined up as
modelled). Details: `references/checks.md`.

## Not yet
Drawing the scheme (frames, datum symbols, surface symbols, balloons) and its
release outputs (README section, inspection list) are planned
(`docs/tolerancing-plan.md`, M6.4 and M6.5). Until then a drawing shows fits as
before but not the frames, datums or surface symbols. Tell the user so before
a part goes to a shop that inspects to the scheme.
