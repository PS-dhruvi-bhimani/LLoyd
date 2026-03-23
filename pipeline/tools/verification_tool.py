import logging
from typing import Any, Dict, List

logger = logging.getLogger("pipeline.verification")

# Confidence thresholds
_ACCEPTED_MIN = 0.9
_WARNING_MIN = 0.7


def annotate_statuses(financials: Dict[str, Any]) -> None:
    """In-place: add validation_status and review_status to each concept entry."""
    for concept, entry in financials.items():
        if not isinstance(entry, dict):
            continue
        has_value = entry.get("value_normalized") is not None or entry.get("value_raw") is not None
        confidence = float(entry.get("confidence", 0.0))

        if not has_value:
            entry["validation_status"] = "failed"
            entry["review_status"] = "review"
        elif confidence >= _ACCEPTED_MIN:
            entry["validation_status"] = "passed"
            entry["review_status"] = "accepted"
        elif confidence >= _WARNING_MIN:
            entry["validation_status"] = "passed"
            entry["review_status"] = "warning"
        else:
            entry["validation_status"] = "failed"
            entry["review_status"] = "review"


def verify_dataset(syndicate_id: str, reports: List[Dict[str, Any]]) -> Dict[str, Any]:
    logger.info("Verifying dataset for syndicate %s (%d reports)", syndicate_id, len(reports))
    issues = []
    
    for report in reports:
        year = report.get("year")
        financials = report.get("financials", {})

        # Annotate each concept with statuses
        annotate_statuses(financials)

        # Check for essentially empty extractions
        populated = sum(
            1 for entry in financials.values()
            if isinstance(entry, dict) and entry.get("value_normalized") is not None
        )
        if populated == 0:
            issues.append(f"Year {year}: No financial values extracted.")
            
    if not issues:
        logger.info("Dataset verification passed for %s.", syndicate_id)
        return {"status": "passed", "issues": []}
    else:
        logger.warning("Dataset verification found issues for %s: %s", syndicate_id, issues)
        return {"status": "failed", "issues": issues}
