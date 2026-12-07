# snap_arm (build123d, a part whose job is to bend)

A cantilever snap arm grown from a base block, with a post under its tip
that stops it. The arm's thickness, length and gap decide how far it moves
before it lands and how hard its root is strained when it does.

What it exercises: `maceff_agentcad probe flex` with a spec beside the source
(`source/snap_arm.flex.toml`): a held block, a force on the tip, a travel of
the tip, a gap that closes on the post, and a watch on the tip.

    maceff_agentcad probe flex source/snap_arm.py --spec source/snap_arm.flex.toml
