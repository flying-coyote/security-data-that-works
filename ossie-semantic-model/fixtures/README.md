# Test fixtures

These are small Parquet samples of the five reference datasets in `security-operations.ossie.yaml`. Their column names match each dataset's fields, so the coverage metrics can be run against something real before the `moar.ref.*` tables exist. They are samples, not full copies, and nothing should count coverage from them.

| File | Dataset | Rows | Source |
|---|---|---|---|
| `attack_technique.parquet` | `attack_technique` | 18 | ATT&CK technique ids and names, taken from the D3FEND wall build's technique list |
| `atlas_technique.parquet` | `atlas_technique` | 13 | MITRE ATLAS `ATLAS.yaml` v2026.10. Ten techniques reference an ATT&CK id in `attack_technique.parquet`; three have no ATT&CK reference, so `attack_technique_id` is null for them |
| `d3fend_technique.parquet` | `d3fend_technique` | 14 | D3FEND 1.6.0 matrix. The tactic is the technique's top-level matrix column |
| `technique_defense.parquet` | `technique_defense` | 24 | The D3FEND wall matrix built on D3FEND 1.6.0: the top three defenses by shared-artifact count for each technique in `technique_class_map` |
| `technique_class_map.parquet` | `technique_class_map` | 8 | `ocsf-attack-coverage/technique_ocsf_map.json` in `sdw-lab-benchmarks`: the measured binding of each technique to an OCSF class |

The rows are consistent across files:

- every ATT&CK id in another file appears in `attack_technique`;
- every D3FEND id in `technique_defense` appears in `d3fend_technique`.

These samples are newer than the README's version pins: D3FEND 1.6.0 here against the pinned 1.4.0, and ATLAS v2026.10 against the pinned v2026.06. Ids and tactics in this sample are the same in both versions, but a full build should use the pinned releases or move the pins forward.
