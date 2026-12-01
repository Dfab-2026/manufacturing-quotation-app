"""Normalize absent features without confusing an unknown count with zero."""
from math import isfinite
import re

FEATURE_KEYS = ("holes", "slots", "threads", "chamfers", "bends", "studs", "welds", "assembly_parts", "purchased_callouts")


def explicit_zero(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    if isinstance(value, str) and not value.strip():
        return False
    try:
        n = float(value)
        return isfinite(n) and n == 0
    except (ValueError, TypeError):
        return False


def clean_extracted_features(raw):
    result = dict(raw or {})
    for key in FEATURE_KEYS:
        values = result.get(key)
        if isinstance(values, list):
            result[key] = [item for item in values if isinstance(item, dict) and not explicit_zero(item.get("quantity") if item.get("quantity") is not None else item.get("qty"))]
    return result


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower().replace("×", "x").replace("✕", "x"))


def _purchase_key(value):
    text = re.sub(r"\b(?:aisi|sus|ss|stainless steel)\s*[- ]?\s*(304l?|316l?)\b", r"ss\1", str(value or "").lower().replace("×","x").replace("✕","x"))
    text = re.sub(r"\bmm\b", "", text)
    family = re.search(r"\b(hex bolt|hex nut|flat washer|spring washer)\b", text)
    size = re.search(r"\bm\s*(\d+)\s*(?:x\s*(\d+))?", text)
    grade = re.search(r"\bss(304l?|316l?)\b", text)
    if not all((family,size,grade)) or (family[1]=="hex bolt") != bool(size[2]):
        return None
    rest = text.replace(family[0],"",1).replace(size[0],"",1).replace(grade[0],"",1)
    if re.sub(r"[\s·,;()]+", "", rest):
        return None
    return family[1], size[1], size[2], grade[1]


def match_purchase_rate(rates, description):
    key, structured = _norm(description), _purchase_key(description)
    matches = []
    for rate in rates:
        try:
            valid = float(rate.get("price") or 0)>0 and isfinite(float(rate.get("price") or 0))
        except (ValueError,TypeError):
            valid = False
        if not valid or not rate.get("active",True) or rate.get("category")!="OTHER" or str(rate.get("unit") or "").lower() not in {"each","piece","pc","pcs","nos","no"}:
            continue
        name=str(rate.get("name") or "")
        if key in {_norm(name),_norm(name+" "+str(rate.get("grade") or ""))} or structured and structured==_purchase_key(name):
            matches.append(rate)
    manual=[r for r in matches if not str(r.get("id") or "").startswith("STD-WEB-")]
    return manual[0] if len(manual)==1 else matches[0] if not manual and len(matches)==1 else None


def purchase_candidates(raw, drawing):
    candidates=[]
    seen=set()
    for part in raw.get("purchased_callouts") or []:
        if not isinstance(part,dict) or not str(part.get("description") or "").strip():
            continue
        name=" · ".join(str(part.get(k) or "").strip() for k in ("description","specification") if str(part.get(k) or "").strip())
        try:
            q=float(part.get("quantity") or 0)
            count=int(q) if isfinite(q) and q>0 and q.is_integer() else 0
        except (ValueError,TypeError,OverflowError):
            count=0
        key=_norm(name)
        if key not in seen:
            candidates.append((name,count,str(part.get("source") or "Drawing callout")))
            seen.add(key)
    if not candidates and raw.get("manufacturing_category")=="Standard Components" and not raw.get("assembly_parts") and not raw.get("studs"):
        desc=str(raw.get("description") or drawing.get("description") or "").strip()
        if desc and not re.fullmatch(r"(?:not detected|unknown|review required|predicted / review required|engineering drawing|[-—]+)", desc, re.I):
            spec=str((raw.get("material") or {}).get("specification") or "").strip()
            candidates.append((" · ".join(x for x in (desc,spec) if x),1,"Standard component classification · one item per product"))
    return candidates
