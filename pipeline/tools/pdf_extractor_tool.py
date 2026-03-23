"""
PDF extraction module using an OpenAI-compatible OCR/VLM flow.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from openai import OpenAI

from pipeline.tools.prompts import build_taxonomy_system_prompt, build_taxonomy_user_prompt

logger = logging.getLogger("pipeline.pdf_tool")

PDF_DPI = 200
PDF_PAGES_PER_BATCH = int(os.environ.get("PDF_PAGES_PER_BATCH", "1"))
OCR_MODEL_DEFAULT = "PLACEHOLDER_M47"
DEFAULT_TIMEOUT_SECONDS = 300.0


def extract_pdf_tool(
    file_path: str | Path,
    taxonomy_concepts: List[str],
    taxonomy_types: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    file_path = Path(file_path)

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        logger.warning(
            "Skipping %s - OPENAI_API_KEY not configured",
            file_path.name,
        )
        return {"facts": []}

    model_name = os.environ.get("OCR_MODEL", OCR_MODEL_DEFAULT)
    base_url = os.environ.get("OPENAI_BASE_URL", "").strip() or "<default>"
    logger.info(
        "PDF OCR config for %s: model=%s base_url=%s batch_size=%s",
        file_path.name,
        model_name,
        base_url,
        PDF_PAGES_PER_BATCH,
    )

    image_bytes_list = _pdf_to_images(file_path)
    if not image_bytes_list:
        logger.warning("No pages extracted from %s", file_path.name)
        return {"facts": []}

    logger.info("Converted %s into %s page image(s)", file_path.name, len(image_bytes_list))

    system_prompt = _build_vlm_system_prompt(taxonomy_concepts, taxonomy_types=taxonomy_types)
    client = _create_openai_client()
    
    all_facts: List[Dict[str, Any]] = []
    taxonomy_lookup = {concept.lower(): concept for concept in taxonomy_concepts}
    batch_size = PDF_PAGES_PER_BATCH
    total_batches = (len(image_bytes_list) + batch_size - 1) // batch_size
    failed_batches: List[tuple[str, str]] = []

    for i in range(0, len(image_bytes_list), batch_size):
        batch = image_bytes_list[i : i + batch_size]
        page_range = f"{i + 1}-{min(i + batch_size, len(image_bytes_list))}"
        logger.info("Processing PDF %s - pages %s...", file_path.name, page_range)

        try:
            result = _call_openai(client, model_name, batch, system_prompt)
            filtered = _filter_pdf_result(result, taxonomy_lookup, taxonomy_types or {})
            if filtered:
                batch_facts = _dict_to_facts(
                    filtered,
                    file_name=file_path.name,
                    page_number=(i + 1) if len(batch) == 1 else None,
                )
                all_facts.extend(batch_facts)
                logger.info("Successfully received %s fact(s) from PDF %s pages %s", len(filtered), file_path.name, page_range)
            else:
                logger.warning("No matching facts returned for PDF %s pages %s", file_path.name, page_range)
        except Exception as exc:
            logger.error("Failed to extract facts from PDF %s pages %s: %s", file_path.name, page_range, exc)
            failed_batches.append((page_range, str(exc)))

        if i + batch_size < len(image_bytes_list):
            time.sleep(1)

    logger.info("Extracted %s fact(s) total from PDF %s", len(all_facts), file_path.name)
    return {"facts": all_facts}


def _create_openai_client() -> OpenAI:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    client_kwargs: Dict[str, Any] = {
        "api_key": api_key,
        "timeout": DEFAULT_TIMEOUT_SECONDS,
        "max_retries": 3,
        "default_query": {"use_job": "true"},
    }

    base_url = os.environ.get("OPENAI_BASE_URL", "").strip()
    if base_url:
        client_kwargs["base_url"] = base_url

    return OpenAI(**client_kwargs)


def _pdf_to_images(file_path: Path) -> List[bytes]:
    try:
        import fitz
    except ImportError:
        logger.error("PyMuPDF not installed. Install with: pip install PyMuPDF")
        return []

    image_bytes_list: List[bytes] = []
    try:
        with fitz.open(str(file_path)) as pdf_document:
            zoom = PDF_DPI / 72.0
            matrix = fitz.Matrix(zoom, zoom)

            for page in pdf_document:
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                image_bytes_list.append(pix.tobytes("png"))
    except Exception as exc:
        logger.error("PDF conversion failed for %s: %s", file_path.name, exc)
    
    return image_bytes_list


def _build_vlm_system_prompt(taxonomy_concepts: List[str], taxonomy_types: Dict[str, str] | None = None) -> str:
    """Build the system prompt with taxonomy concept list appended."""
    if taxonomy_types is None:
        taxonomy_types = {}

    numeric_concepts = []
    text_concepts = []
    date_concepts = []
    boolean_concepts = []

    for concept in taxonomy_concepts:
        field_type = taxonomy_types.get(concept, "numeric")
        if field_type == "string":
            text_concepts.append(concept)
        elif field_type == "date":
            date_concepts.append(concept)
        elif field_type == "boolean":
            boolean_concepts.append(concept)
        else:
            numeric_concepts.append(concept)

    sections = []
    if numeric_concepts:
        sections.append("NUMERIC FIELDS (extract as numbers):\n" + "\n".join(f"  - {c}" for c in numeric_concepts))
    if text_concepts:
        sections.append("TEXT FIELDS (extract as quoted strings):\n" + "\n".join(f"  - {c}" for c in text_concepts))
    if date_concepts:
        sections.append("DATE FIELDS (extract as \"YYYY-MM-DD\" strings):\n" + "\n".join(f"  - {c}" for c in date_concepts))
    if boolean_concepts:
        sections.append("BOOLEAN FIELDS (extract as true or false):\n" + "\n".join(f"  - {c}" for c in boolean_concepts))

    concepts_text = "\n\n".join(sections)

    system_prompt = build_taxonomy_system_prompt()
    return f"{system_prompt}\n\n--------------------------------\nTAXONOMY CONCEPTS TO EXTRACT\n--------------------------------\n\n{concepts_text}"


def _call_openai(client: OpenAI, model_name: str, images: List[bytes], system_prompt: str) -> Dict[str, Any]:
    logger.info("Dispatching OCR/VLM call for %s with %s images", model_name, len(images))

    user_prompt = build_taxonomy_user_prompt()
    user_content: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
    
    for image_bytes in images:
        user_content.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/png;base64,{_bytes_to_base64(image_bytes)}",
                    "detail": "high",
                },
            }
        )

    response = client.chat.completions.create(
        model=model_name,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        max_tokens=4096,
        temperature=0.0,
        response_format={"type": "json_object"},
    )

    text = response.choices[0].message.content or ""
    logger.info("Received OCR/VLM response chars=%s", len(text))
    return _parse_json_response(text)


def _bytes_to_base64(image_bytes: bytes) -> str:
    return base64.b64encode(image_bytes).decode("utf-8")


def _parse_json_response(text: str) -> Dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text)

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        candidate = _extract_json_candidate(text)
        if candidate:
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                repaired = _repair_json_candidate(candidate)
                try:
                    return json.loads(repaired)
                except json.JSONDecodeError:
                    pass

    logger.warning("Could not parse OCR/VLM response as JSON. Response snippet: %s", text[:400].replace("\n", "\\n"))
    return {}


def _extract_json_candidate(text: str) -> str | None:
    start_obj = text.find("{")
    end_obj = text.rfind("}")
    if start_obj != -1 and end_obj != -1 and end_obj > start_obj:
        return text[start_obj : end_obj + 1]
    return None


def _repair_json_candidate(text: str) -> str:
    repaired = text.strip()
    repaired = repaired.replace("\u201c", '"').replace("\u201d", '"')
    repaired = repaired.replace("\u2018", "'").replace("\u2019", "'")
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    return repaired


def _dict_to_facts(
    data: Dict[str, Any],
    file_name: str,
    page_number: int | None,
) -> List[Dict[str, Any]]:
    facts: List[Dict[str, Any]] = []
    for concept, value in data.items():
        if value is None:
            continue

        confidence = 0.0
        raw_value = value
        if isinstance(value, dict):
            raw_value = value.get("value")
            confidence = value.get("confidence", 0.0)

        numeric_value = _coerce_numeric_value(raw_value)
        facts.append(
            {
                "concept": concept,
                "namespace": "",
                "value": raw_value if isinstance(raw_value, (str, bool)) else str(raw_value),
                "numeric_value": numeric_value,
                "source": "pdf",
                "file": file_name,
                "page": page_number,
                "context_id": "",
                "extraction_method": "vlm",
                "confidence": confidence,
                "unit_id": "",
                "decimals": "",
                "sign": None,
                "period": {},
                "dimensions": {},
                "fact_type": "pdf_extracted",
            }
        )
    return facts


def _coerce_numeric_value(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None

    stripped = value.strip()
    if not stripped:
        return None

    negative = stripped.startswith("(") and stripped.endswith(")")
    cleaned = re.sub(r"[\s,\$£€]", "", stripped)
    cleaned = cleaned.replace("(", "").replace(")", "")

    if not cleaned or not re.fullmatch(r"-?\d+(?:\.\d+)?", cleaned):
        return None

    numeric = float(cleaned)
    return -numeric if negative and numeric > 0 else numeric


def _filter_pdf_result(data: Dict[str, Any], taxonomy_lookup: Dict[str, str], concept_types: Dict[str, str]) -> Dict[str, Any]:
    filtered: Dict[str, Any] = {}
    
    for concept, raw_value in data.items():
        canonical = taxonomy_lookup.get(str(concept).strip().lower())
        if not canonical:
            continue

        field_type = concept_types.get(canonical, "numeric")
        cleaned_value = _clean_pdf_value(raw_value, field_type)
        if cleaned_value is not None:
            filtered[canonical] = cleaned_value

    return filtered


def _clean_pdf_value(value: Any, field_type: str) -> Any:
    if value is None:
        return None

    confidence = 0.0
    raw_value = value
    if isinstance(value, dict):
        raw_value = value.get("value")
        raw_confidence = value.get("confidence", 0.0)
        try:
            confidence = max(0.0, min(1.0, float(raw_confidence)))
        except (TypeError, ValueError):
            confidence = 0.0

    if field_type == "boolean":
        if isinstance(raw_value, bool):
            return {"value": raw_value, "confidence": confidence}
        if isinstance(raw_value, str):
            stripped = raw_value.strip().lower()
            if stripped == "true":
                return {"value": True, "confidence": confidence}
            if stripped == "false":
                return {"value": False, "confidence": confidence}
        return None

    if isinstance(raw_value, bool):
        return None

    if field_type == "numeric":
        numeric_value = _coerce_numeric_value(raw_value)
        if numeric_value is None or numeric_value == 0:
            return None
        return {"value": numeric_value, "confidence": confidence}

    if field_type == "string":
        stripped = str(raw_value).strip()
        if not stripped or stripped.lower() in {"none", "null", "true", "false", "0", "0.0"}:
            return None
        return {"value": stripped, "confidence": confidence}

    if field_type == "date":
        stripped = str(raw_value).strip()
        if not stripped:
            return None
        return {"value": stripped, "confidence": confidence}

    return None
