from __future__ import annotations

from typing import Any
import math
import re
from app.manufacturing_scope import manufacturing_category, scope_from_notes

DOCUMENT_TYPES = [
    "Part Drawing",
    "Assembly Drawing",
    "General Arrangement",
    "Weldment / Fabrication Drawing",
    "Detail Drawing",
]

MANUFACTURING_TYPES = [
    "CNC Milling",
    "CNC Turning",
    "General Machining",
    "Laser Cutting",
    "Sheet-Metal Fabrication",
    "Welding / Fabrication",
    "Drilling / Boring",
    "Threading / Tapping",
    "Grinding / Finishing",
    "Casting",
    "Forging",
    "Extrusion",
    "Tube / Pipe Fabrication",
    "Additive Manufacturing",
    "Purchased / Standard Part",
    "Assembly / Integration",
    "Inspection & Handling",
]

PART_FORMS = [
    "Plate",
    "Sheet",
    "Block / Prismatic",
    "Shaft / Cylindrical",
    "Flange",
    "Bracket",
    "Frame",
    "Tube / Pipe",
    "Enclosure / Cover",
    "Gear",
    "Casting",
    "Assembly",
    "Standard Part",
    "Unknown",
]

_PROCESS_PRIORITY = [
    "Casting",
    "Forging",
    "Extrusion",
    "Laser Cutting",
    "Sheet-Metal Fabrication",
    "CNC Turning",
    "CNC Milling",
    "General Machining",
    "Drilling / Boring",
    "Threading / Tapping",
    "Welding / Fabrication",
    "Tube / Pipe Fabrication",
    "Grinding / Finishing",
    "Additive Manufacturing",
    "Purchased / Standard Part",
    "Assembly / Integration",
    "Inspection & Handling",
]


def _norm(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())


def _clamp(value: Any, low: int = 0, high: int = 100) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = 0
    return max(low, min(high, number))


def _unique(values: list[str]) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        clean = str(value or "").strip()
        if not clean:
            continue
        key = clean.casefold()
        if key in seen:
            continue
        seen.add(key)
        output.append(clean)
    return output


def _process_entries(ai_raw: dict) -> list[dict]:
    return [
        item for item in (ai_raw.get("manufacturing_processes") or [])
        if isinstance(item, dict)
    ]


def _all_text(ai_raw: dict, filename: str = "") -> str:
    material = ai_raw.get("material") or {}
    pieces = [
        filename,
        ai_raw.get("drawing_no"),
        ai_raw.get("description"),
        ai_raw.get("drawing_type"),
        material.get("family") if isinstance(material, dict) else "",
        material.get("grade") if isinstance(material, dict) else "",
        material.get("specification") if isinstance(material, dict) else "",
        " ".join(str(x) for x in (ai_raw.get("notes") or [])),
        " ".join(str(x) for x in (ai_raw.get("surface_finish") or [])),
        " ".join(str(x.get("process") or "") for x in _process_entries(ai_raw)),
        " ".join(
            str(x.get("part_name") or x.get("description") or "")
            for x in (ai_raw.get("assembly_parts") or [])
            if isinstance(x, dict)
        ),
    ]
    return " ".join(str(x or "") for x in pieces)


def _document_type(ai_raw: dict, text_norm: str) -> str:
    explicit = str(ai_raw.get("document_type") or "").strip()
    if explicit in DOCUMENT_TYPES:
        return explicit

    raw = _norm(ai_raw.get("drawing_type"))
    assembly_parts = ai_raw.get("assembly_parts") or []
    welds = ai_raw.get("welds") or []

    if raw in {"ASSEMBLY", "GA", "GENERALARRANGEMENT"} or len(assembly_parts) > 1:
        return "Assembly Drawing"
    if "GENERALARRANGEMENT" in text_norm or re.search(r"\bGA\b", str(ai_raw.get("description") or ""), re.I):
        return "General Arrangement"
    if raw == "WELDMENT" or welds or any(x in text_norm for x in ("WELDMENT", "FABRICATIONDRAWING")):
        return "Weldment / Fabrication Drawing"
    if raw in {"PART", "MACHINING", "SHEETMETAL"}:
        return "Part Drawing"
    if "DETAILDRAWING" in text_norm:
        return "Detail Drawing"
    return "Part Drawing"


