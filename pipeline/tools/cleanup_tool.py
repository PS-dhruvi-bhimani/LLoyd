import logging
import shutil
from pathlib import Path

logger = logging.getLogger("pipeline.cleanup")


def cleanup_temp(temp_dir: str) -> None:
    path = Path(temp_dir)
    if path.exists() and path.is_dir():
        try:
            shutil.rmtree(path)
            logger.info("Cleaned up temporary directory: %s", temp_dir)
        except Exception as exc:
            logger.warning("Failed to clean up temporary directory %s: %s", temp_dir, exc)
