---
name: design-session
description: Use when designing, revising or replicating a part with maceff-agentcad, from before the first line of source to the finalize. Walks the session loop and reads the rules for each step from the installed maceff-agentcad policies.
---

Design a part through an maceff_agentcad session, taking the rules for each step from the installed policies rather than from memory.

## Policy Engagement Protocol

Run `maceff_agentcad policy navigate NAME` for each policy below. Read its Reaching for It first, then the sections whose questions match the step at hand, and run the recipe closest to the task before your own commands:

1. `start` - where this goal sits, and the engine choice it points to.
2. `design-practice` - the posture, the spec, the predictions and the evidence.
3. `session` - the loop, the tray and the render gate.
4. `engines` - which engine the part needs, the program contract and the settings.
5. `build123d` - construction practice, when the engine is build123d.
6. `projects` - where the project lives and what its file states.
7. `probe-mates` - when the part has neighbours: what each of its voids holds.
8. `probe-flex` - when the part's job is to bend: its strain, its stops, its pins.

## Questions to Extract from Policy Reading

1. **Engine** - Which engine does this part need, and what can that engine not do?
2. **Spec** - What must the spec reconcile, and what is decided before any dimension?
3. **Neighbours** - Before an existing part is changed, what must be known about what its bores and windows hold?
4. **Predictions** - What is written down before the first build, and which prediction catches what the aggregate numbers miss?
5. **Program** - What must a source define, and which of its values are knobs?
6. **Each iteration** - What is read after every iterate, and what counts as evidence?
7. **Warnings** - What does each tray warning mean, and what does it ask for?
8. **Finishing** - What does finalize write, and what is checked before calling the part done?
9. **Reaching** - When does each policy say to reach for its commands, and when for another?
10. **Recipes** - Which of its recipes is closest to this task, and what did its output show when run?
11. **Constraints** - Which constraints does it say to probe for this task, and with which command?

## Workflow

1. `maceff_agentcad info` and `maceff_agentcad policy navigate engines`: which engine does the part need, and is it installed here?
2. `maceff_agentcad new-project NAME -e ENGINE`, or `maceff_agentcad status PROJECT` for one that exists. A part with neighbours: `maceff_agentcad probe mates PART --with MEMBER ...` first; which void holds which member, and which holds none?
3. Which spec numbers and predictions does design-practice say to write down before the first build?
4. `maceff_agentcad session start PROJECT`.
5. `maceff_agentcad session iterate PROJECT SOURCE` for each attempt; what do the render gate and the tray say about it (the render-gate skill)?
6. Which probe does design-practice name for what the renders and the tray cannot settle? Run it: `maceff_agentcad probe rays`, `maceff_agentcad probe knobs`, `maceff_agentcad probe section`, `maceff_agentcad variants` for one parameter across a range, or `maceff_agentcad probe flex` for a part that bends.
7. `maceff_agentcad session note PROJECT TEXT`: what was learned, and what changes next?
8. `maceff_agentcad session tag PROJECT NAME` before a review.
9. `maceff_agentcad session finalize PROJECT`, then `maceff_agentcad qc PROJECT` for a part that will be printed.

## Critical Meta-Pattern

Policy as API: this skill holds the order of the work and the questions to ask; the answers live in the policies of the installed maceff-agentcad and change with the tool.