def _part_form(ai_raw: dict, text_norm: str, document_type: str) -> str:
    explicit = str(ai_raw.get("part_form") or "").strip()
    if explicit in PART_FORMS:
        return explicit

    if document_type in {"Assembly Drawing", "General Arrangement"}:
        return "Assembly"
    if any(x in text_norm for x in ("SHAFT", "BUSH", "BUSHING", "SPINDLE", "SLEEVE", "ROLLER", "PIN")):
        return "Shaft / Cylindrical"
    if "FLANGE" in text_norm:
        return "Flange"
    if any(x in text_norm for x in ("TUBE", "PIPE", "RHS", "SHS")):
        return "Tube / Pipe"
    if "BRACKET" in text_norm:
        return "Bracket"
    if any(x in text_norm for x in ("FRAME", "SKID", "STRUCTURE")):
        return "Frame"
    if any(x in text_norm for x in ("ENCLOSURE", "COVER", "PANEL", "CABINET")):
        return "Enclosure / Cover"
    if "GEAR" in text_norm:
        return "Gear"
    if any(x in text_norm for x in ("CASTING", "CASTPART", "ASCAST")):
        return "Casting"
    if any(x in text_norm for x in ("PLATE", "LASERCUTPLATE")):
        return "Plate"
    if any(x in text_norm for x in ("SHEETMETAL", "SHEET")):
        return "Sheet"
    if any(x in text_norm for x in ("BOLT", "NUT", "WASHER", "BEARING", "STANDARDPART", "PURCHASED")):
        return "Standard Part"
    if _norm(ai_raw.get("drawing_type")) == "MACHINING":
        return "Block / Prismatic"
    return "Unknown"


def _canonical_process(name: str) -> str | None:
    n = _norm(name)
    rules = [
        (("CAST", "FOUNDRY"), "Casting"),
        (("FORG",), "Forging"),
        (("EXTRUS",), "Extrusion"),
        (("LASER",), "Laser Cutting"),
        (("PRESSBRAKE", "BEND", "FORMING", "SHEETMETAL"), "Sheet-Metal Fabrication"),
        (("CNCTURN", "TURNING", "LATHE"), "CNC Turning"),
        (("CNCMILL", "MILLING"), "CNC Milling"),
        (("MACHIN",), "General Machining"),
        (("DRILL", "BORING", "BORE"), "Drilling / Boring"),
        (("THREAD", "TAPPING", "TAP"), "Threading / Tapping"),
        (("TIG", "MIG", "WELD", "FABRICAT"), "Welding / Fabrication"),
        (("PIPE", "TUBE"), "Tube / Pipe Fabrication"),
        (("GRIND", "POLISH", "DEBURR", "FINISH"), "Grinding / Finishing"),
        (("ADDITIVE", "3DPRINT", "PRINTING"), "Additive Manufacturing"),
        (("PURCHASE", "STANDARDPART", "BOUGHTOUT"), "Purchased / Standard Part"),
        (("ASSEMBLY", "INTEGRATION"), "Assembly / Integration"),
        (("INSPECT", "QC", "HANDLING"), "Inspection & Handling"),
    ]
    for keys, target in rules:
        if any(key in n for key in keys):
            return target
    return None


