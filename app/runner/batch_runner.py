import json
import logging
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dotenv import load_dotenv
from app.agent.orchestrator import LloydsAccountsOrchestrator

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("app.runner.batch_runner")

def run_batch(manifest_path="jobs_manifest.json", max_workers=2, limit=None, syndicate=None):
    try:
        with open(manifest_path, "r") as f:
            jobs = json.load(f)
    except FileNotFoundError:
        logger.error(f"Manifest file {manifest_path} not found. Run generate_manifest.py first.")
        return

    if syndicate:
        jobs = [j for j in jobs if j["syndicate"] == syndicate]
    
    if limit:
        jobs = jobs[:limit]

    logger.info(f"Starting batch runner with {len(jobs)} jobs and {max_workers} workers.")

    def process_job(job):
        orchestrator = LloydsAccountsOrchestrator(job["output_root"])
        orchestrator.run(
            syndicate=job["syndicate"],
            year=job["year"],
            pdf_path=job.get("pdf_path"),
            xbrl_path=job.get("xbrl_path")
        )

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(process_job, job) for job in jobs]
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                logger.error(f"Job failed with error: {e}", exc_info=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--syndicate", type=str, default=None)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    
    run_batch(limit=args.limit, syndicate=args.syndicate, max_workers=args.workers)
