"""
iXBRL / XBRL extraction module for the modular pipeline.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree

logger = logging.getLogger("pipeline.xbrl_tool")

COMMON_NS = {
    "ix": "http://www.xbrl.org/2013/inlineXBRL",
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
    "link": "http://www.xbrl.org/2003/linkbase",
    "xlink": "http://www.w3.org/1999/xlink",
    "iso4217": "http://www.xbrl.org/2003/iso4217",
}

LLOYDS_NS_PREFIXES = [
    "http://www.lloyds.com/",
    "http://xbrl.lloyds.com/",
]

def extract_xbrl(file_path: str | Path) -> Dict[str, Any]:
    file_path = Path(file_path)
    if not file_path.exists():
        logger.error("File not found: %s", file_path)
        return {"facts": []}

    logger.info("Parsing XBRL file %s", file_path.name)

    try:
        parser = etree.XMLParser(recover=True, huge_tree=True, encoding="utf-8")
        tree = etree.parse(str(file_path), parser)
    except Exception as exc:
        logger.warning("XML parse failed for %s, trying HTML parser: %s", file_path.name, exc)
        try:
            parser = etree.HTMLParser(recover=True, encoding="utf-8")
            tree = etree.parse(str(file_path), parser)
        except Exception as fallback_exc:
            logger.error("Failed to parse %s: %s", file_path.name, fallback_exc)
            return {"facts": []}

    root = tree.getroot()
    ns_map = _build_namespace_map(root)
    lloyds_ns_prefix = _detect_lloyds_prefix(ns_map)
    contexts = _extract_contexts(root, ns_map)

    facts: List[Dict[str, Any]] = []
    facts.extend(_extract_non_fraction(root, ns_map, contexts, lloyds_ns_prefix, file_path.name))
    facts.extend(_extract_non_numeric(root, ns_map, contexts, lloyds_ns_prefix, file_path.name))

    logger.info("Extracted %s fact(s) from %s", len(facts), file_path.name)
    return {"facts": facts}

def _extract_contexts(root: etree._Element, ns_map: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    contexts: Dict[str, Dict[str, Any]] = {}
    xbrli_ns = ns_map.get("xbrli", COMMON_NS["xbrli"])

    for ctx in root.iter(f"{{{xbrli_ns}}}context"):
        ctx_id = ctx.get("id", "")
        if not ctx_id:
            continue

        context_info: Dict[str, Any] = {"id": ctx_id, "period": {}, "dimensions": {}}
        period_el = ctx.find(f"{{{xbrli_ns}}}period")
        if period_el is not None:
            start = period_el.find(f"{{{xbrli_ns}}}startDate")
            end = period_el.find(f"{{{xbrli_ns}}}endDate")
            instant = period_el.find(f"{{{xbrli_ns}}}instant")
            forever = period_el.find(f"{{{xbrli_ns}}}forever")

            if start is not None and end is not None:
                context_info["period"] = {
                    "type": "duration",
                    "start": (start.text or "").strip(),
                    "end": (end.text or "").strip(),
                }
            elif instant is not None:
                context_info["period"] = {"type": "instant", "instant": (instant.text or "").strip()}
            elif forever is not None:
                context_info["period"] = {"type": "forever"}

        xbrldi_ns = ns_map.get("xbrldi", "http://xbrl.org/2006/xbrldi")
        for explicit in ctx.iter(f"{{{xbrldi_ns}}}explicitMember"):
            dim = explicit.get("dimension", "")
            member = (explicit.text or "").strip()
            if dim:
                dim_local = dim.split(":")[-1] if ":" in dim else dim
                member_local = member.split(":")[-1] if ":" in member else member
                context_info["dimensions"][dim_local] = member_local

        contexts[ctx_id] = context_info

    return contexts

def _extract_non_fraction(
    root: etree._Element,
    ns_map: Dict[str, str],
    contexts: Dict[str, Dict[str, Any]],
    lloyds_prefix: str,
    file_name: str,
) -> List[Dict[str, Any]]:
    facts: List[Dict[str, Any]] = []
    ix_ns = ns_map.get("ix", COMMON_NS["ix"])

    for elem in root.iter(f"{{{ix_ns}}}nonFraction", f"{{{ix_ns}}}nonfraction"):
        fact = _parse_fact_element(elem, "nonFraction", ns_map, contexts, lloyds_prefix, file_name)
        if fact:
            facts.append(fact)

    return facts

def _extract_non_numeric(
    root: etree._Element,
    ns_map: Dict[str, str],
    contexts: Dict[str, Dict[str, Any]],
    lloyds_prefix: str,
    file_name: str,
) -> List[Dict[str, Any]]:
    facts: List[Dict[str, Any]] = []
    ix_ns = ns_map.get("ix", COMMON_NS["ix"])

    for elem in root.iter(f"{{{ix_ns}}}nonNumeric", f"{{{ix_ns}}}nonnumeric"):
        fact = _parse_fact_element(elem, "nonNumeric", ns_map, contexts, lloyds_prefix, file_name)
        if fact:
            facts.append(fact)

    return facts

def _parse_fact_element(
    elem: etree._Element,
    fact_type: str,
    ns_map: Dict[str, str],
    contexts: Dict[str, Dict[str, Any]],
    lloyds_prefix: str,
    file_name: str,
) -> Optional[Dict[str, Any]]:
    name_attr = elem.get("name", "")
    if not name_attr:
        return None

    concept_ns, concept_local = _split_qname(name_attr, ns_map, elem)
    raw_value = _get_text_content(elem)
    context_id = elem.get("contextRef", "") or elem.get("contextref", "")
    context_info = contexts.get(context_id, {})
    unit_id = elem.get("unitRef", "") or elem.get("unitref", "")
    decimals = elem.get("decimals", "")
    sign = elem.get("sign", None)
    scale = elem.get("scale", "0")
    format_attr = elem.get("format", "")
    transformed_value = _apply_ixbrl_transform(raw_value, format_attr, scale)

    numeric_value = None
    if fact_type == "nonFraction" and transformed_value:
        numeric_value = _parse_numeric(transformed_value, sign, scale)

    return {
        "concept": concept_local,
        "namespace": concept_ns,
        "value": transformed_value,
        "numeric_value": numeric_value,
        "source": "xbrl",
        "file": file_name,
        "page": None,
        "context_id": context_id,
        "extraction_method": "xbrl_parser",
        "confidence": 1.0,
        "unit_id": unit_id,
        "decimals": decimals,
        "sign": sign,
        "period": context_info.get("period", {}),
        "dimensions": context_info.get("dimensions", {}),
        "fact_type": fact_type,
    }

def _build_namespace_map(root: etree._Element) -> Dict[str, str]:
    ns_map: Dict[str, str] = {}
    for prefix, uri in root.nsmap.items():
        if prefix:
            ns_map[prefix] = uri
    return ns_map

def _detect_lloyds_prefix(ns_map: Dict[str, str]) -> str:
    for prefix, uri in ns_map.items():
        for lloyds_base in LLOYDS_NS_PREFIXES:
            if uri.startswith(lloyds_base):
                return prefix
    return "lloyds"

def _split_qname(qname: str, ns_map: Dict[str, str], elem: etree._Element) -> Tuple[str, str]:
    if ":" in qname:
        prefix, local = qname.split(":", 1)
        uri = ns_map.get(prefix, "")
        return uri, local
    return "", qname

def _get_text_content(elem: etree._Element) -> str:
    parts = []
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        child_text = _get_text_content(child)
        if child_text:
            parts.append(child_text)
        if child.tail:
            parts.append(child.tail)
    return "".join(parts).strip()

def _apply_ixbrl_transform(value: str, format_attr: str, scale: str) -> str:
    if not value:
        return value
    value = value.replace("\xa0", "").replace(" ", "")
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    return value

def _parse_numeric(value_str: str, sign: Optional[str], scale: str) -> Optional[float]:
    if not value_str:
        return None
    cleaned = re.sub(r"[^\d.\-eE]", "", value_str)
    if not cleaned or cleaned in ("-", "."):
        return None
    try:
        result = float(cleaned)
    except ValueError:
        return None
    if sign == "-":
        result = -abs(result)
    return result
