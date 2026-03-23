"""
run_pipeline.py - Run the extraction pipeline on pre-downloaded reports.

This script processes locally-available report files (PDFs, iXBRL/HTML)
through the extraction pipeline. It does NOT download reports.

To download reports first, use download_lloyds_reports.py.

Usage:
    python run_pipeline.py <syndicate_id> [options]
    python run_pipeline.py --all [options]

Examples:
    # Process a single syndicate
    python run_pipeline.py 4444

    # Process all syndicates in data/
    python run_pipeline.py --all

    # Limit the number of reports processed per syndicate
    python run_pipeline.py 4444 --max-reports 3
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # Must be before pipeline imports so module-level env vars (e.g. OCR_MODEL) are set

from pipeline.orchestrator_agent import OrchestratorAgent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("run_pipeline")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the extraction pipeline on pre-downloaded Lloyd's syndicate reports.",
    )
    parser.add_argument("syndicate_id", type=str, nargs="?", help="Syndicate number to process (e.g. 4444)")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all syndicate directories found in data-dir",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Root directory containing syndicate report folders (default: data)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("storage/runs"),
        help="Directory to write extracted JSON outputs (default: storage/runs)",
    )
    parser.add_argument(
        "--max-reports",
        type=int,
        default=None,
        help="Optional maximum number of reports to process",
    )
    args = parser.parse_args()

    if not args.syndicate_id and not args.all:
        parser.error("At least one of syndicate_id or --all must be provided.")

    syndicate_ids = []
    if args.all:
        syndicate_ids = sorted([d.name for d in args.data_dir.iterdir() if d.is_dir() and d.name.isdigit()])
    else:
        syndicate_ids = [args.syndicate_id]

    if not syndicate_ids:
        logger.error("No syndicates found to process.")
        return

    agent = OrchestratorAgent(args.output_dir)

    for sid in syndicate_ids:
        report_dir = args.data_dir / sid
        if not report_dir.exists() or not report_dir.is_dir():
            logger.warning("Skipping %s - directory not found", sid)
            continue

        file_paths = sorted(
            [path for path in report_dir.iterdir() if path.is_file()],
            key=lambda p: p.name,
        )

        if not file_paths:
            logger.warning("Skipping %s - no report files found", sid)
            continue

        if args.max_reports is not None:
            file_paths = file_paths[: args.max_reports]

        logger.info(
            "Starting pipeline for syndicate %s with %d file(s) from %s",
            sid,
            len(file_paths),
            report_dir,
        )

        args.output_dir.mkdir(parents=True, exist_ok=True)
        try:
            agent.run_local_reports(sid, file_paths)
        except Exception as exc:
            logger.error("Failed to process syndicate %s: %s", sid, exc, exc_info=True)

    logger.info("Pipeline complete.")


if __name__ == "__main__":
    main()
