from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List

from pipeline.taxonomy_loader import get_taxonomy_concepts, get_taxonomy_types, load_taxonomy
from pipeline.tools.classification_tool import classify_document
from pipeline.tools.normalize_tool import build_financial_map, normalize_data
from pipeline.tools.pdf_extractor_tool import extract_pdf_tool
from pipeline.tools.verification_tool import annotate_statuses, verify_dataset
from pipeline.tools.xbrl_extractor_tool import extract_xbrl

logger = logging.getLogger("pipeline.orchestrator_agent")


@dataclass
class ReportJob:
    year: int
    xbrl_path: Path | None = None
    pdf_path: Path | None = None


class OrchestratorAgent:
    """Extraction-only orchestrator. Expects pre-downloaded report files."""

    def __init__(self, output_dir: Path):
        self.output_dir = output_dir

    def run_local_reports(self, syndicate_id: str, file_paths: Iterable[Path]) -> None:
        taxonomy = load_taxonomy()
        taxonomy_concepts = sorted(get_taxonomy_concepts(taxonomy))
        taxonomy_types = get_taxonomy_types()
        metadata = [{"path": str(path)} for path in file_paths]
        self._run_pipeline_with_metadata(syndicate_id, metadata, taxonomy_concepts, taxonomy_types)

    def _run_pipeline_with_metadata(
        self,
        syndicate_id: str,
        metadata: Iterable[Dict[str, Any]],
        taxonomy_concepts: List[str],
        taxonomy_types: Dict[str, str],
    ) -> None:
        jobs = self._build_jobs(metadata, syndicate_id)
        if not jobs:
            logger.warning("No report files to process for syndicate %s", syndicate_id)
            return
        self._process_and_save_records(syndicate_id, jobs, taxonomy_concepts, taxonomy_types)

    def _process_and_save_records(
        self,
        syndicate_id: str,
        jobs: List[ReportJob],
        taxonomy_concepts: List[str],
        taxonomy_types: Dict[str, str],
    ) -> None:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        records: List[Dict[str, Any]] = []

        def _run_single_job(job: ReportJob) -> Dict[str, Any] | None:
            return self._process_job(syndicate_id, job, taxonomy_concepts, taxonomy_types)

        # Process up to 2 PDFs concurrently within this syndicate
        with ThreadPoolExecutor(max_workers=2) as executor:
            future_to_job = {executor.submit(_run_single_job, job): job for job in jobs}
            for future in as_completed(future_to_job):
                job = future_to_job[future]
                try:
                    record = future.result()
                    if record:
                        year_run_dir = (
                            self.output_dir
                            / syndicate_id
                            / f"{record['year']}_report"
                            / run_id
                            / "runtime"
                        )
                        self._save_all(record, year_run_dir)
                        records.append(record)
                except Exception as exc:
                    logger.error("Job for year %s failed: %s", job.year, exc, exc_info=True)

        if records:
            for record in records:
                year_run_dir = (
                    self.output_dir
                    / syndicate_id
                    / f"{record['year']}_report"
                    / run_id
                    / "runtime"
                )
                verification = verify_dataset(syndicate_id, [record])
                self._save_verification(verification, year_run_dir)

            self._print_summary(records)

    def _process_job(
        self,
        syndicate_id: str,
        job: ReportJob,
        taxonomy_concepts: List[str],
        taxonomy_types: Dict[str, str],
    ) -> Dict[str, Any] | None:
        year = job.year
        source_path = str(job.pdf_path or job.xbrl_path or "")
        logger.info("Processing syndicate %s year %s", syndicate_id, year)

        xbrl_data: Dict[str, Any] = {"facts": []}
        pdf_data: Dict[str, Any] = {"facts": []}

        if job.xbrl_path:
            xbrl_data = extract_xbrl(job.xbrl_path)

        if job.pdf_path:
            pdf_data = extract_pdf_tool(job.pdf_path, taxonomy_concepts, taxonomy_types)

        normalized = normalize_data(taxonomy_concepts, xbrl_data, pdf_data, taxonomy_types)
        financials = build_financial_map(normalized)

        # Tag every concept with validation/review status (in-place)
        annotate_statuses(financials)

        source = self._determine_source(job)
        extraction_date = date.today().isoformat()

        return {
            "syndicate": int(syndicate_id),
            "year": year,
            "source": source,
            "source_path": source_path,
            "extraction_date": extraction_date,
            "financials": financials,
        }

    def _determine_source(self, job: ReportJob) -> str:
        has_xbrl = job.xbrl_path is not None
        has_pdf = job.pdf_path is not None
        if has_xbrl and has_pdf:
            return "merged"
        if job.xbrl_path:
            return "xbrl"
        return "pdf"

    def _build_jobs(self, files: Iterable[Dict[str, Any]], syndicate_id: str) -> List[ReportJob]:
        jobs: Dict[int, ReportJob] = {}
        pdf_basis: Dict[int, str] = {}

        for metadata in files:
            classification = classify_document(metadata["path"])
            if classification["type"] == "unknown" or classification["year"] is None:
                continue

            year = classification["year"]
            basis = classification.get("basis", "annual")
            job = jobs.setdefault(year, ReportJob(year=year))
            path = Path(classification["path"])

            if classification["type"] == "xbrl":
                job.xbrl_path = path
            elif classification["type"] == "pdf":
                existing_basis = pdf_basis.get(year)
                if job.pdf_path is None or (basis == "annual" and existing_basis == "year_of_account"):
                    if job.pdf_path and existing_basis == "year_of_account":
                        logger.info(
                            "Prioritizing Annual report over Year of Account report for %s %s",
                            syndicate_id,
                            year,
                        )
                    job.pdf_path = path
                    pdf_basis[year] = basis
                elif basis == "year_of_account" and existing_basis == "annual":
                    logger.debug(
                        "Skipping Year of Account report for %s %s as Annual report exists",
                        syndicate_id,
                        year,
                    )

        for year, basis in pdf_basis.items():
            if basis == "year_of_account":
                logger.warning(
                    "Syndicate %s Year %s: Only 'Year of Account' report found. Data may differ from 'Annual Basis'.",
                    syndicate_id,
                    year,
                )

        return sorted(jobs.values(), key=lambda job: job.year)

    # ------------------------------------------------------------------
    # Saving helpers
    # ------------------------------------------------------------------

    def _save_all(self, record: Dict[str, Any], runtime_dir: Path) -> None:
        """Build and save facts.json and evidence.json from a processed record."""
        runtime_dir.mkdir(parents=True, exist_ok=True)
        financials = record.get("financials", {})
        source_path = record.get("source_path", "")
        extraction_date = record.get("extraction_date", date.today().isoformat())
        year = record.get("year")

        facts: List[Dict[str, Any]] = []
        evidence_list: List[Dict[str, Any]] = []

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

            # Derive period_start / period_end
            period_start = entry.get("period_start")
            period_end = entry.get("period_end")
            if period_end is None and year:
                period_end = f"{year}-12-31"

            # Build fact object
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
                "period_start": period_start,
                "period_end": period_end,
                "statement_or_note": entry.get("context_id") or "",
                "page_number": entry.get("page_number"),
                "bbox": None,
                "source_snippet": entry.get("source_snippet") or "",
                "extraction_method": entry.get("extraction_method") or "",
                "confidence": entry.get("confidence", 0.0),
                "validation_status": entry.get("validation_status", "failed"),
                "review_status": entry.get("review_status", "review"),
                "mapping_rationale": "Configured taxonomy mapping from field registry.",
                "evidence_id": evidence_id,
            }
            facts.append(fact_obj)

        # Save facts.json
        facts_path = runtime_dir / "facts.json"
        with open(facts_path, "w", encoding="utf-8") as fh:
            json.dump(facts, fh, indent=2, ensure_ascii=False)
        logger.info("Saved %d facts → %s", len(facts), facts_path)

        # Save evidence.json
        evidence_path = runtime_dir / "evidence.json"
        with open(evidence_path, "w", encoding="utf-8") as fh:
            json.dump(evidence_list, fh, indent=2, ensure_ascii=False)
        logger.info("Saved %d evidence entries → %s", len(evidence_list), evidence_path)

        # Also save a legacy full record (for backward compat with any readers expecting it)
        record_path = runtime_dir / "record.json"
        with open(record_path, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2, ensure_ascii=False)

    def _save_verification(self, verification: Dict[str, Any], runtime_dir: Path) -> None:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        filepath = runtime_dir / "verification.json"
        with open(filepath, "w", encoding="utf-8") as handle:
            json.dump(verification, handle, indent=2, ensure_ascii=False)
        logger.info("Saved verification: %s", filepath)

    def _print_summary(self, records: List[Dict[str, Any]]) -> None:
        logger.info("Extraction summary:")
        for record in sorted(records, key=lambda item: item["year"]):
            financials = record.get("financials", {})
            populated = sum(
                1
                for entry in financials.values()
                if isinstance(entry, dict) and entry.get("value_normalized") is not None
            )
            logger.info(
                "  Syndicate=%s Year=%s Source=%s Populated=%s",
                record["syndicate"],
                record["year"],
                record["source"],
                populated,
            )
