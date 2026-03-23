"""
Normalization tool for merging XBRL and PDF facts.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

logger = logging.getLogger("pipeline.normalize_tool")


def normalize_data(
    taxonomy_concepts: List[str],
    xbrl_data: Dict[str, Any],
    pdf_data: Dict[str, Any],
    taxonomy_types: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    """Merge facts and ensure one entry per taxonomy concept."""
    if taxonomy_types is None:
        taxonomy_types = {}

    merged: Dict[str, Any] = {}

    # 1. Start with PDF data
    for fact in pdf_data.get("facts", []):
        concept = fact["concept"]
        if concept not in taxonomy_concepts:
            continue
        merged[concept] = fact

    # 2. Layer XBRL data (prioritize over PDF for same year)
    for fact in xbrl_data.get("facts", []):
        concept = fact["concept"]
        if concept not in taxonomy_concepts:
            continue
        # XBRL is authoritative for the same concept
        merged[concept] = fact

    # 3. Build rich per-concept output
    final_output: Dict[str, Any] = {}
    for concept in taxonomy_concepts:
        if concept in merged:
            raw_fact = merged[concept]
            field_type = taxonomy_types.get(concept, "numeric")
            raw_val = raw_fact.get("value")
            num_val = raw_fact.get("numeric_value")

            if field_type == "numeric" and num_val is not None:
                value_normalized = num_val
            else:
                value_normalized = raw_val

            period = raw_fact.get("period", {})
            period_start = period.get("start") if period.get("type") == "duration" else None
            period_end = period.get("end") or period.get("instant")

            final_output[concept] = {
                "value_raw": str(raw_val) if raw_val is not None else None,
                "value_normalized": value_normalized,
                "currency": raw_fact.get("currency", ""),
                "scale": raw_fact.get("scale", ""),
                "period_start": period_start,
                "period_end": period_end,
                "page_number": raw_fact.get("page"),
                "source_path": raw_fact.get("file", ""),
                "source_snippet": raw_fact.get("source_snippet", ""),
                "extraction_method": raw_fact.get("extraction_method", ""),
                "confidence": float(raw_fact.get("confidence", 0.0)),
                "source": raw_fact.get("source", ""),
                "context_id": raw_fact.get("context_id", ""),
            }
        else:
            final_output[concept] = {
                "value_raw": None,
                "value_normalized": None,
                "currency": "",
                "scale": "",
                "period_start": None,
                "period_end": None,
                "page_number": None,
                "source_path": "",
                "source_snippet": "",
                "extraction_method": "",
                "confidence": 0.0,
                "source": "",
                "context_id": "",
            }

    return final_output


def build_financial_map(normalized_data: Dict[str, Any]) -> Dict[str, Any]:
    """Helper to flatten the normalized structure for final JSON output."""
    return normalized_data
