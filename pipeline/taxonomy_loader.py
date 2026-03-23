from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

from pipeline.config import TAXONOMY_EXCEL, TAXONOMY_XSD

logger = logging.getLogger("pipeline.taxonomy")


def load_taxonomy_from_excel(xlsx_path: Path | None = None) -> Dict[str, str]:
    import openpyxl

    xlsx_path = xlsx_path or TAXONOMY_EXCEL
    if not xlsx_path.exists():
        logger.warning("Excel taxonomy not found: %s", xlsx_path)
        return {}

    wb = openpyxl.load_workbook(str(xlsx_path), read_only=True, data_only=True)
    taxonomy: Dict[str, str] = {}
    sheet_names = ["Presentation"] if "Presentation" in wb.sheetnames else wb.sheetnames

    for sheet in sheet_names:
        ws = wb[sheet]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue

        header_idx = _find_header_row(rows)
        if header_idx is None:
            continue

        header = [str(c).strip().lower() if c else "" for c in rows[header_idx]]
        concept_col = _find_column(header, ["element", "concept", "name", "id", "elementname"])
        label_col = _find_column(header, ["label", "standard label", "description", "standardlabel"])
        abstract_col = _find_column(header, ["abstract"])

        if concept_col is None:
            continue

        for row in rows[header_idx + 1 :]:
            if not row or len(row) <= concept_col:
                continue

            raw_concept = row[concept_col]
            if not raw_concept or not str(raw_concept).strip():
                continue

            concept_name = str(raw_concept).strip()
            if ":" in concept_name:
                concept_name = concept_name.split(":")[-1]

            if abstract_col is not None and len(row) > abstract_col:
                abstract_value = row[abstract_col]
                if str(abstract_value or "").strip().lower() == "true":
                    continue

            label = ""
            if label_col is not None and len(row) > label_col and row[label_col]:
                label = str(row[label_col]).strip()

            if concept_name and not concept_name.startswith("#"):
                taxonomy[concept_name] = label or concept_name

    wb.close()
    logger.info("Loaded %s concepts from Excel taxonomy", len(taxonomy))
    return taxonomy


def load_taxonomy_from_xsd(xsd_path: Path | None = None) -> Dict[str, str]:
    xsd_path = xsd_path or TAXONOMY_XSD
    if not xsd_path.exists():
        logger.warning("XSD schema not found: %s", xsd_path)
        return {}

    tree = ET.parse(str(xsd_path))
    root = tree.getroot()
    ns = {"xs": "http://www.w3.org/2001/XMLSchema"}
    taxonomy: Dict[str, str] = {}

    for elem in root.findall("xs:element", ns):
        name = elem.get("name", "")
        abstract = elem.get("abstract", "false").lower()
        elem_id = elem.get("id", "")

        if not name or abstract == "true":
            continue
        taxonomy[name] = elem_id or name

    logger.info("Loaded %s elements from XSD taxonomy", len(taxonomy))
    return taxonomy


def load_taxonomy_types_from_xsd(xsd_path: Path | None = None) -> Dict[str, str]:
    xsd_path = xsd_path or TAXONOMY_XSD
    if not xsd_path.exists():
        logger.warning("XSD schema not found: %s", xsd_path)
        return {}

    tree = ET.parse(str(xsd_path))
    root = tree.getroot()
    ns = {"xs": "http://www.w3.org/2001/XMLSchema"}
    type_map: Dict[str, str] = {}
    type_classification = {
        "monetaryItemType": "numeric",
        "decimalItemType": "numeric",
        "percentItemType": "numeric",
        "integerItemType": "numeric",
        "stringItemType": "string",
        "fixedItemType": "string",
        "syndicateNumberItemType": "string",
        "normalizedStringItemType": "string",
        "booleanItemType": "boolean",
        "dateItemType": "date",
    }

    for elem in root.findall("xs:element", ns):
        name = elem.get("name", "")
        abstract = elem.get("abstract", "false").lower()
        xsd_type = elem.get("type", "")

        if not name or abstract == "true":
            continue

        type_local = xsd_type.split(":")[-1] if ":" in xsd_type else xsd_type
        type_map[name] = type_classification.get(type_local, "numeric")

    logger.info(
        "Loaded %s type mappings from XSD (numeric=%s, string=%s, boolean=%s, date=%s)",
        len(type_map),
        sum(1 for v in type_map.values() if v == "numeric"),
        sum(1 for v in type_map.values() if v == "string"),
        sum(1 for v in type_map.values() if v == "boolean"),
        sum(1 for v in type_map.values() if v == "date"),
    )
    return type_map


def load_taxonomy(xlsx_path: Path | None = None, xsd_path: Path | None = None) -> Dict[str, str]:
    excel_taxonomy = load_taxonomy_from_excel(xlsx_path)
    xsd_taxonomy = load_taxonomy_from_xsd(xsd_path)

    if excel_taxonomy:
        for name in excel_taxonomy:
            if (not excel_taxonomy[name] or excel_taxonomy[name] == name) and name in xsd_taxonomy:
                excel_taxonomy[name] = xsd_taxonomy.get(name, name)
        return excel_taxonomy

    logger.warning("Using XSD-only taxonomy because Excel taxonomy is unavailable")
    return xsd_taxonomy


def get_taxonomy_concepts(taxonomy: Dict[str, str]) -> set:
    return set(taxonomy.keys())


def get_taxonomy_types(xsd_path: Path | None = None) -> Dict[str, str]:
    return load_taxonomy_types_from_xsd(xsd_path)


def _find_header_row(rows: list, max_scan: int = 10) -> Optional[int]:
    keywords = {"concept", "element", "name", "label", "id", "type", "description", "elementname", "standardlabel", "standard label"}
    for i, row in enumerate(rows[:max_scan]):
        if not row:
            continue
        cells = [str(c).strip().lower() for c in row if c]
        if any(kw in cell for cell in cells for kw in keywords):
            return i
    return 0


def _find_column(header: List[str], candidates: List[str]) -> Optional[int]:
    for candidate in candidates:
        for i, h in enumerate(header):
            if candidate in h:
                return i
    return None
