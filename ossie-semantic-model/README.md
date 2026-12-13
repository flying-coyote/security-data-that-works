# Security-operations semantic model (Apache Ossie, draft)

A draft semantic model for security operations, written in the Apache Ossie (incubating) core
spec: OCSF event tables as fact datasets, MITRE ATT&CK, MITRE ATLAS, D3FEND and Sigma as
dimension and bridge datasets, and SOC metrics defined once in Ossie's portable SQL (`OSSIE_SQL_2026`) so a BI tool or an
agent reads the same definition of "false-positive rate" instead of each dashboard re-deriving it.
Security has schemas, metric catalogs and coverage scores, and as far as I could find no open,
machine-readable layer that binds the metric definitions to the schemas, which is the gap this
file is a first attempt at. The argument is written up at
<https://securitydataworks.com/writing/ai/security-semantic-layer>.

- `security-operations.ossie.yaml` — 9 datasets, 7 relationships, 11 metrics (alert volume,
  false-positive rate, mean time to detect, and coverage metrics over ATT&CK, D3FEND and ATLAS).
- `first-pr/`: a smaller cut of the same model, sized as a first pull request to `apache/ossie`.
  It follows the three-file layout of the upstream SAP Business Partner example (ontology, semantic
  model, mapping, each with the ASF license header).
- `LICENSE`: Apache License 2.0, a copy of the repository's own license. It is placed here so the
  folder carries its license when it is proposed to an Apache repository.

## The first-PR cut (`first-pr/`, 2026-12-13)

This cut follows a maintainer's suggestion on dev@ossie.apache.org on 2026-12-13: start with the
OCSF facts, ATT&CK and two or three metrics, and send the rest later. It contains:

- **Fact datasets:** three OCSF 1.8.0 tables, `detection_finding`, `authentication` and
  `network_activity`.
- **ATT&CK:** `attack_technique` as a dimension, plus one relationship, `finding_to_technique`.
- **Metrics:** two, `alert_volume` and `false_positive_rate`.
- **Ontology:** an ATT&CK `OffensiveTechnique` and a `DetectionFinding` that `indicates` it.
- **Mapping:** a mapping file that populates both concepts and the link between them.

