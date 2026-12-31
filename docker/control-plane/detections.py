"""Detections over landed OCSF — the SOC "found something" moment, aggregate-safe.

Each detection is a DECLARATIVE spec (predicate + group + measures + having + rank) so the same
definition runs two ways: `scan()` executes it in pure Python over landed records (for the proof and
the Analyze preview, no stack), and `to_sql()` emits the GROUP BY/HAVING SQL the live run_detections.py
runs over the Iceberg table at scale. The spec carries the *aggregation* Sigma can't express; a Sigma
rule alongside carries only the predicate.

THE INVARIANT (telemetry-injection rule): a finding is an AGGREGATE — the grouping key (src_ip/dst_ip,
which are attacker-influenced, so bounded + control-char-stripped via analyze._safe_key) plus numeric
measures (counts/sums). A raw record, a free-text field value, or an unbounded high-cardinality value
NEVER appears in the output. `scan()` cannot emit a record: it only ever returns (safe_key, {measure:
number}).
"""
from __future__ import annotations

import operator

from analyze import _safe_key

_OPS = {"=": operator.eq, "!=": operator.ne, ">": operator.gt, ">=": operator.ge,
        "<": operator.lt, "<=": operator.le,
        # substring match for keyword predicates (e.g. cmd_line contains "vssadmin delete shadows").
        # case-insensitive; only ever used in `where` (a MATCH on a field), never to surface a value.
        "contains": lambda a, b: isinstance(a, str) and isinstance(b, str) and b.lower() in a.lower()}

# Declarative detection specs. where/having: lists of (field|measure, op, value). group: fields to
# aggregate by. measures: name -> (agg, field) with agg in {count, sum, avg}. rank: the measure to sort by.
DETECTIONS = [
    {
        "id": "c2_beacon",
        "title": "C2 beacon — low-byte repeated outbound to a rare destination",
        "technique": "T1071", "tactic": "Command & Control", "table": "network_activity",
        "where": [("class_uid", "=", 4001)],
        "group": ("src_ip", "dst_ip"),
        "measures": {"connections": ("count", None), "avg_bytes_out": ("avg", "bytes_out")},
        "having": [("connections", ">=", 3), ("avg_bytes_out", "<", 256)],
        "rank": "connections",
        "why": "Many small, regular outbound connections to one destination — the shape of a beaconing implant "
               "checking in. Small bytes_out is the corrected egress direction (orig_ip_bytes at Layer 3; orig_bytes maps to data_bytes_out in OCSF 1.10).",
    },
    {
        "id": "exfil_egress",
        "title": "Data exfiltration — high outbound volume by source",
        "technique": "T1048", "tactic": "Exfiltration", "table": "network_activity",
        "where": [("class_uid", "=", 4001)],
        "group": ("src_ip",),
        "measures": {"total_bytes_out": ("sum", "bytes_out"), "flows": ("count", None)},
        "having": [("total_bytes_out", ">=", 10000)],
        "rank": "total_bytes_out",
        "why": "A source sending an unusually large total volume outbound (bytes_out = what src_endpoint sent).",
    },
    {
        "id": "credential_stuffing",
        "title": "Credential stuffing / password spray — failed-auth burst from one source",
        "technique": "T1110", "tactic": "Credential Access", "table": "authentication",
        "where": [("class_uid", "=", 3002), ("status_id", "=", 2)],   # FAILED auth (the corrected CON-AUTH-1 status_id)
        "group": ("src_ip",),
        "measures": {"failed_attempts": ("count", None), "distinct_users": ("distinct", "user")},
        "having": [("failed_attempts", ">=", 5)],
        "rank": "failed_attempts",
        "why": "Many failed logins from one source. distinct_users separates targeted stuffing (few accounts) "
               "from spraying (many) — it is a COUNT, never the usernames.",
    },
    {
        "id": "shadow_copy_deletion",
        "title": "Volume shadow copy deletion — ransomware anti-recovery",
        "technique": "T1490", "tactic": "Impact", "table": "process_activity",
        "where": [("class_uid", "=", 1007), ("cmd_line", "contains", "vssadmin delete shadows")],
        "group": ("device_hostname",),
        "measures": {"executions": ("count", None)},
        "having": [("executions", ">=", 1)],
        "rank": "executions",
        "why": "A process running `vssadmin delete shadows` (or wmic shadowcopy delete) destroys backups "
               "before encryption — a high-signal ransomware pre-cursor. The cmd_line is MATCHED in the "
               "predicate, never surfaced; the finding is a per-host count.",
    },
    {
        "id": "lsass_credential_access",
        "title": "LSASS access — OS credential dumping",
        "technique": "T1003.001", "tactic": "Credential Access", "table": "process_activity",
        "where": [("class_uid", "=", 1007), ("cmd_line", "contains", "lsass")],
        "group": ("device_hostname",),
        "measures": {"events": ("count", None)},
        "having": [("events", ">=", 1)],
        "rank": "events",
        "why": "A process referencing lsass.exe (procdump, comsvcs.dll minidump, or an explicit lsass "
               "cmd_line) is the classic credential-dumping signal. Same discipline: cmd_line matched, the "
               "finding is a per-host count, never the command line itself.",
    },
    {
        "id": "api_bulk_retrieval",
        "title": "Bulk cloud data retrieval — abnormal egress by one identity",
        "technique": "T1530", "tactic": "Collection", "table": "api_activity",
        "where": [("class_uid", "=", 6003)],
        "group": ("actor_user",),
        "measures": {"operations": ("count", None), "total_bytes": ("sum", "bytes_out")},
        "having": [("total_bytes", ">=", 50000)],
        "rank": "total_bytes",
        "why": "One identity pulling an unusually large volume through cloud API operations — the OCSF API "
               "Activity (6003) egress shape of bulk retrieval / staging. Grouped by actor (bounded, "
               "sanitized), measured by a byte sum — never the records.",
    },
]


