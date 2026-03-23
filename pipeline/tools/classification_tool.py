from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict

logger = logging.getLogger("pipeline.classification")

PDF_EXTENSIONS = {".pdf"}
XBRL_EXTENSIONS = {".xbrl", ".ixbrl", ".html"}
YEAR_RE = re.compile(r"(\d{4})")


def classify_report(file_path: str) -> str:
    suffix = Path(file_path).suffix.lower()
    if suffix in PDF_EXTENSIONS:
        return "pdf"
    if suffix in XBRL_EXTENSIONS:
        return "xbrl"
    return "unknown"


def extract_year(filename: str) -> int | None:
    match = YEAR_RE.search(filename)
    if match:
        year = int(match.group(1))
        if 1990 <= year <= 2100:
            return year
    return None


def classify_document(file_path: str) -> Dict[str, Any]:
    name_lower = Path(file_path).name.lower()
    report_type = classify_report(file_path)
    year = extract_year(name_lower)
    
    basis = "annual"
    if "year of account" in name_lower or "closed" in name_lower:
        basis = "year_of_account"

    if report_type == "unknown":
        logger.warning("Unable to classify document %s", file_path)
    if year is None:
        logger.warning("Unable to extract year from %s", file_path)

    return {"path": file_path, "type": report_type, "year": year, "basis": basis}