def _manufacturing_types(
    ai_raw: dict,
    text_norm: str,
    document_type: str,
    part_form: str,
) -> list[str]:
    explicit = [str(x).strip() for x in (ai_raw.get("manufacturing_types") or []) if str(x).strip()]
    detected: list[str] = []

    for value in explicit:
        canonical = _canonical_process(value) or value
        detected.append(canonical)

    for process in _process_entries(ai_raw):
        canonical = _canonical_process(str(process.get("process") or ""))
        if canonical:
            detected.append(canonical)

    if ai_raw.get("welds"):
        detected.append("Welding / Fabrication")
    if ai_raw.get("bends"):
        detected.append("Sheet-Metal Fabrication")
    if ai_raw.get("threads"):
        detected.append("Threading / Tapping")
    if ai_raw.get("holes"):
        detected.append("Drilling / Boring")

    if any(x in text_norm for x in ("CASTING", "ASCAST", "FOUNDRY")):
        detected.append("Casting")
    if "FORGING" in text_norm or "FORGED" in text_norm:
        detected.append("Forging")
    if "EXTRUSION" in text_norm or "EXTRUDED" in text_norm:
        detected.append("Extrusion")
    if any(x in text_norm for x in ("3DPRINT", "ADDITIVEMANUFACTUR")):
        detected.append("Additive Manufacturing")

    if part_form == "Shaft / Cylindrical" and not any(x in detected for x in ("CNC Turning", "Casting", "Forging")):
        detected.insert(0, "CNC Turning")
    elif part_form in {"Block / Prismatic", "Flange", "Gear"} and not any(
        x in detected for x in ("CNC Milling", "CNC Turning", "Casting", "Forging")
    ):
        detected.insert(0, "CNC Milling")
    elif part_form in {"Plate", "Sheet", "Bracket", "Enclosure / Cover"}:
        if ai_raw.get("bends"):
            detected.insert(0, "Sheet-Metal Fabrication")
        elif not any(x in detected for x in ("Laser Cutting", "Sheet-Metal Fabrication")):
            detected.insert(0, "Laser Cutting")
    elif part_form == "Tube / Pipe":
        detected.insert(0, "Tube / Pipe Fabrication")

    raw_type = _norm(ai_raw.get("drawing_type"))
    if raw_type == "MACHINING" and not any(
        x in detected for x in ("CNC Milling", "CNC Turning", "General Machining")
    ):
        detected.insert(0, "General Machining")

    if document_type in {"Assembly Drawing", "General Arrangement"}:
        detected.append("Assembly / Integration")

    if not detected:
        detected.append("Inspection & Handling")

    detected = _unique(detected)
    order = {name: index for index, name in enumerate(_PROCESS_PRIORITY)}
    return sorted(detected, key=lambda name: order.get(name, 999))


def _evidence(ai_raw: dict, document_type: str, part_form: str, manufacturing_types: list[str]) -> list[dict]:
    result: list[dict] = []

    for item in (ai_raw.get("evidence") or []):
        if not isinstance(item, dict):
            continue
        result.append({
            "field": str(item.get("field") or "Engineering evidence"),
            "value": str(item.get("value") or ""),
            "basis": str(item.get("basis") or item.get("quote") or item.get("source") or "Drawing evidence"),
            "page": max(0, int(item.get("page") or 0)),
            "confidence": _clamp(item.get("confidence") or 0),
        })

    confidence = ai_raw.get("confidence") or {}
    if not isinstance(confidence, dict):
        confidence = {}

    def add(field: str, value: str, basis: str, score: int):
        if not value:
            return
        key = (field.casefold(), value.casefold())
        if any((x["field"].casefold(), x["value"].casefold()) == key for x in result):
            return
        result.append({
            "field": field,
            "value": value,
            "basis": basis,
            "page": 0,
            "confidence": _clamp(score),
        })

    material = ai_raw.get("material") or {}
    material_value = " ".join(
        str(material.get(key) or "").strip()
        for key in ("family", "grade", "specification")
    ).strip() if isinstance(material, dict) else ""

    add("Document Type", document_type, f"drawing_type={ai_raw.get('drawing_type') or 'part'}; assembly/weld evidence evaluated", ai_raw.get("classification_confidence") or 80)
    add("Part Form", part_form, "Description, feature and process signals", ai_raw.get("classification_confidence") or 75)
    add("Manufacturing Route", " → ".join(manufacturing_types[:6]), "Extracted process/features and deterministic manufacturing rules", ai_raw.get("classification_confidence") or 75)
    add("Material", material_value, "Title block / material callout extraction", confidence.get("material", 0))
    if ai_raw.get("thickness_mm") is not None:
        add("Thickness", f"{ai_raw.get('thickness_mm')} mm", "Thickness callout", confidence.get("thickness", 0))
    add("Drawing No.", str(ai_raw.get("drawing_no") or ""), "Title block extraction", confidence.get("drawing_no", 0))
    add("Revision", str(ai_raw.get("revision") or ""), "Revision/title block extraction", confidence.get("revision", 0))

    return result[:30]


def _classification_confidence(ai_raw: dict, manufacturing_types: list[str], evidence: list[dict]) -> int:
    explicit = ai_raw.get("classification_confidence")
    if explicit not in (None, ""):
        return _clamp(explicit)

    process_scores = [
        _clamp(item.get("confidence"))
        for item in _process_entries(ai_raw)
        if item.get("confidence") is not None
    ]
    evidence_scores = [
        _clamp(item.get("confidence"))
        for item in evidence
        if item.get("confidence") not in (None, 0)
    ]
    values = process_scores + evidence_scores
    if values:
        return _clamp(sum(values) / len(values))
    return 60 if manufacturing_types else 30