def _match(r, where):
    return all(op in _OPS and _OPS[op](r.get(f), v) for f, op, v in where)


def _measure(agg, field, group_rows):
    if agg == "count":
        return len(group_rows)
    if agg == "distinct":   # COUNT(DISTINCT field) — a number, never the values themselves
        return len({g.get(field) for g in group_rows})
    vals = [g.get(field) for g in group_rows if isinstance(g.get(field), (int, float))]
    if agg == "sum":
        return sum(vals)
    if agg == "avg":
        return round(sum(vals) / len(vals), 1) if vals else 0
    return 0


# Group fields a finding key may surface — bounded/categorical only. A spec grouping on a free-text
# field (url / user_name / cmd_line / message) would make each group a single record and emit that
# record's raw value as the key — a row leak disguised as an aggregate. The allow-list makes
# aggregate-safety a property of scan()/to_sql(), not just of the two current specs.
_SAFE_GROUP_FIELDS = frozenset({
    "src_ip", "dst_ip", "src_endpoint_ip", "src", "dst_port", "src_port",
    "class_uid", "category_uid", "activity_id", "status_id", "protocol_num",
    # identifier-shaped keys (same risk class as src_ip: attacker-influenceable but bounded, and
    # surfaced only through analyze._safe_key). NOT free-text (cmd_line/url/message) — those stay barred.
    "user", "actor_user", "device_hostname",
})


def validate_spec(d):
    """Reject a detection that could leak rows. Every group field must be on _SAFE_GROUP_FIELDS
    (bounded/categorical); a measure may only count/sum/avg a field, never surface one. Raises
    ValueError on a leaky spec — a programming error caught by the proof, not a runtime surprise."""
    bad = [g for g in d.get("group", ()) if g not in _SAFE_GROUP_FIELDS]
    if bad:
        raise ValueError(
            f"detection '{d.get('id')}' groups on non-allow-listed field(s) {bad} — that would surface "
            f"raw record values as the key. Allowed group fields: {sorted(_SAFE_GROUP_FIELDS)}.")
    return d


def scan(records, detections=None, *, top_n=10):
    """Run every detection over `records` (a list of landed OCSF dicts) and return aggregate-safe
    findings: [{id, title, technique, table, match_count, top: [(safe_key, {measure: number})]}].
    Each spec is validate_spec()'d first (group fields allow-listed); the grouping key is bounded +
    render-escaped via analyze._safe_key; the only other output is numeric measures."""
    out = []
    for d in (detections or DETECTIONS):
        validate_spec(d)
        hits = [r for r in records if isinstance(r, dict) and _match(r, d["where"])]
        groups = {}
        for r in hits:
            groups.setdefault(tuple(r.get(g) for g in d["group"]), []).append(r)
        findings = []
        for key, grp in groups.items():
            m = {name: _measure(agg, field, grp) for name, (agg, field) in d["measures"].items()}
            if all(op in _OPS and _OPS[op](m.get(meas), v) for meas, op, v in d["having"]):
                safe_key = " → ".join(_safe_key(k) for k in key)   # bounded; never a raw value
                findings.append((safe_key, m))
        findings.sort(key=lambda f: -(f[1].get(d["rank"], 0) or 0))
        out.append({"id": d["id"], "title": d["title"], "technique": d["technique"], "table": d["table"],
                    "match_count": len(findings),
                    "top": [(k, {mk: m[mk] for mk in d["measures"]}) for k, m in findings[:top_n]]})
    return out


