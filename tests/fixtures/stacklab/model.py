# stacklab — the tolerance stack-up fixture (M6.3), the plan's running example (docs/tolerancing-plan.md §3, §5.7).
# z = 0 is the plane where cover and housing meet.
#   Housing  60 × 60 × 30, z −30 … 0 · Ø22 H7 bearing seat bore_depth (10.2) deep with a flat floor (FcFit), Ø12
#            through below it · 4× M5 tapped ↧10 at (±20, ±20)
#   Bearing  bought-out 608 envelope (Ø22 / Ø8 × 7) on the floor, raised off it by bearing_lift (0: seated)
#   Cover    60 × 60 × 6 on the housing, z 0 … 6, its Ø20 spigot reaching spigot (3) into the bore · 4× M5
#            clearance normal (Ø5.5) on a cover_pitch (40) square: the housing's pattern
#   end play: from the bearing's top face (z −3.2) to the spigot's face (z −3), 0.200 as modelled
P = fc.params()

h = fc.body("Housing")
fc.pad(h, fc.sketch(h, "XY", fc.rect(60, 60), name="HousingSketch", offset=-30), 30)
seat = fc.holes(h, on=fc.face(h, "+Z"), at=[(0, 0)], spec="Ø22 H7", depth=P.bore_depth, name="Seat")
seat.DrillPoint = "Flat"
fc.holes(h, on=fc.face(h, "+Z"), at=[(0, 0)], spec="Ø12", name="ShaftHole")
fc.holes(h, on=fc.face(h, "+Z"), at=fc.rect_pattern(40, 40), spec="M5 tapped", depth=10, name="Tapped")

c = fc.body("Cover")
fc.pad(c, fc.sketch(c, "XY", fc.rect(60, 60), name="CoverSketch"), 6, name="Plate")
fc.pad(c, fc.sketch(c, "XY", fc.circle(d=20), name="SpigotSketch", offset=-P.spigot), P.spigot, name="Spigot")
fc.holes(c, on=fc.face(c, "+Z"), at=fc.rect_pattern(P.cover_pitch, P.cover_pitch), spec="M5 clearance normal",
         name="Clearance")

z0 = -P.bore_depth + P.bearing_lift
ring = Part.makeCylinder(11, 7, Vector(0, 0, z0)).cut(Part.makeCylinder(4, 7, Vector(0, 0, z0)))
fc.ref_part("Bearing", shape=ring, bom="buy", spec="608-2RS")