def review_fields(ai_raw: dict) -> list[dict]:
    """Evidence-aware readiness, not a probability of accuracy."""
    from app.extraction.cloud_providers import is_view_label
    category=str(ai_raw.get('manufacturing_category') or manufacturing_category(ai_raw, ai_raw.get('engineering_intelligence') or {}))
    material=ai_raw.get('material') or {}
    dims=[x for x in ai_raw.get('dimensions') or [] if isinstance(x,dict)]
    evidence=[x for x in ai_raw.get('evidence') or [] if isinstance(x,dict)]
    conf=ai_raw.get('confidence') or {}
    conflicts={_norm(x) for x in ai_raw.get('conflicting_fields') or []}
    result=[]
    def add(key,label,value,source='',required=True,aliases=()):
        present=bool(value) and str(value).strip().casefold() not in {'not detected','unknown','n/a','predicted / review required','engineering drawing','review required','none'}
        if key=='description' and is_view_label(value): present=False
        matching=[e for e in evidence if _norm(e.get('field')) in {_norm(key),_norm(label),*(_norm(a) for a in aliases)}]
        basis=str(source or (matching[0].get('basis') if matching else '') or '')
        if not present: status='Missing'
        elif _norm(key) in conflicts or _norm(label) in conflicts or any(_norm(a) in conflicts for a in aliases): status='Conflict'
        elif re.search(r'filename|candidate|estimate|predict|review|required|assum',basis,re.I): status='Review required'
        elif re.search(r'calculated|derived|geometry|volume',basis,re.I): status='Calculated — review'
        elif matching and any(_clamp(e.get('confidence'))>=80 for e in matching): status='Evidence available'
        else: status='Review required'
        result.append({'key':key,'label':label,'value':str(value) if present else '', 'status':status,'basis':basis or ('No reliable source recorded' if present else 'Not recovered'),'required':required})
    def num(key):
        try:
            val=float(ai_raw.get(key) or 0)
            return val if math.isfinite(val) and val>0 else None
        except (ValueError,TypeError):return None
    def dim(*labels):
        wanted={_norm(x) for x in labels}
        values=set()
        for row in dims:
            if _norm(row.get('label')) in wanted:
                try:
                    n=float(row.get('value_mm') or 0)
                    if math.isfinite(n) and n>0:values.add(n)
                except (ValueError,TypeError):pass
        return next(iter(values)) if len(values)==1 else None
    add('drawing_no','Drawing number',ai_raw.get('drawing_no'), 'Filename / review required' if _clamp(conf.get('drawing_no'))<60 else '')
    add('revision','Revision',ai_raw.get('revision'), 'Filename / review required' if _clamp(conf.get('revision'))<60 else '',False)
    add('description','Product description',ai_raw.get('description'),ai_raw.get('description_source',''))
    add('material','Material grade',' '.join(str(material.get(k) or '') for k in ('family','grade','specification')).strip() if isinstance(material,dict) else material,ai_raw.get('material_source',''))
    add('quantity','Quantity',num('product_quantity'),'Confirm order quantity')
    add('length_mm','Overall length (mm)',num('length_mm'),aliases=('Length','Overall Length','Overall X'))
    if category in {'Piping','Turning'}:
        add('outside_diameter','Outside diameter (mm)',dim('Outside Diameter','Outer Diameter','OD','Tube OD','Pipe OD','Overall Diameter','Maximum Diameter'),aliases=('OD','Diameter'))
        add('inside_diameter','Inside diameter (mm)',dim('Inside Diameter','Inner Diameter','ID','Tube ID','Pipe ID','Bore Diameter'),required=category=='Piping',aliases=('ID','Bore'))
        if category=='Piping':add('developed_length','Developed length (mm)',dim('Developed Length','Centerline Length','Centreline Length','Cut Length'),required=True)
    else:
        add('width_mm','Overall width (mm)',num('width_mm'),aliases=('Width','Overall Width','Overall Y'))
    if category in {'Piping','Sheet Metal','Plate Fabrication','Pressure Vessel & Tank'} or num('thickness_mm'):
        add('thickness_mm','Wall / material thickness (mm)',num('thickness_mm'),ai_raw.get('thickness_basis',''),aliases=('Thickness','Wall Thickness'))
    add('weight_kg','Finished weight (kg)',num('weight_kg'),ai_raw.get('weight_source',''),aliases=('Weight','Mass'))
    if category in {'Assembly','Structural Fabrication'}:
        add('assembly_parts','Component BOM',len(ai_raw.get('assembly_parts') or []) or None,'Component extraction — review')
    if category=='Sheet Metal':add('flat_pattern','Flat pattern / blank size',dim('Flat Pattern Length','Blank Length','Developed Length'),required=True)
    if category=='Pressure Vessel & Tank':add('pressure','Design pressure / code',ai_raw.get('design_pressure'),required=True)
    return result