I chose those two metrics because they are the easiest to review. Each reads one table with no join
and has a definition a reviewer can check in a single line. Neither depends on open spec questions:
`mean_time_to_detect_hours` depends on `DATEDIFF` semantics (PR #816), and the coverage metrics
depend on D3FEND and ATLAS reference tables that this cut leaves out.

The cut drops `rule_uid` from `detection_finding`, because that field joins to Sigma rules, which
come later. Sigma, D3FEND, ATLAS, the remaining nine metrics and the D3FEND-shaped ontology stay in
the full model above, unchanged.

All three cut files pass `validation/validate.py` at `apache/ossie` main `fd83eef` (read
2026-12-13). The full model's three files pass at that commit as well. Before relying on the
mapping result, I checked that the validator resolves references: renaming a concept, or pointing
an expression at a field that doesn't exist, fails it with two reference errors.

Maintainers may prefer a separate folder to `examples/` for this, so the target path is an open
question for the list before any pull request.

## Status, read before using

- **Draft against a draft spec.** Written for Ossie core spec `0.3.0.dev0`, which is explicitly
  mutable until the first `0.3.0-incubating` release. First written 2026-07-23 against `0.2.0.dev0`,
  migrated on 2026-11-17 (at `apache/ossie` main `a0d15d2`) to the one-model-per-document root layout
  (apache/ossie#383) and the new version constant (#691), and moved on 2026-11-25 to portable
  expressions, as the next section explains. All three files pass the upstream validator
  (`validation/validate.py`: JSON Schema, name uniqueness, relationship references, SQL parse) at
  main `7b8ed65` and at the head of the pending PR #817 (`8e92f42`), both as read on 2026-11-25.
  On 2026-12-12 the ontology file was renamed for apache/ossie#850 (main `aaa49bc`): its top-level
  list is `concepts` instead of `ontology`, and each concept names itself with `name` instead of
  `concept`, while role players and the mapping file keep `concept`. All three files pass the
  validator at `aaa49bc`. The parser in `apache/ossie-converters` still reads the pre-#850 layout,
  so for that tool use the ontology file as of this repo's commit `6e9e8a5`.
- **Version pins.** OCSF 1.8.0, D3FEND 1.4.0, ATLAS v2026.06, pySigma-pipeline-ocsf v0.1.2.
- **Live versus declared tables.** `moar.ocsf.authentication` and `moar.ocsf.network_activity` are
  live Iceberg tables in this repo's `docker/` stack. `detection_finding`, `sigma_rules` and the
  `moar.ref.*` reference tables are declared targets whose content exists as files and has not
  been materialized as tables yet, so metrics over them won't compute until it is. The `moar.*`
  table names belong to the MOAR lab deployment, not to the model; once apache/ossie#869 merges they
  move out of the model into a separate deployment document.
- **Coverage is structure, not efficacy.** Every coverage metric describes what detection content
  and defenses exist at design time, never what would have stopped an attack, and the model's
  `ai_context` tells consuming agents to keep that distinction.
- **Expression language.** Every field and metric expression is the top-level `sql`, written in
  `OSSIE_SQL_2026`, the one expression language the spec defines, and there are no per-dialect
  blocks. An engine-specific variant could be added later, but see the next section before doing so,
  because the key that holds such variants is about to be renamed.
- **Ontology layer.** `security-ontology.ossie.yaml` expresses D3FEND's offense–artifact–defense
  shape as Ossie ontology concepts, and `security-ontology.mapping.ossie.yaml` maps three of its
  concepts onto this model's reference datasets, as separate documents per apache/ossie#458. Both
  pass the validator at every commit named above. The validator has no parser for `derived_by`
  expressions; since apache/ossie#966 it warns that the two in this file are not syntax-checked,
  so a pass says nothing about them. The parser in `apache/ossie-converters` accepts both rules.
  The derivations remain illustrative.
- Not a production dependency: Ossie had no ASF-blessed release as of 2026-11-25.

## Change on 2026-11-25: portable expressions, so the model survives the `dialects` rename

Until this change every expression sat in a `dialects` list with a single `ANSI_SQL` entry. Ossie
PR #817, which goes to lazy consensus on the dev list on 2026-12-01, renames that key to
`nonportable_dialects` with no alias, so the model as it stood would fail the validator with 98
errors the day the PR merges, while a plain rename of the key fails on today's main. The two keys
can't both be valid at once, and an expression that carries the portable `sql` alongside either of
them passes on one side of the merge and fails on the other (I tested both combinations), so the
only form that validates before and after #817 is `sql` on its own. That is what the model now uses
for all 38 fields and 11 metrics.

For the 38 fields and four of the metrics the text of each expression is unchanged and only its
key moved, so nothing they compute changes. The other seven metrics were rewritten slightly, and
in each case the new form says what the metric's description already claimed:

- The six rate metrics (`false_positive_rate`, `detection_content_coverage_rate`,
  `detect_phase_coverage_rate`, `telemetry_reachable_technique_rate`, `atlas_attack_bridge_rate`,
  `failed_authentication_rate`) divide one integer count by another, which under a bare `ANSI_SQL`
  label left the result to the engine, and an engine that truncates integer division (Trino or
  PostgreSQL, for example) would have returned 0 for any rate below 1. `OSSIE_SQL_2026` defines `/`
  as true division (apache/ossie#687), so the rates are now fractions on every engine, and I also
  cast each numerator to `DOUBLE`, which the spec doesn't require but which keeps the expression
  right for anything that passes the text to an engine without translating it.
- `mean_time_to_detect_hours` was `AVG(DATEDIFF(HOUR, ...))`, which averaged whole hours, either
  truncated or counted as clock-hour boundaries depending on the engine, so a finding raised 10:59
  to 11:01 counted as 0 hours on some engines and 1 on others. It is now
  `AVG(DATEDIFF(second, ...) / 3600.0)`, which averages fractional hours exact to within a second
  per finding. PR #816, also closing on 2026-12-01, would define `DATEDIFF` as counting the
  boundaries of the unit crossed, and its own text recommends this same seconds-then-divide form
  for elapsed time, so the metric means the same thing whether or not #816 merges. The number it
  returns does change from before, by up to an hour per finding, which is the correction rather
  than a side effect.

The other metrics (`alert_volume`, `techniques_with_detection_content`,
`detection_blind_technique_count`, `atlas_realized_technique_count`) are counts and sums whose text
is unchanged. A validator pass is a parse check, not an evaluation, so the meaning comparison above
comes from reading each expression against `core-spec/expression_language.md` rather than from
running the metrics, and the #816 part of it rests on that PR's text, because #816 changes
documentation only and the validator behaves the same with or without it.

| Ossie commit (read 2026-11-25) | `security-operations` | `security-ontology` | mapping |
|---|---|---|---|
| main `7b8ed65` | passes | passes | passes |
| PR #817 head `8e92f42` | passes | passes | passes |
| main `aaa49bc` (#850, read 2026-12-12), after the rename | passes | passes | passes |
| main `415b400` (#966, read 2026-12-12) | passes | passes, with 1 warning: 2 `derived_by` expressions not syntax-checked | passes |
| main + #817 + PR #816 head `0b13bc9`, merged locally | passes | passes | passes |
| the pre-change model on #817, for comparison | 98 errors | passes | fails, because it validates the model first |

Both PRs could still change before they merge, so the run is worth repeating once they land.

## Validate it yourself

```bash
git clone https://github.com/apache/ossie
cd ossie && uv run validation/validate.py ../ossie-semantic-model/security-operations.ossie.yaml
uv run validation/validate.py --schema ontology/ontology.json ../ossie-semantic-model/security-ontology.ossie.yaml
uv run validation/validate.py --schema ontology/mapping.json ../ossie-semantic-model/security-ontology.mapping.ossie.yaml
```

Check the validator's own README for its current arguments and dependencies, since the spec and
tooling are moving.
