from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any


WORKSPACE = Path(r"C:\Users\Administrator\Documents\Codex\2026-09-23\history-data-sync-v066")
ENGINE = Path(
    r"D:\C_disk_move_80GB_20261002\Users\Administrator\Documents\Codex\2026-09-25"
    r"\vip\research\vip_formula_engine"
)
SOURCE_CSV = WORKSPACE / "VIP100_QUEUE_STATE_MISMATCH_47_REVIEW_20261021_214118.csv"
SOURCE_JSON = WORKSPACE / "VIP100_QUEUE_STATE_MISMATCH_47_REVIEW_20261021_214118.json"
EXPECTED_ALGORITHM_HASH = "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"
PROTECTED_ISSUES = {str(issue) for issue in range(3486466, 3486473)}
ELIGIBLE_STATES = {"WAITING_INPUT", "READY", "RETRY", "PROCESSING", "PUBLISHED", "INGESTED"}
CODE_FILES = (
    ENGINE / "forward_gap_prevention_v1.py",
    ENGINE / "vip100_production_v2.py",
    ENGINE / "test_forward_gap_prevention_v1.py",
    ENGINE / "test_forward_observation_v1.py",
    ENGINE / "test_vip100_import_queue_reconciliation.py",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical(document: object) -> bytes:
    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def read_json(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict):
        raise ValueError(f"expected JSON object: {path}")
    return document


def parse_time(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def read_only_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
        connection.close()
        raise RuntimeError(f"query_only could not be enabled: {path}")
    connection.execute("BEGIN")
    return connection


def file_metadata(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def validate_prediction(path: Path, issue: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    result: dict[str, Any] = {"path": str(path), "exists": path.is_file()}
    if not path.is_file():
        return None, result | {"valid": False, "error": "file_missing"}
    try:
        document = read_json(path)
        records = document.get("records")
        identities = [
            (str(row.get("algorithm_id")), str(row.get("formulaText")))
            for row in records or []
        ]
        history = [str(value) for value in document.get("history_issues", [])]
        expected_history = [str(int(issue) - offset) for offset in range(1, 8)]
        valid = (
            str(document.get("issue")) == issue
            and document.get("source") == "VIP100_LOCAL_V2"
            and document.get("algorithm_hash") == EXPECTED_ALGORITHM_HASH
            and document.get("prediction_count") == 100
            and isinstance(records, list)
            and len(records) == 100
            and len(set(identities)) == 100
            and all(left and right for left, right in identities)
            and history == expected_history
        )
        return document, result | {
            "valid": valid,
            "sha256": sha256(path),
            "algorithm_hash": document.get("algorithm_hash"),
            "record_count": len(records or []),
            "unique_algorithm_identity_count": len(set(identities)),
            "generated_at": document.get("generated_at"),
            "error": None if valid else "prediction_content_validation_failed",
        }
    except Exception as exc:
        return None, result | {"valid": False, "error": f"{type(exc).__name__}: {exc}"}


def validate_outcome(path: Path, issue: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    result: dict[str, Any] = {"path": str(path), "exists": path.is_file()}
    if not path.is_file():
        return None, result | {"valid": False, "error": "file_missing"}
    try:
        document = read_json(path)
        valid = str(document.get("issue")) == issue and document.get("source") == "YU28"
        return document, result | {
            "valid": valid,
            "sha256": sha256(path),
            "draw_time": document.get("draw_time"),
            "number": document.get("number"),
            "error": None if valid else "outcome_content_validation_failed",
        }
    except Exception as exc:
        return None, result | {"valid": False, "error": f"{type(exc).__name__}: {exc}"}


def validate_publication_evidence(
    issue: str,
    prediction_path: Path,
    prediction: dict[str, Any] | None,
    outcome: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:
    receipt_path = ENGINE / "data" / "vip100_production_v2" / "prediction_receipts" / f"{issue}.json"
    bundle_path = ENGINE / "data" / "vip100_production_v2" / "atomic_publications" / f"{issue}.json"
    result: dict[str, Any] = {
        "receipt_path": str(receipt_path),
        "receipt_exists": receipt_path.is_file(),
        "bundle_path": str(bundle_path),
        "bundle_exists": bundle_path.is_file(),
    }
    if not receipt_path.is_file() or not bundle_path.is_file():
        return None, None, result | {"valid": False, "error": "receipt_or_atomic_bundle_missing"}
    if prediction is None or outcome is None:
        return None, None, result | {"valid": False, "error": "prediction_or_outcome_invalid"}
    try:
        receipt = read_json(receipt_path)
        bundle = read_json(bundle_path)
        canonical_hash = hashlib.sha256(canonical(prediction)).hexdigest()
        raw_hash = sha256(prediction_path)
        draw_time = parse_time(outcome["draw_time"])
        valid = (
            str(receipt.get("issue")) == issue
            and receipt.get("algorithm_hash") == EXPECTED_ALGORITHM_HASH
            and receipt.get("prediction_count") == 100
            and receipt.get("sha256") in {canonical_hash, raw_hash}
            and bundle.get("issue") == issue
            and bundle.get("prediction") == prediction
            and bundle.get("receipt") == receipt
            and parse_time(prediction["generated_at"]) < draw_time
            and parse_time(receipt["sealed_at"]) < draw_time
            and parse_time(bundle["committed_at"]) < draw_time
        )
        return receipt, bundle, result | {
            "valid": valid,
            "receipt_sha256": sha256(receipt_path),
            "receipt_sealed_at": receipt.get("sealed_at"),
            "bundle_sha256": sha256(bundle_path),
            "bundle_committed_at": bundle.get("committed_at"),
            "error": None if valid else "publication_evidence_validation_failed",
        }
    except Exception as exc:
        return None, None, result | {"valid": False, "error": f"{type(exc).__name__}: {exc}"}


def verify_production_rows(
    connection: sqlite3.Connection,
    issue: str,
    prediction: dict[str, Any] | None,
    prediction_result: dict[str, Any],
    outcome_result: dict[str, Any],
) -> dict[str, Any]:
    period = connection.execute("SELECT * FROM production_periods WHERE issue=?", (int(issue),)).fetchone()
    rows = connection.execute(
        "SELECT * FROM production_predictions WHERE issue=? ORDER BY position", (int(issue),)
    ).fetchall()
    if period is None:
        return {"period_present": False, "prediction_row_count": len(rows), "exact_match": False}
    exact_rows = False
    if prediction is not None and len(rows) == 100:
        expected = prediction.get("records") or []
        exact_rows = len(expected) == 100 and all(
            int(row["position"]) == index
            and str(row["algorithm_id"]) == str(item.get("algorithm_id"))
            and str(row["formula"]) == str(item.get("formulaText"))
            and int(row["prediction"]) == int(item.get("local_prediction"))
            and row["source"] == "VIP100_LOCAL_V2"
            and int(row["hit"]) == int(int(item.get("local_prediction")) == int(period["actual_sum"]))
            for index, (row, item) in enumerate(zip(rows, expected), start=1)
        )
    period_match = (
        period["algorithm_set_sha256"] == EXPECTED_ALGORITHM_HASH
        and int(period["prediction_count"]) == 100
        and period["source"] == "VIP100_LOCAL_V2"
        and period["prediction_sha256"] == prediction_result.get("sha256")
        and period["outcome_sha256"] == outcome_result.get("sha256")
    )
    return {
        "period_present": True,
        "prediction_row_count": len(rows),
        "algorithm_hash": period["algorithm_set_sha256"],
        "stored_prediction_sha256": period["prediction_sha256"],
        "stored_outcome_sha256": period["outcome_sha256"],
        "period_hashes_and_metadata_match": period_match,
        "prediction_rows_exact_match": exact_rows,
        "exact_match": period_match and exact_rows,
    }


def classify(
    issue: str,
    queue: dict[str, Any] | None,
    outbox: dict[str, Any] | None,
    prediction_result: dict[str, Any],
    outcome_result: dict[str, Any],
    publication_result: dict[str, Any],
    production_result: dict[str, Any],
) -> tuple[str, str, str]:
    if issue in PROTECTED_ISSUES or (queue and queue.get("state") == "MISSED_FORWARD"):
        return "PROTECTED", "Preserve protected terminal history.", "No regeneration, import, or queue transition."
    if queue is None:
        return "STATE_CONFLICT", "Queue row is missing.", "No inferred queue row or automatic transition."
    state = str(queue.get("state"))
    if state not in ELIGIBLE_STATES:
        return "STATE_CONFLICT", f"Queue state {state} is not accepted by the recovery implementation.", "No queue transition."
    if not prediction_result.get("valid") or not outcome_result.get("valid") or not production_result.get("exact_match"):
        return "MISSING_REQUIRED_EVIDENCE", "Prediction, outcome, or exact production import evidence is incomplete.", "No reimport and no queue transition."
    if not publication_result.get("valid"):
        return "MISSING_REQUIRED_EVIDENCE", "Verified receipt and atomic bundle are required by the recovery implementation.", "Do not fabricate receipt/bundle, reimport, or call mark_ingested."
    if state in {"PUBLISHED", "INGESTED"}:
        if queue.get("receipt_status") != "PUBLISHED":
            return "STATE_CONFLICT", "Published recovery requires receipt_status=PUBLISHED.", "No receipt-status rewrite."
        if queue.get("prediction_hash") not in {None, prediction_result.get("sha256")}:
            return "STATE_CONFLICT", "Queue prediction hash conflicts with verified prediction.", "No overwrite."
        if outbox and outbox.get("state") not in {"PENDING", "INGESTED"}:
            return "STATE_CONFLICT", "Outbox state is not recoverable.", "No outbox overwrite."
    elif outbox is not None:
        return "STATE_CONFLICT", "Pre-publish queue state already has an outbox row.", "No duplicate or outbox overwrite."
    return (
        "ELIGIBLE_FOR_RECONCILIATION_REVIEW",
        "All immutable publication and import evidence is valid; a future write still requires fresh compare-and-set review.",
        "Review only; do not execute reconciliation in this audit.",
    )


def main() -> None:
    started = datetime.now().astimezone()
    source_document = read_json(SOURCE_JSON)
    source_rows = source_document.get("records") or []
    with SOURCE_CSV.open("r", encoding="utf-8-sig", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    issues = [str(row["target_issue"]) for row in source_rows]
    csv_issues = [str(row["target_issue"]) for row in csv_rows]
    if len(issues) != 47 or len(set(issues)) != 47 or issues != csv_issues:
        raise RuntimeError("source audit does not contain one identical ordered 47-issue list")

    queue_path = Path(source_document["scope"]["queue_database"])
    production_path = Path(source_rows[0]["production_database_path"])
    source_hashes_before = {str(path): sha256(path) for path in (SOURCE_CSV, SOURCE_JSON)}
    code_hashes = {str(path): sha256(path) for path in CODE_FILES}
    queue_hash_before = sha256(queue_path)
    queue_metadata_before = file_metadata(queue_path)
    production_metadata_before = file_metadata(production_path)

    queue_connection = read_only_connection(queue_path)
    production_connection = read_only_connection(production_path)
    queue_data_version_before = queue_connection.execute("PRAGMA data_version").fetchone()[0]
    production_data_version_before = production_connection.execute("PRAGMA data_version").fetchone()[0]
    records: list[dict[str, Any]] = []
    try:
        for issue in issues:
            queue_row = queue_connection.execute(
                "SELECT * FROM issue_queue WHERE target_issue=?", (issue,)
            ).fetchone()
            outbox_row = queue_connection.execute(
                "SELECT * FROM strategy_outbox WHERE target_issue=?", (issue,)
            ).fetchone()
            queue = dict(queue_row) if queue_row else None
            outbox = dict(outbox_row) if outbox_row else None
            prediction_path = ENGINE / "data" / "vip100_production_v2" / "predictions" / f"{issue}.json"
            outcome_path = ENGINE / "data" / "vip100_production_v2" / "outcomes" / f"{issue}.json"
            prediction, prediction_result = validate_prediction(prediction_path, issue)
            outcome, outcome_result = validate_outcome(outcome_path, issue)
            _, _, publication_result = validate_publication_evidence(
                issue, prediction_path, prediction, outcome
            )
            production_result = verify_production_rows(
                production_connection,
                issue,
                prediction,
                prediction_result,
                outcome_result,
            )
            category, reason, prohibition = classify(
                issue,
                queue,
                outbox,
                prediction_result,
                outcome_result,
                publication_result,
                production_result,
            )
            records.append(
                {
                    "target_issue": issue,
                    "queue": queue,
                    "expected_old_state": queue.get("state") if queue else None,
                    "outbox": outbox,
                    "prediction": prediction_result,
                    "outcome": outcome_result,
                    "publication_evidence": publication_result,
                    "production_import": production_result,
                    "historical_protected": issue in PROTECTED_ISSUES,
                    "latest_recovery_state_allowed": bool(queue and queue.get("state") in ELIGIBLE_STATES),
                    "idempotent_reimport_check": production_result.get("exact_match", False),
                    "concurrency_guard_required": "Re-read expected old state and all evidence; conditional update must affect exactly one row.",
                    "classification": category,
                    "classification_reason": reason,
                    "prohibited_actions": prohibition,
                    "recommended_action": (
                        "Human review of a separately authorized compare-and-set reconciliation plan."
                        if category == "ELIGIBLE_FOR_RECONCILIATION_REVIEW"
                        else "Preserve current production import and queue state; obtain missing evidence or resolve conflict."
                    ),
                }
            )
        queue_data_version_after = queue_connection.execute("PRAGMA data_version").fetchone()[0]
        production_data_version_after = production_connection.execute("PRAGMA data_version").fetchone()[0]
    finally:
        queue_connection.rollback()
        production_connection.rollback()
        queue_total_changes = queue_connection.total_changes
        production_total_changes = production_connection.total_changes
        queue_connection.close()
        production_connection.close()

    queue_hash_after = sha256(queue_path)
    queue_metadata_after = file_metadata(queue_path)
    production_metadata_after = file_metadata(production_path)
    source_hashes_after = {str(path): sha256(path) for path in (SOURCE_CSV, SOURCE_JSON)}
    counts = {category: 0 for category in (
        "ELIGIBLE_FOR_RECONCILIATION_REVIEW",
        "MISSING_REQUIRED_EVIDENCE",
        "STATE_CONFLICT",
        "PROTECTED",
        "UNKNOWN",
    )}
    for record in records:
        counts[record["classification"]] += 1

    timestamp = started.strftime("%Y%m%d_%H%M%S")
    json_path = WORKSPACE / f"VIP100_HISTORICAL_RECONCILIATION_ELIGIBILITY_{timestamp}.json"
    csv_path = WORKSPACE / f"VIP100_HISTORICAL_RECONCILIATION_ELIGIBILITY_{timestamp}.csv"
    if json_path.exists() or csv_path.exists():
        raise FileExistsError("unique audit output already exists")
    document = {
        "title": "VIP100 47 historical queue records: read-only reconciliation eligibility audit",
        "notice": "Audit recommendation only. This is not an execution instruction and performs no reconciliation.",
        "audit_started_at": started.isoformat(),
        "audit_finished_at": datetime.now().astimezone().isoformat(),
        "source_audit": {
            "csv_path": str(SOURCE_CSV),
            "json_path": str(SOURCE_JSON),
            "hashes_before": source_hashes_before,
            "hashes_after": source_hashes_after,
            "unchanged": source_hashes_before == source_hashes_after,
            "issue_count": len(issues),
            "issues": issues,
        },
        "implementation_sha256": code_hashes,
        "state_machine_review": {
            "pre_publish_states": sorted(ELIGIBLE_STATES - {"PUBLISHED", "INGESTED"}),
            "published_recovery_states": ["PUBLISHED", "INGESTED"],
            "required_evidence": [
                "valid 100-row prediction with expected algorithm hash",
                "valid YU28 outcome",
                "exact existing production import or idempotent insert_exact result",
                "valid pre-draw receipt",
                "valid matching pre-draw atomic bundle",
                "compatible queue/outbox state",
            ],
            "missing_receipt_or_bundle_policy": "Block; never fabricate evidence or call mark_ingested.",
        },
        "classification_counts": counts,
        "records": records,
        "readonly_proof": {
            "sqlite_uri_mode": "ro",
            "pragma_query_only": True,
            "transactions": "BEGIN then ROLLBACK",
            "queue_total_changes": queue_total_changes,
            "production_total_changes": production_total_changes,
            "queue_data_version_before": queue_data_version_before,
            "queue_data_version_after": queue_data_version_after,
            "production_data_version_before": production_data_version_before,
            "production_data_version_after": production_data_version_after,
            "queue_sha256_before": queue_hash_before,
            "queue_sha256_after": queue_hash_after,
            "queue_metadata_before": queue_metadata_before,
            "queue_metadata_after": queue_metadata_after,
            "production_metadata_before": production_metadata_before,
            "production_metadata_after": production_metadata_after,
            "production_full_sha256": "NOT_COMPUTED_216GB_ACTIVE_DB",
        },
    }
    json_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    csv_fields = [
        "target_issue", "queue_state", "expected_old_state", "queue_updated_at",
        "queue_receipt_status", "queue_ingest_status", "queue_prediction_hash",
        "outbox_present", "outbox_state", "prediction_path", "prediction_sha256",
        "prediction_valid", "prediction_algorithm_hash", "prediction_record_count",
        "outcome_path", "outcome_sha256", "outcome_valid", "receipt_path",
        "receipt_exists", "bundle_path", "bundle_exists", "publication_evidence_valid",
        "publication_evidence_error", "production_period_present", "production_prediction_rows",
        "production_exact_match", "historical_protected", "latest_recovery_state_allowed",
        "idempotent_reimport_check", "classification", "classification_reason",
        "prohibited_actions", "recommended_action", "concurrency_guard_required",
    ]
    with csv_path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=csv_fields)
        writer.writeheader()
        for record in records:
            queue = record["queue"] or {}
            outbox = record["outbox"] or {}
            prediction = record["prediction"]
            outcome = record["outcome"]
            publication = record["publication_evidence"]
            production = record["production_import"]
            writer.writerow({
                "target_issue": record["target_issue"],
                "queue_state": queue.get("state"),
                "expected_old_state": record["expected_old_state"],
                "queue_updated_at": queue.get("updated_at"),
                "queue_receipt_status": queue.get("receipt_status"),
                "queue_ingest_status": queue.get("ingest_status"),
                "queue_prediction_hash": queue.get("prediction_hash"),
                "outbox_present": bool(record["outbox"]),
                "outbox_state": outbox.get("state"),
                "prediction_path": prediction.get("path"),
                "prediction_sha256": prediction.get("sha256"),
                "prediction_valid": prediction.get("valid"),
                "prediction_algorithm_hash": prediction.get("algorithm_hash"),
                "prediction_record_count": prediction.get("record_count"),
                "outcome_path": outcome.get("path"),
                "outcome_sha256": outcome.get("sha256"),
                "outcome_valid": outcome.get("valid"),
                "receipt_path": publication.get("receipt_path"),
                "receipt_exists": publication.get("receipt_exists"),
                "bundle_path": publication.get("bundle_path"),
                "bundle_exists": publication.get("bundle_exists"),
                "publication_evidence_valid": publication.get("valid"),
                "publication_evidence_error": publication.get("error"),
                "production_period_present": production.get("period_present"),
                "production_prediction_rows": production.get("prediction_row_count"),
                "production_exact_match": production.get("exact_match"),
                "historical_protected": record["historical_protected"],
                "latest_recovery_state_allowed": record["latest_recovery_state_allowed"],
                "idempotent_reimport_check": record["idempotent_reimport_check"],
                "classification": record["classification"],
                "classification_reason": record["classification_reason"],
                "prohibited_actions": record["prohibited_actions"],
                "recommended_action": record["recommended_action"],
                "concurrency_guard_required": record["concurrency_guard_required"],
            })

    print(json.dumps({
        "json_path": str(json_path),
        "json_sha256": sha256(json_path),
        "csv_path": str(csv_path),
        "csv_sha256": sha256(csv_path),
        "classification_counts": counts,
        "readonly_proof": document["readonly_proof"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
