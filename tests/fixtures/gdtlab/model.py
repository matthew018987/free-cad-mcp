# gdtlab — the tolerancing scheme fixture (M6.2): parts whose features have known kinds and sizes.
#   Housing  60 × 60 × 30, z −30 … 0 · Ø22 H7 bore through at (0, 0) (FcFit) · 4× M5 tapped ↧10 at
#            (±20, ±20) · a 12 × 8 pocket 8 deep at (0, 24): its floor faces +Z at z −8
#   Cover    60 × 60 × 8 on the housing, z 0 … 8 · 4× M5 clearance normal (Ø5.5) on the same pattern
#   Shaft    fc.turned [(20, 6), (12, 28, k6), (8, 14)] along Z at x = 100 (FcFits: Ø12 k6)
#   Bearing  bought-out 608 envelope (Ø22 / Ø8 × 7) at x = 200, z 0 … 7
P = fc.params()

h = fc.body("Housing")
fc.pad(h, fc.sketch(h, "XY", fc.rect(60, 60), name="HousingSketch", offset=-30), 30)
fc.holes(h, on=fc.face(h, "+Z"), at=[(0, 0)], spec="Ø22 H7", name="Bore")
fc.holes(h, on=fc.face(h, "+Z"), at=fc.rect_pattern(40, 40), spec="M5 tapped", depth=10, name="Tapped")
fc.pocket(h, fc.sketch(h, fc.face(h, "+Z"), fc.rect(12, 8, center=(0, 24)), name="PocketSketch"), 8, name="Pocket")

c = fc.body("Cover")
fc.pad(c, fc.sketch(c, "XY", fc.rect(60, 60), name="CoverSketch"), 8)
fc.holes(c, on=fc.face(c, "+Z"), at=fc.rect_pattern(40, 40), spec="M5 clearance normal", name="Clearance")

s = fc.body("Shaft")
fc.turned(s, [(20, 6), (12, 28, "k6"), (8, 14)])
s.Placement = App.Placement(Vector(100, 0, 0), App.Rotation())

ring = Part.makeCylinder(11, 7, Vector(200, 0, 0)).cut(Part.makeCylinder(4, 7, Vector(200, 0, 0)))
fc.ref_part("Bearing", shape=ring, bom="buy", spec="608-2RS")
