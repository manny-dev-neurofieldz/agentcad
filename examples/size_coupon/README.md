# size_coupon (build123d)

A plate with four holes and four posts of 4, 6, 10 and 16 mm, to print and
measure before a clearance is chosen for a real part. A printed hole comes out
smaller than drawn and a post often larger, by an amount that belongs to the
printer, the material and the settings. On a Prusa MK4 at 0.2 mm layers it is a
print of 21 minutes and 8 g of PLA.

1. Build it and print it, in the material and with the settings of the real part:

       maceff_agentcad session start examples/size_coupon
       maceff_agentcad session iterate examples/size_coupon examples/size_coupon/source/size_coupon.py
       maceff_agentcad session finalize examples/size_coupon

2. Copy `record/job.toml` into a folder of its own in your parts library, and
   fill in the days, the printer, the material and the readings. Measure the
   holes from above, with the calipers' inner jaws: their lower edge is
   chamfered, because the first layer bulges. The jaws have flats, which read a
   small hole a few hundredths too small, about 0.03 mm at 4 mm. Gauge pins in
   fine steps are better there. A drill set is too coarse: the largest that
   goes in may be 0.1 mm smaller than the hole. Measure the posts halfway up.
   `records check` names what is still empty:

       maceff_agentcad records check my_library

   It also warns that the library does not know the part `size_coupon`; the
   sizes count all the same.

3. Read by how much the printer misses, and what that leaves of a fit:

       maceff_agentcad records measured my_library
       maceff_agentcad fit PEG PLATE --mate NAME --printed my_library

`records measured` also names the slicer setting that brings a gap between two
printed parts out as drawn (PrusaSlicer's `xy_size_compensation`), if the sizes
agree. Write the value a plate was sliced with into its record, so that prints
before and after are told apart. Use that or sizes drawn for the printer, not
both.

Small holes usually miss by more than large ones, so go by the size near yours.
For other sizes give the program its own list, and write the same sizes into the
record: `-D sizes=3,5,8`.

What it exercises: one list of sizes that drives both rows, booleans in a loop,
and a chamfer on every lower edge of the plate at once.
