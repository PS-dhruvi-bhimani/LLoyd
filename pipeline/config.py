"""
Configuration constants for the Lloyd's data extraction pipeline.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = PROJECT_ROOT / "data"
TAXONOMY_DIR = PROJECT_ROOT / "taxonomy"
OUTPUT_DIR = PROJECT_ROOT / "output"

TAXONOMY_EXCEL = TAXONOMY_DIR / "representation-lloyds-2025-2.1.0.xlsx"
TAXONOMY_XSD = TAXONOMY_DIR / "lloyds-2025-01-01.xsd"

SYNDICATE_NAMES = {
    "4444": "Canopius",
    "2623": "Beazley",
    "2999": "QBE",
    "2987": "Brit",
    "1084": "Chaucer",
}

XBRL_NAMESPACES = {
    "ix": "http://www.xbrl.org/2013/inlineXBRL",
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
    "link": "http://www.xbrl.org/2003/linkbase",
    "xlink": "http://www.w3.org/1999/xlink",
    "iso4217": "http://www.xbrl.org/2003/iso4217",
    "ixt": "http://www.xbrl.org/inlineXBRL/transformation/2022-02-16",
}

LLOYDS_NS_PREFIXES = [
    "http://www.lloyds.com/lloyds/",
]

PDF_DPI = 200
PDF_PAGES_PER_BATCH = max(1, int(os.environ.get("PDF_PAGES_PER_BATCH", "1")))
VLM_PROVIDER = "openai"
OCR_MODEL_DEFAULT = "openai/gpt-4o"

XBRL_EXTENSIONS = {".html", ".xhtml", ".xbrl", ".ixbrl"}
PDF_EXTENSIONS = {".pdf"}
SKIP_EXTENSIONS = {".part"}