def _completeness(ai_raw: dict, classification_confidence: int, rows: list[Any] | None = None) -> dict:
    confidence = ai_raw.get("confidence") or {}
    if not isinstance(confidence, dict):
        confidence = {}

    material = ai_raw.get("material") or {}
    material_ok = isinstance(material, dict) and any(str(material.get(k) or "").strip() for k in ("family", "grade", "specification"))
    dimensions = ai_raw.get("dimensions") or []
    processes = ai_raw.get("manufacturing_processes") or []
    uncertain = [str(x) for x in (ai_raw.get("missing_or_uncertain") or []) if str(x).strip()]

    weighted = [
        (bool(str(ai_raw.get("drawing_no") or "").strip()), 10),
        (material_ok, 15),
        (bool(dimensions), 15),
        (bool(processes), 15),
        (bool(ai_raw.get("product_quantity") or 0), 5),
        (classification_confidence >= 60, 10),
        (any(isinstance(x, dict) and str(x.get("tolerance") or "").strip() for x in dimensions), 10),
        (bool(ai_raw.get("holes") or ai_raw.get("threads") or ai_raw.get("bends") or ai_raw.get("welds") or ai_raw.get("chamfers")), 10),
        (bool(ai_raw.get("notes") or ai_raw.get("revision")), 10),
    ]
    engineering_score = sum(weight for passed, weight in weighted if passed)
    engineering_score = _clamp(engineering_score - min(20, len(uncertain) * 3))
    field_review=review_fields(ai_raw)
    required=[f for f in field_review if f['required']]
    # Availability is not verification; placeholders, AI suggestions and
    # conflict fields cannot count as evidence-backed measurements.
    supported=sum(f['status']=='Evidence available' for f in required)
    engineering_score=min(engineering_score,round(100*supported/max(1,len(required))))

    rate_coverage = 0
    row_confidence_scores: list[int] = []
    if rows:
        count = 0
        rated = 0
        for row in rows:
            category = str(getattr(row, "category", None) or (row.get("category") if isinstance(row, dict) else "")).upper()
            if category not in {"MATERIAL", "PROCESS", "LABOUR", "OTHER"}:
                continue
            count += 1
            rate = getattr(row, "rate", None) if not isinstance(row, dict) else row.get("rate")
            if float(rate or 0) > 0:
                rated += 1
            conf = getattr(row, "confidence", None) if not isinstance(row, dict) else row.get("confidence")
            row_confidence_scores.append({"Exact": 100, "Estimated": 72, "Assumed": 45}.get(str(conf), 50))
        if count:
            rate_coverage = round(rated * 100 / count)

    row_confidence = round(sum(row_confidence_scores) / len(row_confidence_scores)) if row_confidence_scores else 50
    extraction_scores = [
        _clamp(value)
        for value in confidence.values()
        if isinstance(value, (int, float)) and float(value) > 0
    ]
    extraction_confidence = round(sum(extraction_scores) / len(extraction_scores)) if extraction_scores else classification_confidence

    cost_confidence = _clamp(
        0.45 * rate_coverage
        + 0.35 * row_confidence
        + 0.20 * extraction_confidence
    ) if rows else _clamp(0.55 * extraction_confidence + 0.45 * classification_confidence)

    review_required = list(uncertain)
    review_required.extend(f"{f['label']}: {f['status']}" for f in required if f['status'] != "Evidence available")
    if not material_ok:
        review_required.append("Material / grade is not confirmed.")
    if not dimensions:
        review_required.append("Critical dimensions are not confirmed.")
    if not processes:
        review_required.append("Manufacturing route requires confirmation.")
    if classification_confidence < 70:
        review_required.append("Drawing/manufacturing classification confidence is below 70%.")
    if rows and rate_coverage < 100:
        review_required.append("One or more costing rows do not have an approved Rate Master value.")

    review_required = _unique(review_required)
    release_state = "READY"
    if engineering_score < 55 or cost_confidence < 45:
        release_state = "ATTENTION"
    elif review_required or engineering_score < 80 or cost_confidence < 75:
        release_state = "REVIEW"

    return {
        "engineering_data": engineering_score,
        "field_review": field_review,
        "cost_confidence": cost_confidence,
        "classification_confidence": classification_confidence,
        "rate_coverage": rate_coverage,
        "release_state": release_state,
        "review_required": review_required[:20],
    }