_AGG_SQL = {"count": "count(*)", "sum": "sum({field})", "avg": "avg({field})",
            "distinct": "count(DISTINCT {field})"}


def _sql_predicate(f, op, v):
    """One WHERE token for the live SQL. 'contains' -> a LIKE substring match (the SQL form of the
    keyword predicate); everything else is a direct comparison. v comes only from code-defined specs,
    never user input, so the literal interpolation is not an attacker SQL-injection surface."""
    if op == "contains":
        return f"{f} LIKE {'%' + str(v) + '%'!r}"
    return f"{f} {op} {v!r}" if isinstance(v, str) else f"{f} {op} {v}"


def to_sql(detection, table):
    """Emit the GROUP BY/HAVING SQL for the live path (run_detections.py over the Iceberg table).
    Same spec as scan(), so the live query and the pure preview can't drift. validate_spec()'d, so the
    SELECTed group columns are bounded/categorical (no free-text column surfaced). CONTRACT: the caller
    MUST route every surfaced key cell through analyze._safe_key before rendering — the SQL result is raw
    and untruncated; the allow-list bounds *which* columns, _safe_key bounds *the values*. The where/group/
    having tokens come only from code-defined specs (not user input), so the interpolation is not an
    attacker SQL-injection surface."""
    d = validate_spec(detection)
    where = " AND ".join(_sql_predicate(f, op, v) for f, op, v in d["where"])
    group = ", ".join(d["group"])
    meas = ", ".join(f"{_AGG_SQL[agg].format(field=field)} AS {name}"
                     for name, (agg, field) in d["measures"].items())
    having = " AND ".join(f"{meas} {op} {v}" for meas, op, v in d["having"])
    return (f"SELECT {group}, {meas} FROM {table} WHERE {where} "
            f"GROUP BY {group} HAVING {having} ORDER BY {d['rank']} DESC LIMIT 20")


def demo_records(samples_dir=None):
    """Landed-OCSF records for the Analyze detection preview: the Zeek 4001 gold sample + a planted
    high-egress source, so the worked detections fire over a known distribution. The live version runs
    run_detections.py over the real landed ocsf.network_activity table."""
    import json
    import os
    sd = samples_dir or os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                      "..", "config", "samples"))
    try:
        recs = [json.loads(line) for line in open(os.path.join(sd, "zeek_conn.ocsf.expected.ndjson"))
                if line.strip()]
    except Exception:  # noqa: BLE001 - the preview degrades to the planted rows only
        recs = []
    recs += [{"class_uid": 4001, "activity_id": 6, "src_ip": "10.0.1.200", "dst_ip": "198.51.100.9",
              "dst_port": 443, "bytes_in": 100, "bytes_out": 5000} for _ in range(3)]
    # planted failed-auth burst (3002) for the credential-stuffing hunt: one source, 6 failed logins
    # across 6 distinct users (a spray), plus a couple of benign successes that must NOT fire.
    recs += [{"class_uid": 3002, "category_uid": 3, "activity_id": 1, "status_id": 2,
              "src_ip": "203.0.113.99", "user": f"user{i}@acme.example"} for i in range(6)]
    recs += [{"class_uid": 3002, "category_uid": 3, "activity_id": 1, "status_id": 1,
              "src_ip": "10.0.5.5", "user": "alice@acme.example"} for _ in range(2)]
    # process activity (1007): a host running ransomware anti-recovery + a credential-dump tool, plus a
    # benign process that must NOT fire (cmd_line is matched in the predicate, never surfaced).
    recs += [{"class_uid": 1007, "category_uid": 1, "activity_id": 1, "device_hostname": "FIN-WS-07",
              "process_name": "cmd.exe", "cmd_line": "vssadmin delete shadows /all /quiet"},
             {"class_uid": 1007, "category_uid": 1, "activity_id": 1, "device_hostname": "FIN-WS-07",
              "process_name": "procdump64.exe", "cmd_line": "procdump -ma lsass.exe c:\\temp\\out.dmp"},
             {"class_uid": 1007, "category_uid": 1, "activity_id": 1, "device_hostname": "HR-WS-02",
              "process_name": "outlook.exe", "cmd_line": "outlook.exe /recycle"}]
    # api activity (6003): one identity bulk-retrieving (3 x 25000 = 75000 -> fires), one benign low-volume.
    recs += [{"class_uid": 6003, "category_uid": 6, "activity_id": 2, "actor_user": "svc_backup@acme.example",
              "api_operation": "GetObject", "bytes_out": 25000} for _ in range(3)]
    recs += [{"class_uid": 6003, "category_uid": 6, "activity_id": 2, "actor_user": "analyst@acme.example",
              "api_operation": "GetObject", "bytes_out": 800} for _ in range(2)]
    return recs


