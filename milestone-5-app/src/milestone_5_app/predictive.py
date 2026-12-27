"""Rules-first predictive maintenance (S4, MISSION 4.4).

**Rules first, ML later — in that order, and only in that order.** The
seed rules are the anomaly trio's patterns (dwell, ts-regression, count
drift — the same kinds S3's detectors read): each finding kind maps to
one recommendation template, every recommendation is marked ADVISORY,
cites the events it derives from, and is never executed — there is no
write-back path from this layer anywhere in the twin. Governance
([09] §6.2.2, intermediate autonomy): recommend / explain / human
approves. The sim lane proposes; a human decides (m1 ``advise.py``
stance, inherited verbatim).

Planted failure history
-----------------------
The rules fire on planted history: the seeded scenario runs (injection
scenarios through the real process engine and the real DES engine —
count_shortfall, ts_desync; what-if runs — bottleneck and friends). A
clean contract run is a fixture, not a failure history; the injected
runs are the history the rules get judged against. Every rule firing
names itself and cites its evidence rows (test-gated).

The ML seam (documented, not built)
-----------------------------------
ROADMAP 4.4: ML only after failure history exists — which we don't have
yet. One clean contract plus injected scenarios is a test fixture, not
a failure history, and a ranker trained on fixtures is how PoCs get
laughed at. The seam is this module's boundary: ``recommend()`` takes
findings and emits ADVISORY recommendations. When failure history
exists, an ML ranker slots in at the same boundary — it consumes the
same findings/history and emits the same recommendations; nothing
downstream changes. Not built. Documented here so it is not faked.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from . import deviation

# --- the seed rules (anomaly.py patterns, one per finding kind) --------------
# Templates cite the numbers the finding carries; a human reads them.
SEED_RULES: dict[str, str] = {
    "dwell_deviation": (
        "inspect the {subject} station before the next batch — dwell ran "
        "{delta:+.1f} min past plan ({expected:.0f} -> {actual:.0f} min); "
        "the queue is the signal, a human decides what it means"),
    "ts_regression": (
        "check feed ordering/clocking for {subject} — records run backwards "
        "or a child precedes its parent; backwards timestamps break every "
        "time-based analysis downstream"),
    "count_drift": (
        "reconcile the {subject} count — plan said {expected:.0f}, the log "
        "counted {actual:.0f} ({delta:+.0f}); verify counter hardware and "
        "the spare pool before trusting downstream numbers"),
}

ML_SEAM = (
    "Rules first. ML only after failure history exists — which we don't "
    "have yet (ROADMAP 4.4): one clean contract plus injected scenarios "
    "is a test fixture, not a failure history. The seam is recommend()'s "
    "boundary: an ML ranker consumes the same findings and emits the same "
    "ADVISORY recommendations; nothing downstream changes. Not built; "
    "documented so it is not faked.")

STANCE = (
    "ADVISORY only — human approves (m1 advise.py stance, [09] §6.2.2). "
    "This layer recommends, explains, and cites; there is no write-back "
    "path from here anywhere in the twin.")


@dataclass(frozen=True)
class Recommendation:
    recommendation_id: str   # ADV-nnnnnn, derived per lane dump
    status: str              # always "ADVISORY" — human approves
    rule: str                # the seed rule that fired (finding kind)
    kind: str                # finding kind this answers
    severity: str            # inherited from the finding
    subject: str             # station step or entity id
    recommendation: str      # the template, filled with the finding's numbers
    evidence: tuple          # the exact event ids the finding derives from


def recommend(findings: list[deviation.Finding]) -> list[Recommendation]:
    """Findings -> ADVISORY recommendations, one per finding whose kind
    has a seed rule. Pure: no I/O, no execution, no write-back.

    Advice is keyed on finding KIND, not on lane — the signature used to
    promise lane scoping it never delivered; dropped rather than fake."""
    recs: list[Recommendation] = []
    for i, f in enumerate(findings, start=1):
        template = SEED_RULES.get(f.kind)
        if template is None:
            continue    # an unknown kind gets no advice, never a guess
        numbers: dict[str, object] = {"subject": f.subject}
        if f.expected is not None:
            numbers.update(expected=f.expected, actual=f.actual,
                           delta=f.delta)
        recs.append(Recommendation(
            recommendation_id=f"ADV-{i:06d}", status="ADVISORY",
            rule=f.kind, kind=f.kind, severity=f.severity,
            subject=f.subject,
            recommendation=template.format(**numbers),
            evidence=f.evidence,
        ))
    return recs


def analyze(log_path: Path, lane: str,
            plan: dict[str, float]) -> dict:
    """Scan one lane's log (via the S3 detectors — single source of
    truth for findings) and build the recommendation report. No writes."""
    events = deviation._records(log_path)
    findings = deviation.scan_lane(events, plan, lane)
    recs = recommend(findings)
    by_rule: dict[str, int] = {}
    for r in recs:
        by_rule[r.rule] = by_rule.get(r.rule, 0) + 1
    return {
        "lane": lane,
        "scanned_log": str(log_path),
        "log_sha256": deviation._sha256(log_path),
        "rules": dict(SEED_RULES),
        "by_rule": by_rule,
        "recommendations": [asdict(r) for r in recs],
        "ml_seam": ML_SEAM,
        "stance": STANCE,
    }


def write_sidecars(out_dir: Path, report: dict) -> tuple[Path, Path]:
    """Fully regenerate the lane's sidecar log + report (derived files;
    the canonical log is never touched)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "recommendations.jsonl"
    lines = [json.dumps(r, sort_keys=True)
             for r in report["recommendations"]]
    log_path.write_text("\n".join(lines) + ("\n" if lines else ""))
    report_path = out_dir / "recommendations-report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True)
                           + "\n")
    return log_path, report_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="m5-predictive",
        description="Rules-first predictive maintenance: the anomaly "
                    "trio's seed rules turn findings into ADVISORY "
                    "recommendations (human approves; nothing executes). "
                    "ML is a documented seam, not built. Read-only: "
                    "canonical logs are never mutated.")
    parser.add_argument("--lane", choices=("physical", "sim", "both"),
                        default="both", help="which lane to recommend on")
    parser.add_argument("--run-dir", default=".",
                        help="project root holding run/ and sim-run/")
    parser.add_argument("--seed", type=int, default=42,
                        help="seed for deriving the sim plan (default 42)")
    args = parser.parse_args(argv)

    root = Path(args.run_dir)
    lanes = []
    if args.lane in ("physical", "both"):
        lanes.append(("physical", root / "run" / "events.jsonl",
                      deviation.physical_plan(), root / "run"))
    if args.lane in ("sim", "both"):
        sim_log = root / "sim-run" / "events.jsonl"
        if not sim_log.exists():
            if args.lane == "sim":
                parser.error(f"no sim log at {sim_log} — run m5-sim first")
            # --lane both: a missing sim lane is skipped, not fatal
        else:
            lanes.append(("sim", sim_log, deviation.sim_plan(seed=args.seed),
                          root / "sim-run"))

    for lane, log_path, plan, out_dir in lanes:
        if not log_path.exists():
            print(f"{lane}: no log at {log_path} — skipped")
            continue
        before = deviation._sha256(log_path)
        report = analyze(log_path, lane, plan)
        sidecar, report_path = write_sidecars(out_dir, report)
        after = deviation._sha256(log_path)
        deviation.require_log_untouched(lane, before, after,
                                        "recommendation run")
        rules = ", ".join(f"{k}={v}" for k, v in
                          sorted(report["by_rule"].items())) or "none"
        print(f"{lane}: {len(report['recommendations'])} recommendation(s) "
              f"({rules}) — ADVISORY, human approves -> {sidecar}")


__all__ = ["Recommendation", "SEED_RULES", "ML_SEAM", "STANCE", "recommend",
           "analyze", "write_sidecars", "main"]
