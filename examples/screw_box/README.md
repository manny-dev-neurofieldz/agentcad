# screw_box (build123d, an assembly with parts)

A box and its lid, held by four M3 screws in heat-set inserts. One source
builds both (`-D part=lid`, `-D part=box`); `parts/lid` and `parts/box` are
subprojects, as in `peg_plate`.

What it exercises: a mate that says which screws hold it and how many
(`screw = "M3x8"`, `screws = 4`), judged by `maceff_agentcad fit --mate` and by
`session finalize --all`, which writes the verdict into the three print
manifests. `-D own_edge=true` builds a lid whose holes don't meet the box's.

[WALKTHROUGH.md](WALKTHROUGH.md) goes through it. Nobody has printed it yet.