def _class_of(d):
    """The OCSF class_uid a spec runs over (from its where clause), for the catalog view."""
    return next((v for f, op, v in d["where"] if f == "class_uid"), None)


def library_catalog(detections=None):
    """The hunt library as a documented catalog (no data needed): each hunt's id, title, ATT&CK
    technique + tactic, the OCSF class/table it runs over, and the rationale. This is the 'what hunts do
    I have' view; scan() is the 'what fired' view. Every spec is validate_spec()'d (group fields
    allow-listed), so the catalog only lists hunts that are structurally aggregate-safe."""
    out = []
    for d in (detections or DETECTIONS):
        validate_spec(d)
        out.append({"id": d["id"], "title": d["title"], "technique": d["technique"],
                    "tactic": d.get("tactic", "—"), "table": d["table"],
                    "class_uid": _class_of(d), "why": d.get("why", "")})
    return out


def hunt_library_panel(mo, ui, detections=None):
    """The hunt-library catalog — the documented, runnable set of hunts, grouped by ATT&CK tactic."""
    cat = library_catalog(detections)
    by_tactic = {}
    for h in cat:
        by_tactic.setdefault(h["tactic"], []).append(h)
    sections = []
    for tactic in sorted(by_tactic):
        rows = "\n".join(
            f"| `{h['technique']}` | {h['title']} | OCSF {h['class_uid']} |"
            for h in by_tactic[tactic])
        sections.append(f"**{tactic}**\n\n| Technique | Hunt | Class |\n|---|---|---|\n{rows}")
    return ui.panel(mo,
        ui.header(mo, "Hunt library — the catalog of detections (runnable over landed OCSF)"),
        mo.md(f"**{len(cat)} hunts**, each a declarative spec that runs two ways: a pure-Python preview "
              "and the GROUP BY/HAVING SQL over the Iceberg table at scale (so the preview and the live "
              "query can't drift). Every finding is an aggregate — a bounded key plus counts, never a raw "
              "row — and the cmd_line keyword hunts MATCH on the command line without ever surfacing it.\n\n"
              + "\n\n".join(sections)))


def detections_panel(mo, ui, findings, *, source_note=""):
    """Render the detection findings as an aggregate-safe scorecard (counts + bounded keys only)."""
    blocks = []
    for f in findings:
        fired = f["match_count"] > 0
        head = f"{'🔴' if fired else '🟢'} **{f['title']}** &nbsp;·&nbsp; `{f['technique']}` &nbsp;·&nbsp; {f['match_count']} finding(s)"
        rows = []
        for key, m in f["top"]:
            meas = " · ".join(f"{mk.replace('_', ' ')} {mv}" for mk, mv in m.items())
            rows.append(f"&nbsp;&nbsp;`{key}` — {meas}")
        blocks.append(ui.note(mo, "warn" if fired else "info", "",
                              head + ("<br/>" + "<br/>".join(rows) if rows else "")))
    return ui.panel(mo,
        ui.header(mo, "Detections — hunts over the landed OCSF (aggregate-safe)"),
        mo.md("Worked detections run over the landed OCSF table. Each result is an **aggregate** — a "
              "bounded grouping key plus counts — never a raw event row (real telemetry is a "
              "prompt-injection surface). " + source_note),
        *blocks,
    )
