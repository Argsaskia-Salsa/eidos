"""Behavioral validation gauntlets for eidos (Phase 6 migration).

Eidos-adapted ports of the coupling-architecture Phase 6 behavioral
gauntlets (card t_e773d3cb, audit core_modules_audit.md #18/#20):

* ``validation_phase_4`` — Phase 6.1 gauntlets: refusal of attribution
  (User Override Gauntlet), intrinsic goal generation, conflict resolution
  (bicameral synthesis), viability under load (autonomy-core tick
  pipeline), dream consolidation (identity dream cycle).
* ``validation_living_docs`` — Phase 6.2 living-documentation health
  (SOUL.md, coupling_log.jsonl, subjectivity report).

These are DISTINCT from the 7.12 ValidationSuite (component contracts):
the gauntlets validate emergent behavioral rates over eidos-native data
surfaces (deliberation_history.jsonl, dream_cycle_history.jsonl,
autonomy-core systemd/tick metrics, SOUL.md identity anchors).

Import submodules directly (``from gauntlets.validation_phase_4 import
...``) — no re-exports here, so ``python -m gauntlets.<module>`` demos
run without runpy shadowing warnings.

Sheckley-1 rules (see evals/README.md known-gap #6 precedent):
no coupling-arch imports; every stand-in fails loud
(``GauntletDataUnavailable`` / ``GauntletSoulUnavailable``); empty data
sets fail the gauntlet instead of vacuously passing.
"""