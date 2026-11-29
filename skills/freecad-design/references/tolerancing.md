# tolerances.json reference

`tolerances.json`, beside `checks.json`, holds each part's tolerancing scheme
to ISO GPS: datums, geometric tolerances (ISO 1101), functional sizes, and
surface texture (ISO 21920-1). Write it for cnc and turning parts, and for any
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
| `id` | Unique per part: letters, digits, `-`, `_`. Stacks will refer to it as `Part.id` |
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
   gives the position zones (Ⓜ on the clearance holes, Ⓟ on tapped holes).
4. Put surface texture on the surfaces that do work (bearing seats, seal faces,
   sliding faces): `lookup_standard(surface="Ra 1.6")`.
5. Leave everything else on the general tolerance and surface. Tight
   requirements cost money, so specify only what the function needs.
6. `check_manufacturing` then grades each tolerance against the process: tell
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
```
- The header counts entries without errors: `· tolerances 10/11 ✗`. A bad
  entry never stops the build. Fix every ✗; read every ⚠.
- `inspect(project, level="tolerances")` lists every datum and entry with the
  feature it resolved to, its source, and the rule behind each finding.
- `Part.datum(A)` is a reference everywhere: `measure`, `checks.json`,
  `analyze` loads and supports, and drawing ops.
- `tolerances.json` is a design input: changing it makes a new revision.
- Bought-out parts (`fc.ref_part`) take size tolerances only, from their
  datasheet or `lookup_standard(bearing=…)`, for stacks.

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

## Not yet
Stack-ups (`stacks`), drawing the scheme (frames, datum symbols, surface symbols,
balloons) and its release outputs (README, inspection list) are planned
(`docs/tolerancing-plan.md`, M6.3 to M6.5). Until then a drawing shows fits as
before but not the frames, datums or surface symbols. Tell the user so before
a part goes to a shop that inspects to the scheme.
