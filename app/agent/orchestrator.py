import json
import logging
import uuid
from pathlib import Path
from datetime import date
from typing import Any, Dict, List

from pipeline.taxonomy_loader import get_taxonomy_concepts, get_taxonomy_types, load_taxonomy
from pipeline.tools.pdf_extractor_tool import extract_pdf_tool
from pipeline.tools.xbrl_extractor_tool import extract_xbrl
from pipeline.tools.normalize_tool import normalize_data, build_financial_map
from pipeline.tools.verification_tool import annotate_statuses, verify_dataset

logger = logging.getLogger("app.agent.orchestrator")

class LloydsAccountsOrchestrator:
    def __init__(self, output_root: str):
        self.output_root = Path(output_root)
        self.runtime_dir = self.output_root / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)

    def run(self, syndicate: str, year: int, pdf_path: str = None, xbrl_path: str = None):
        logger.info(f"Running extraction for syndicate {syndicate}, year {year}")
        
        taxonomy = load_taxonomy()
        taxonomy_concepts = sorted(get_taxonomy_concepts(taxonomy))
        taxonomy_types = get_taxonomy_types()

        # 1. Start with empty partial
        partial_path = self.runtime_dir / "facts.partial.json"
        with open(partial_path, "w") as f:
            json.dump({"syndicate": syndicate, "year": year, "status": "processing"}, f)

        # 2. Extract data (using existing tools)
        xbrl_data = {"facts": []}
        pdf_data = {"facts": []}

        if xbrl_path:
            xbrl_data = extract_xbrl(xbrl_path)
            
        if pdf_path:
            pdf_data = extract_pdf_tool(pdf_path, taxonomy_concepts, taxonomy_types)

        # 3. Normalize and annotate
        normalized = normalize_data(taxonomy_concepts, xbrl_data, pdf_data, taxonomy_types)
        financials = build_financial_map(normalized)
        annotate_statuses(financials)

        # Update partial
        with open(partial_path, "w") as f:
            json.dump(financials, f, indent=2)

        # 4. Final output generation (Rich Format)
        self._save_final_outputs(financials, syndicate, year, pdf_path)
        
        return financials

    def _save_final_outputs(self, financials: Dict[str, Any], syndicate: str, year: int, source_path: str):
        facts: List[Dict[str, Any]] = []
        evidence_list: List[Dict[str, Any]] = []
        extraction_date = date.today().isoformat()

        for concept, entry in financials.items():
            if not isinstance(entry, dict):
                continue

            evidence_id = str(uuid.uuid4())
            fact_id = str(uuid.uuid4())

            # Build evidence object
            evidence_obj = {
                "evidence_id": evidence_id,
                "kind": "snippet",
                "page_number": entry.get("page_number"),
                "source_path": source_path,
                "snippet": entry.get("source_snippet") or "",
                "bbox": None,
                "tool_name": entry.get("extraction_method") or "unknown",
                "metadata": {
                    "match_reason": f"Extracted '{concept}' via {entry.get('extraction_method', 'unknown')} from source."
                },
            }
            evidence_list.append(evidence_obj)

            # Build fact object
            period_end = entry.get("period_end") or f"{year}-12-31"
            fact_obj = {
                "fact_id": fact_id,
                "field_id": concept.lower().replace(" ", "_"),
                "field_label": concept,
                "taxonomy_concept": concept,
                "value_raw": entry.get("value_raw"),
                "value_normalized": entry.get("value_normalized"),
                "currency": entry.get("currency") or "",
                "unit": None,
                "scale": entry.get("scale") or "",
                "period_start": entry.get("period_start"),
                "period_end": period_end,
                "statement_or_note": entry.get("context_id") or "",
                "page_number": entry.get("page_number"),
                "bbox": None,
                "source_snippet": entry.get("source_snippet") or "",
                "extraction_method": entry.get("extraction_method") or "",
                "confidence": entry.get("confidence", 0.0),
                "validation_status": entry.get("validation_status", "failed"),
                "review_status": entry.get("review_status", "review"),
                "mapping_rationale": "Configured taxonomy mapping from registry.",
                "evidence_id": evidence_id,
            }
            facts.append(fact_obj)

        # Save facts.json in the output_root
        facts_path = self.output_root / "facts.json"
        with open(facts_path, "w", encoding="utf-8") as f:
            json.dump(facts, f, indent=2, ensure_ascii=False)
        
        # Save evidence.json
        evidence_path = self.output_root / "evidence.json"
        with open(evidence_path, "w", encoding="utf-8") as f:
            json.dump(evidence_list, f, indent=2, ensure_ascii=False)
            
        logger.info(f"Saved {len(facts)} facts to {facts_path}")