def build_cost_trace(rows: list[Any]) -> list[dict]:
    trace: list[dict] = []
    for row in rows or []:
        if isinstance(row, dict):
            get = row.get
        else:
            get = lambda key, default=None: getattr(row, key, default)

        qty = float(get("costingQty", 0) or 0)
        rate = float(get("rate", 0) or 0)
        amount = qty * rate
        unit = str(get("unit", "") or "")
        item = str(get("item", "") or "")
        category = str(get("category", "") or "")
        drawing_qty = str(get("drawingQty", "") or "")
        rate_source = str(get("rateSource", "") or "")
        confidence = str(get("confidence", "") or "")

        trace.append({
            "id": str(get("id", "") or ""),
            "category": category,
            "item": item,
            "drawing_basis": drawing_qty,
            "costing_qty": round(qty, 6),
            "unit": unit,
            "rate": round(rate, 6),
            "amount": round(amount, 2),
            "formula": f"{qty:g} {unit} × ₹{rate:g}/{unit or 'unit'} = ₹{amount:.2f}",
            "rate_source": rate_source,
            "confidence": confidence,
            "critical_score": _clamp(get("criticalScore", 0)),
        })
    return trace


def enrich_engineering_intelligence(
    ai_raw: dict | None,
    *,
    filename: str = "",
    source_format: str = "",
    rows: list[Any] | None = None,
) -> dict:
    data = dict(ai_raw or {})
    text_norm = _norm(_all_text(data, filename))

    document_type = _document_type(data, text_norm)
    part_form = _part_form(data, text_norm, document_type)
    manufacturing_types = _manufacturing_types(data, text_norm, document_type, part_form)
    evidence = _evidence(data, document_type, part_form, manufacturing_types)
    classification_confidence = _classification_confidence(data, manufacturing_types, evidence)

    primary = str(data.get("primary_manufacturing_type") or "").strip()
    if not primary:
        primary = manufacturing_types[0] if manufacturing_types else "Inspection & Handling"

    process_route = [str(x).strip() for x in (data.get("process_route") or []) if str(x).strip()]
    if not process_route:
        process_route = manufacturing_types.copy()

    data['part_form']=part_form
    data['primary_manufacturing_type']=primary
    data['evidence']=evidence
    canonical_categories={'Review Required','Sheet Metal','Piping','CNC Machining','Turning','Structural Fabrication','Plate Fabrication','Pressure Vessel & Tank','Casting','Forging','Extrusion','Additive Manufacturing','Standard Components','Assembly'}
    if (data.get('manufacturing_category') not in canonical_categories or data.get('manufacturing_category') == 'Review Required') and not (data.get('manual_review_fields') or {}).get('manufacturing_category'):
        data['manufacturing_category']=manufacturing_category(data, {'part_form':part_form,'primary_manufacturing_type':primary})
    completeness = _completeness(data, classification_confidence, rows)
    intelligence = {
        "document_type": document_type,
        "primary_manufacturing_type": primary,
        "manufacturing_types": manufacturing_types,
        "part_form": part_form,
        "classification_confidence": classification_confidence,
        "process_route": process_route,
        "evidence": evidence,
        "completeness": completeness,
        "source_format": source_format.upper() if source_format else "",
    }

    data["document_type"] = document_type
    data["primary_manufacturing_type"] = primary
    data["manufacturing_types"] = manufacturing_types
    data["part_form"] = part_form
    data["classification_confidence"] = classification_confidence
    data["process_route"] = process_route
    data["evidence"] = evidence
    data["engineering_intelligence"] = intelligence
    data.setdefault("manufacturing_category", manufacturing_category(data, intelligence))
    data.setdefault("quotation_scope", scope_from_notes(data))
    return data
