from __future__ import annotations
from app.standard_catalog import catalog_rows
from app.stock_catalog import stock_rows
from app.sheet_master import normalize_sheet
from app.manual_rfq import reference as manual_reference, ADDITIONS, SOURCE, apply_template_defaults, upgrade_starter, feature_count, positive, laser_units, historical_note
from app.manufacturing_scope import standard_component
from app.extraction.detail_ocr import read_detail, detail_text, cached_regions
from app.extraction import cloud_providers, provider_probe
from app import manufacturing_learning as learning
from app.extraction.completeness import coverage
from app.db import save_drawing_candidate, drawing_candidates_for_export, save_learning_sample, get_learning_sample, list_learning_samples, save_learning_benchmark_source
from app.extraction.ocr_runtime import ocr_configuration, smoke_test
from app.extraction.dimension_cleanup import clean_dimensions, dimension_name
from app.extraction.product_regions import source_text, geometry_text, administrative, dxf_administrative, normalize_length_units, field_applicability, vector_dimension_callouts, native_standalone_dimension_callouts, native_oriented_dimension_callouts
from app.drawing_evidence import attach_pdf_evidence, attach_dxf_evidence, attach_image_evidence, render_pdf_evidence_page, EVIDENCE_VERSION
from app.rfq_material import normalize_wall, pipe_dimensions, recover_positioned_round, developed_tube_length, is_round_tube, purchased_callouts, recover_printed_thickness, normalize_thickness, recover_cad_thickness
from app.extraction.stock_roles import recover_stock_roles
from app.engineering_intelligence import enrich_engineering_intelligence, build_cost_trace
from app.premium_engine import build_premium_estimate
from app.quotation_document import make_quotation_pdf, net_weight_labels
from app.db import (
    PERSISTENCE_BACKEND,
    DATABASE_CONFIGURED,
    LOCAL_DATABASE,
    DATABASE_ENGINE_FALLBACK,
    append_extraction_record,
    append_review_record,
    database_stats,
    dataset_counts_fast,
    db_ping,
    init_database,
    latest_review_by_hash,
    latest_extraction_by_hash,
    load_store,
    mutate_quotations,
    delete_quotation_ids,
    mutate_rate_db,
    save_store,
    training_samples_for_export,
    upsert_training_sample,
    save_workspace_session_db,
    save_workspace_file_db,
    get_workspace_session_db,
    list_workspace_sessions_db,
    get_workspace_file_db,
    delete_workspace_session_db,
)

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from xml.sax.saxutils import escape as xml_escape
from pathlib import Path
from typing import Literal
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter, monotonic
from threading import Lock
from functools import wraps
import base64
import importlib
import json
import os
import math
import re
import uuid
import tempfile
import zipfile
import urllib.error
import urllib.request

import pymupdf as fitz

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response, StreamingResponse, JSONResponse
from app.quota_cache import QuotaPaused
from app.access_control import gateway_required, gateway_decision
from starlette.concurrency import run_in_threadpool
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pydantic import BaseModel, Field, ValidationError
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

APP_DIR = Path(__file__).resolve().parent
LEGACY_DATA_DIR = APP_DIR.parent / "data"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


_HOT_CACHE: dict[str, object] = {}
_HOT_CACHE_NAMES = {"rates", "settings", "actuals"}


def load(name: str, default):
    if PERSISTENCE_BACKEND == "local" and name in _HOT_CACHE_NAMES and name in _HOT_CACHE:
        return _HOT_CACHE[name]

    try:
        value = load_store(name, default)
    except Exception as exc:
        # Database persistence is optional for the extraction critical path.
        # A cold/unavailable remote DB must never stop FastAPI from analyzing.
        if not isinstance(exc, QuotaPaused):
            print(f"[DB READ WARNING] {name}: {type(exc).__name__}: {exc}")
        if name == "quotations" or (PERSISTENCE_BACKEND == "firebase" and name not in {"settings", "rates"}):
            if isinstance(exc, QuotaPaused): raise
            raise HTTPException(status_code=503, detail="Persistence unavailable; retry after checking configuration.") from exc
        value = default

    if name in _HOT_CACHE_NAMES:
        _HOT_CACHE[name] = value

    return value


def save(name: str, data) -> None:
    try:
        save_store(name, data)
    except Exception as exc:
        # Keep the current request operational; callers that require confirmed
        # persistence have dedicated endpoints which can report DB availability.
        if isinstance(exc, QuotaPaused): raise
        print(f"[DB WRITE WARNING] {name}: {type(exc).__name__}")
        if PERSISTENCE_BACKEND == "firebase" or name == "rates":
            raise HTTPException(status_code=503, detail="Rate/database save failed. Your changes have not been confirmed saved.") from exc

    if name in _HOT_CACHE_NAMES:
        _HOT_CACHE[name] = data

def defaults_settings():
    return {
        "company_name": "AI Manufacturing Quotation",
        "currency": "INR",
        "material_wastage_pct": 10.0,
        "overhead_pct": 20.0,
        "markup_pct": 40.0,
        "auto_dataset_capture": True,
        "learn_from_corrections": True,
        "training_batch_threshold": 25,
        "critical_medium_threshold": 40,
        "critical_high_threshold": 70,
    }


def _rate(
    rid: str,
    category: str,
    name: str,
    grade: str,
    unit: str,
    price: float,
    critical: int,
    notes: str,
):
    return {
        "id": rid,
        "category": category,
        "name": name,
        "grade": grade,
        "unit": unit,
        "price": price,
        "critical_score": critical,
        "active": True,
        "notes": notes,
        "updated_at": now(),
    }


def default_rate_items():
    # These are editable starter values, not live market prices.
    return apply_template_defaults([
        _rate("MAT-SS-201", "MATERIAL", "Stainless Steel", "AISI 201", "kg", 210, 88, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-202", "MATERIAL", "Stainless Steel", "AISI 202", "kg", 225, 88, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-304", "MATERIAL", "Stainless Steel", "AISI 304", "kg", 280, 92, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-304L", "MATERIAL", "Stainless Steel", "AISI 304L", "kg", 295, 92, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-316", "MATERIAL", "Stainless Steel", "AISI 316", "kg", 380, 94, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-316L", "MATERIAL", "Stainless Steel", "AISI 316L", "kg", 400, 95, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-321", "MATERIAL", "Stainless Steel", "AISI 321", "kg", 410, 93, "Starter rate - replace with supplier rate"),
        _rate("MAT-SS-430", "MATERIAL", "Stainless Steel", "AISI 430", "kg", 190, 85, "Starter rate - replace with supplier rate"),
        _rate("MAT-MS-E250", "MATERIAL", "Mild Steel", "IS 2062 E250", "kg", 70, 82, "Starter rate - replace with supplier rate"),
        _rate("MAT-MS-E350", "MATERIAL", "Mild Steel", "IS 2062 E350", "kg", 78, 82, "Starter rate - replace with supplier rate"),
        _rate("MAT-CS-A36", "MATERIAL", "Carbon Steel", "ASTM A36", "kg", 75, 80, "Starter rate - replace with supplier rate"),
        _rate("MAT-CS-S355J0", "MATERIAL", "Carbon / Structural Steel", "S355J0 / 1.0553", "kg", 85, 95, "Starter rate - edit in Rate Master"),

        _rate("MAT-AL-5052", "MATERIAL", "Aluminium", "5052-H32", "kg", 310, 88, "Starter rate - replace with supplier rate"),
        _rate("MAT-AL-6061", "MATERIAL", "Aluminium", "6061-T6", "kg", 340, 88, "Starter rate - replace with supplier rate"),
        _rate("MAT-AL-6082", "MATERIAL", "Aluminium", "6082-T6", "kg", 360, 88, "Starter rate - replace with supplier rate"),
        _rate("MAT-GI-DX51", "MATERIAL", "Galvanized Steel", "DX51D+Z", "kg", 95, 84, "Starter rate - replace with supplier rate"),
        _rate("MAT-CU-C110", "MATERIAL", "Copper", "C110", "kg", 780, 96, "Starter rate - replace with supplier rate"),
        _rate("MAT-BR-C260", "MATERIAL", "Brass", "C260", "kg", 520, 92, "Starter rate - replace with supplier rate"),
        _rate("PROC-LASER", "PROCESS", "Laser Cutting", "", "job", 450, 75, "Machine/setup rate"),
        _rate("PROC-BEND", "PROCESS", "Press Brake Forming", "", "job", 350, 70, "Bending/forming rate"),
        _rate("PROC-TIG", "PROCESS", "TIG Welding", "", "m", 250, 85, "Weld rate per metre"),
        _rate("PROC-MIG", "PROCESS", "MIG Welding", "", "m", 180, 80, "Weld rate per metre"),
        _rate("PROC-STUD", "PROCESS", "Stud Welding", "", "stud", 50, 65, "Rate per stud"),
        _rate("PROC-GRIND", "PROCESS", "Grinding & Flush", "", "job", 350, 70, "Finishing rate"),
        _rate("PROC-DEBURR", "PROCESS", "Deburring", "", "job", 150, 55, "Edge cleanup rate"),
        _rate("PROC-DRILL", "PROCESS", "Drilling", "", "hole", 15, 55, "Rate per hole"),
        _rate("PROC-POLISH", "PROCESS", "Polishing", "", "m2", 600, 75, "Surface finishing rate"),
        _rate("PROC-PASS", "PROCESS", "Passivation", "", "job", 500, 70, "Passivation allowance"),
        _rate("PROC-COAT", "PROCESS", "Powder Coating", "", "m2", 300, 75, "Coating rate"),
        _rate("PROC-QC", "PROCESS", "Inspection & Handling", "", "job", 150, 45, "Inspection allowance"),
        _rate("PROC-WELD", "PROCESS", "General / Tack Welding", "", "job", 300, 80, "Starter rate - edit in Rate Master"),
        _rate("PROC-SAW", "PROCESS", "Saw / Raw Stock Cutting", "", "job", 200, 70, "Starter rate - edit in Rate Master"),
        _rate("PROC-TURN", "PROCESS", "CNC Turning", "", "hr", 650, 90, "Starter hourly machine rate - edit in Rate Master"),
        _rate("PROC-BORE", "PROCESS", "Drilling / Boring", "", "job", 350, 85, "Starter rate - edit in Rate Master"),
        _rate("PROC-THREAD", "PROCESS", "Threading / Tapping", "", "job", 250, 90, "Starter rate - edit in Rate Master"),
        _rate("PROC-CHAMFER", "PROCESS", "Chamfering", "", "job", 120, 65, "Starter rate - edit in Rate Master"),
        _rate("PROC-MACHINE", "PROCESS", "General Machining", "", "hr", 700, 90, "Starter hourly machine rate - edit in Rate Master"),
        _rate("PROC-MILL", "PROCESS", "CNC Milling", "", "hr", 800, 90, "Starter hourly machine rate - edit in Rate Master"),
        _rate("PROC-MANUAL-MILL", "PROCESS", "Manual Milling", "", "hr", 550, 80, "Starter hourly machine rate - edit in Rate Master"),
        _rate("PROC-SHEAR", "PROCESS", "Shearing", "", "job", 250, 65, "Starter job rate - edit in Rate Master"),
        _rate("PROC-PLASMA", "PROCESS", "Plasma Cutting", "", "job", 500, 75, "Starter job rate - edit in Rate Master"),
        _rate("PROC-WATERJET", "PROCESS", "Waterjet Cutting", "", "job", 800, 75, "Starter job rate - edit in Rate Master"),
        _rate("PROC-HAND-GRIND", "PROCESS", "Hand Grinding / Cut-off", "", "hr", 350, 70, "Starter hourly labour/machine allowance - edit in Rate Master"),

        _rate("LAB-FAB", "LABOUR", "Fabricator", "", "hr", 350, 65, "Skilled fabricator labour"),
        _rate("LAB-TIG", "LABOUR", "TIG Welder", "", "hr", 450, 75, "TIG welder labour"),
        _rate("LAB-MIG", "LABOUR", "MIG Welder", "", "hr", 400, 70, "MIG welder labour"),
        _rate("LAB-FINISH", "LABOUR", "Finishing Operator", "", "hr", 300, 55, "Grinding/polishing labour"),
        _rate("LAB-QC", "LABOUR", "QC / Handling", "", "hr", 250, 45, "QC and handling labour"),
        _rate("LAB-MACH", "LABOUR", "Machinist", "", "hr", 500, 78, "Starter rate - edit in Rate Master"),
        _rate("LAB-MACHINE", "LABOUR", "Machine Operator", "", "hr", 350, 65, "Starter rate - edit in Rate Master"),
        _rate("LAB-WELD", "LABOUR", "Welder / Fabricator", "", "hr", 400, 75, "Starter rate - edit in Rate Master"),

        _rate("OTHER-PACK", "OTHER", "Packing", "", "job", 250, 40, "Packing allowance"),
        _rate("OTHER-CONS", "OTHER", "Welding Consumables", "", "job", 200, 60, "Consumables allowance"),
        _rate("COMM-WASTE", "COMMERCIAL", "Material Wastage", "", "%", 8, 60, "Applied to material cost"),
        _rate("COMM-OH", "COMMERCIAL", "Factory Overhead", "", "%", 12, 65, "Applied to direct cost + material wastage"),
        _rate("COMM-MARKUP", "COMMERCIAL", "Profit / Markup", "", "%", 15, 80, "Applied to manufacturing cost"),
    ] + [_rate(rid, cat, name, grade, unit, price, 75, SOURCE + evidence) for rid,cat,name,grade,unit,price,evidence in ADDITIONS] + [_rate(rid,cat,name,grade,unit,price,60,notes) for rid,cat,name,grade,unit,price,notes in catalog_rows()] + [_rate(*row) for row in stock_rows()])


def _repair_default_rates(existing_rates: list[dict] | None) -> tuple[list[dict], int]:
    """
    Ensure every built-in starter Rate Master row exists.

    Rules:
    - Never overwrite a positive engineer-entered rate.
    - Re-add a built-in row if it was missing.
    - Fill a zero/blank built-in rate from the starter default.
    - Fill blank metadata only.
    - Keep all custom/user-created Rate Master rows.
    """
    defaults = default_rate_items()
    rows = [
        dict(row)
        for row in (existing_rates or [])
        if isinstance(row, dict)
    ]

    by_id = {
        str(row.get("id") or ""): row
        for row in rows
        if row.get("id")
    }

    changed = 0

    for default in defaults:
        default_id = str(default["id"])
        row = by_id.get(default_id)

        if row is None:
            clone = dict(default)
            rows.append(clone)
            by_id[default_id] = clone
            changed += 1
            continue

        if row.get("user_edited"):
            continue
        if upgrade_starter(row):
            changed += 1
        # Preserve approved/manual positive prices. Only repair missing/zero values.
        if float(row.get("price", 0) or 0) <= 0 and float(default.get("price", 0) or 0) > 0:
            row["price"] = default["price"]
            row["updated_at"] = now()
            changed += 1

        for key in ("category", "name", "grade", "unit"):
            if not str(row.get(key) or "").strip():
                row[key] = default.get(key, "")
                changed += 1

        if row.get("active") is None:
            row["active"] = True
            changed += 1

        if row.get("critical_score") is None:
            row["critical_score"] = default.get("critical_score", 50)
            changed += 1

        notes = str(row.get("notes") or "").strip()
        if not notes or notes.upper().startswith("ENTER APPROVED"):
            row["notes"] = default.get("notes", "Starter rate - edit in Rate Master")
            changed += 1

    for i, row in enumerate(rows):
        normalized = normalize_sheet(row)
        if normalized != row:
            rows[i] = normalized
            changed += 1
    return rows, changed


def workbook_rate_rows(current):
    """Update workbook-backed rows only, retain custom rows and their active state."""
    from app.manual_rfq import UPDATES
    defaults = {r['id']:r for r in default_rate_items()}
    selected = set(UPDATES) | {r[0] for r in ADDITIONS}
    rows = [dict(r) for r in current if isinstance(r, dict)]
    by_id = {str(r.get('id')):r for r in rows}
    for key in sorted(selected):
        default = defaults[key]
        if key not in by_id:
            rows.append(dict(default))
        else:
            by_id[key].update(price=default['price'], unit=default['unit'], notes=default['notes'], updated_at=now())
    return rows


def sync_workbook_rates(force=False):
    marker = load_store('workbook_rate_import_v76', {})
    if force and PERSISTENCE_BACKEND == 'firebase':
        from app.firebase_store import repository
        current = repository().load('rates', [], fresh=True)
    else:
        current = load_store('rates', [])
    if marker and not force:
        return current
    repaired, _ = _repair_default_rates(current)
    rows = workbook_rate_rows(repaired)
    # No swallowed exception: success only after committing the rate rows.
    save_store('rates', rows)
    save_store('workbook_rate_import_v76', {'source':'quotation template excel.xlsx', 'applied_at':now()})
    _HOT_CACHE['rates'] = rows
    return rows


def ensure_default_rates() -> tuple[list[dict], int]:
    current = load_store("rates", []) if PERSISTENCE_BACKEND == "firebase" else load("rates", [])
    repaired, changed = _repair_default_rates(
        current if isinstance(current, list) else []
    )

    if changed or not isinstance(current, list):
        save_store("rates", repaired)
        _HOT_CACHE["rates"] = repaired

    return repaired, changed


def ensure_data():
    current_settings = load_store("settings", None) if PERSISTENCE_BACKEND == "firebase" else load("settings", None)

    if not isinstance(current_settings, dict):
        save("settings", defaults_settings())
    else:
        merged_settings = {
            **defaults_settings(),
            **current_settings,
        }
        if merged_settings != current_settings:
            save("settings", merged_settings)

    # Always guarantee the complete built-in starter Rate Master.
    ensure_default_rates()
    sync_workbook_rates()

    if PERSISTENCE_BACKEND == 'firebase':
        # Empty Firestore collections already have the correct logical default.
        # Do not download the entire history at every backend startup.
        return
    for name, default in [
        ("extractions", []),
        ("reviews", []),
        ("revisions", []),
        ("actuals", []),
        ("approvals", []),
        ("audit", []),
        (
            "dataset_meta",
            {
                "version": 1,
                "reviewed_at_version": 0,
            },
        ),
    ]:
        value = load(name, None)

        if value is None:
            save(name, default)


# Database startup must never make the FastAPI function unimportable. Vercel
# functions are ephemeral and should not run schema creation/migrations during a
# cold import. Seed the read-through cache immediately there; persistence is
# attempted only by endpoints/background writes. Traditional/local deployments
# keep the existing initialization behavior.
if os.getenv("VERCEL"):
    _HOT_CACHE["settings"] = defaults_settings()
    try:
        _HOT_CACHE["rates"] = _repair_default_rates([])[0]
    except Exception:
        _HOT_CACHE["rates"] = []
    _HOT_CACHE.setdefault("quotations", [])
    _HOT_CACHE.setdefault("actuals", [])
else:
    try:
        init_database(LEGACY_DATA_DIR)
        ensure_data()
    except Exception as exc:
        print(f"[DB STARTUP WARNING] {type(exc).__name__}: {exc}")
        _HOT_CACHE["settings"] = defaults_settings()
        try:
            _HOT_CACHE["rates"] = _repair_default_rates([])[0]
        except Exception:
            _HOT_CACHE["rates"] = []
        _HOT_CACHE.setdefault("quotations", [])
        _HOT_CACHE.setdefault("actuals", [])

EXTRACTION_PIPELINE_VERSION = "v165-piping-dimension-recovery"
MAX_UPLOAD_BYTES = max(1, int(os.getenv("MAX_UPLOAD_MB", "100"))) * 1024 * 1024


def _safe_download_filename(filename):
    name = str(filename or 'drawing').replace('\\', '/').rsplit('/', 1)[-1]
    return re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('._')[:180] or 'drawing'


async def read_upload(file: UploadFile) -> bytes:
    """Read an upload with a hard size limit so worker memory stays bounded."""
    declared_size = getattr(file, "size", None)
    if isinstance(declared_size, int) and declared_size > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File is too large. Maximum upload size is {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
        )

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File is too large. Maximum upload size is {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
        )
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return content

app = FastAPI(title="AI Manufacturing Quotation API", version="0.15.0")

@app.exception_handler(QuotaPaused)
async def firestore_quota_handler(request, exc):
    return JSONResponse(status_code=503, headers={'Retry-After':str(exc.retry_after)}, content={'detail':str(exc), 'code':'FIREBASE_QUOTA_PAUSED','retry_after_seconds':exc.retry_after})


def firebase_quota_status():
    if PERSISTENCE_BACKEND != 'firebase': return {'circuit':'not_applicable'}
    try:
        from app.firebase_store import repository
        return repository().quota_status()
    except Exception:
        return {'circuit':'unavailable'}

@app.get('/api/database/quota-status')
def database_quota_status():
    return firebase_quota_status()


def require_cloud_master(name, default):
    # Mutation paths must not construct replacement lists from starter defaults
    # when the real Rate Master cannot be read.
    if PERSISTENCE_BACKEND == 'firebase':
        from app.firebase_store import repository
        return repository().load(name,default,fresh=True)
    return load(name,default)


_allowed_origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://[::1]:3000",
]

_frontend_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_ORIGIN", "").split(",")
    if origin.strip()
]
for _frontend_origin in _frontend_origins:
    if _frontend_origin not in _allowed_origins:
        _allowed_origins.append(_frontend_origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_origin_regex=None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "Retry-After", "X-Rate-Master-Source", "X-Settings-Source"],
)

app.add_middleware(GZipMiddleware, minimum_size=1024)

# Public readiness contains no customer data or provider configuration.
@app.get('/healthz')
def public_readiness():
    if gateway_required() and len(os.getenv('QUOTATION_GATEWAY_SECRET','')) < 32:
        return JSONResponse(status_code=503, content={'status':'gateway_not_configured'})
    return {'status':'ok'}

@app.middleware('http')
async def enforce_private_gateway(request, call_next):
    if request.url.path == '/healthz' and request.method == 'GET':
        return await call_next(request)
    decision = gateway_decision(request.headers.get('X-Quotation-Gateway'))
    if decision != 200:
        return JSONResponse(status_code=decision, content={'detail': 'Private gateway authentication required.' if decision == 401 else 'Private gateway is not configured.'}, headers={'Cache-Control':'no-store'})
    if gateway_required() and request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin.rstrip("/") not in _allowed_origins):
            return JSONResponse(status_code=403, content={"detail":"Cross-origin mutation rejected."}, headers={"Cache-Control":"no-store"})
    response = await call_next(request)
    if gateway_required():
        response.headers['Cache-Control'] = 'private, no-store'
    return response

@app.get("/api/integrations/status")
def integrations_status():
    return {"storage_backend": PERSISTENCE_BACKEND, "database_connected": db_ping(), "firebase_quota": firebase_quota_status(), "providers": cloud_providers.status(), "external_drawing_processing_allowed": cloud_providers.permitted()}



class Drawing(BaseModel):
    quotation_scope: str | None = None
    manufacturing_category: str | None = None
    weight_basis: str | None = None
    drawing_no: str
    revision: str
    description: str
    material: str
    thickness_mm: float
    weight_kg: float
    quantity: int
    notes: list[str] = Field(default_factory=list)


class RateItem(BaseModel):
    id: str = ""
    category: Literal["MATERIAL", "PROCESS", "LABOUR", "OTHER", "COMMERCIAL"]
    name: str
    grade: str = ""
    unit: str
    price: float = Field(ge=0)
    critical_score: int = Field(default=50, ge=0, le=100)
    active: bool = True
    notes: str = ""
    updated_at: str = ""
    length_mm: float | None = None
    width_mm: float | None = None
    thickness_mm: float | None = None
    density_kg_m3: float | None = None
    sheet_size: Literal["Full", "Half", "Quarter", "Custom"] | None = None
    sheet_weight_kg: float | None = None
    sheet_reference: str | None = None
    user_edited: bool = False


class Row(BaseModel):
    id: str
    category: str
    item: str
    drawingQty: str
    costingQty: float
    unit: str
    rate: float
    cost: float
    confidence: Literal["Exact", "Estimated", "Assumed"]
    rateId: str | None = None
    rateSource: str = "Manual / Included"
    criticalScore: int = Field(default=50, ge=0, le=100)
    manualQuantity: bool | None = None
    stockUnitWeightKg: float | None = Field(default=None, gt=0)
    stockCapacity: int | None = Field(default=None, gt=0)
    manualStockSelection: bool | None = None
    stockOrderQty: int | None = Field(default=None, gt=0)


class CostReq(BaseModel):
    rows: list[Row]
    # Commercial percentages are controlled in Settings.
    # These legacy percentage fields remain accepted for backward compatibility,
    # but the UI no longer edits them directly on the costing sheet.
    material_wastage_pct: float | None = None
    overhead_pct: float | None = None
    markup_pct: float | None = None

    # Engineer-editable commercial amount overrides on the cost sheet.
    material_wastage_override: float | None = None
    overhead_override: float | None = None
    markup_override: float | None = None
    selling_price_override: float | None = None


class RateSyncReq(BaseModel):
    row: Row
    material_family: str = ""
    material_grade: str = ""
    material_specification: str = ""


class Summary(BaseModel):
    direct_cost: float
    material_wastage: float
    overhead: float
    manufacturing_cost: float
    markup: float
    selling_price: float
    material_wastage_pct: float = 0
    overhead_pct: float = 0
    markup_pct: float = 0
    material_wastage_critical: int = 0
    overhead_critical: int = 0
    markup_critical: int = 0


class ReviewReq(BaseModel):
    extraction_id: str
    file_hash: str
    drawing: Drawing
    rows: list[Row]
    ai_raw: dict = Field(default_factory=dict)
    summary: Summary | None = None
    commercial_overrides: dict = Field(default_factory=dict)


class RevisionReq(BaseModel):
    drawing: Drawing
    note: str = "Snapshot"
    summary: Summary | None = None
    rows: list[Row] = Field(default_factory=list)
    ai_raw: dict = Field(default_factory=dict)


class QuoteReq(BaseModel):
    draft_id: str | None = None
    customer: str
    drawing: Drawing
    summary: Summary
    rows: list[Row] = Field(default_factory=list)
    status: str = "Draft"


class PremiumEstimateReq(BaseModel):
    drawing: Drawing
    rows: list[Row] = Field(default_factory=list)
    ai_raw: dict = Field(default_factory=dict)


class ActualCostReq(BaseModel):
    drawing: Drawing
    quoted_cost: float = Field(default=0, ge=0)
    actual_cost: float = Field(default=0, ge=0)
    quoted_hours: float = Field(default=0, ge=0)
    actual_hours: float = Field(default=0, ge=0)
    notes: str = ""


class ApprovalReq(BaseModel):
    items: list[BatchQuoteItem] = Field(default_factory=list)
    quote_id: str = ""
    drawing_no: str = ""
    action: Literal["approve", "reject", "revision"]
    role: str = "Estimator"
    note: str = ""


class QuoteDeleteBatchReq(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class QuoteRenameReq(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class ExportReq(BaseModel):
    drawing: Drawing
    rows: list[Row]
    summary: Summary


class DetailedExportReq(ExportReq):
    customer: str = ""
    engineering: dict = Field(default_factory=dict)
    bom: list[dict] = Field(default_factory=list)


class PdfReq(ExportReq):
    customer: str = "Customer"
    engineering: dict = Field(default_factory=dict)
    preview_image: str = Field(default="", max_length=2_900_000)
    gst_pct: float = Field(default=18.0, ge=0, le=100)


class BatchQuoteItem(BaseModel):
    drawing: Drawing
    rows: list[Row]
    summary: Summary


class BatchPdfReq(BaseModel):
    customer: str = "Customer"
    mode: Literal["separate", "merge"]
    items: list[BatchQuoteItem]


class BatchSaveReq(BaseModel):
    draft_ids: list[str] = Field(default_factory=list)
    customer: str
    mode: Literal["separate", "merge"]
    items: list[BatchQuoteItem]
    status: str = "Draft"


class EngineeringArtifactReq(BaseModel):
    file_hash: str = ""
    filename: str = ""
    drawing: Drawing
    rows: list[Row] = Field(default_factory=list)
    ai_raw: dict = Field(default_factory=dict)


class FallbackAnalysisReq(BaseModel):
    filename: str
    source_format: str = ""
    reason: str = ""


class CadAnalysisReq(BaseModel):
    filename: str
    file_hash: str
    format: str
    parser_status: str = "parsed"
    root_name: str = ""
    part_count: int = 1
    mesh_count: int = 0
    triangle_count: int = 0
    dimensions_mm: dict[str, float] = Field(default_factory=dict)
    surface_area_mm2: float = 0
    volume_mm3: float = 0
    component_names: list[str] = Field(default_factory=list)
    shape_hint: str = ""
    step_metadata: dict = Field(default_factory=dict)


class WorkspaceSessionReq(BaseModel):
    name: str = "Quotation Dataset"
    payload: dict = Field(default_factory=dict)


class Settings(BaseModel):
    company_name: str
    currency: str
    material_wastage_pct: float
    overhead_pct: float
    markup_pct: float
    auto_dataset_capture: bool
    learn_from_corrections: bool
    training_batch_threshold: int
    critical_medium_threshold: int = 40
    critical_high_threshold: int = 70


DFM_STANDARD_REFERENCES = [
    {
        "standard": "ISO 2768-1:1989",
        "scope": "General linear/angular tolerances where individual tolerances are not specified; applicable to metal-removal and formed sheet-metal parts. ISO 2768 edition 2 is in publication transition.",
    },
    {
        "standard": "ISO 1101:2017",
        "scope": "Geometrical tolerancing language for form, orientation, location and run-out.",
    },
    {
        "standard": "ISO 5458:2018",
        "scope": "Pattern and combined geometrical specifications; useful for repeated-hole/location patterns where applicable.",
    },
    {
        "standard": "ISO 21920-1:2021",
        "scope": "Surface-texture indication rules in technical product documentation.",
    },
    {
        "standard": "ISO 13715:2017",
        "scope": "Indication and dimensioning of edges of undefined shape / edge condition.",
    },
    {
        "standard": "ISO 2553:2019",
        "scope": "Symbolic representation of welded joints on technical drawings; current published edition while revision work is underway.",
    },
    {
        "standard": "ISO 9013:2017 + Amd 1:2024",
        "scope": "Thermal-cut classification, geometrical product specification and quality tolerances for oxyfuel/plasma/laser cuts where referenced.",
    },
    {
        "standard": "ISO 965-1:2026",
        "scope": "Tolerance system for ISO general-purpose metric screw threads (M).",
    },
]


def _artifact_process_names(ai_raw: dict, rows: list[Row]) -> list[str]:
    values: list[str] = []

    for item in ai_raw.get("manufacturing_processes") or []:
        if isinstance(item, dict):
            name = str(item.get("process") or item.get("name") or item.get("operation") or "").strip()
        else:
            name = str(item).strip()
        if name:
            values.append(name)

    for row in rows:
        if row.category.upper() == "PROCESS" and row.item:
            values.append(row.item)

    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _dfm_classification(processes: list[str], ai_raw: dict) -> str:
    hay = " ".join(processes).casefold()
    fabrication_words = (
        "laser", "shear", "plasma", "waterjet", "bend", "forming",
        "weld", "grind", "polish", "passivation", "coat",
    )
    machining_words = (
        "turn", "mill", "machine", "drill", "bore", "tap",
        "thread", "chamfer", "ream", "cnc",
    )

    fabrication = any(word in hay for word in fabrication_words) or bool(ai_raw.get("bends") or ai_raw.get("welds"))
    machining = any(word in hay for word in machining_words) or bool(ai_raw.get("threads") or ai_raw.get("chamfers"))

    if fabrication and machining:
        return "Fabrication + Machining"
    if machining:
        return "Machining"
    if fabrication:
        return "Fabrication"
    return "Manufacturing route requires engineer review"


def _feature_number(item: object, keys: tuple[str, ...]) -> float | None:
    if not isinstance(item, dict):
        return None

    for key in keys:
        value = item.get(key)
        if value is None:
            continue
        match = re.search(r"-?\d+(?:\.\d+)?", str(value))
        if match:
            try:
                return float(match.group(0))
            except ValueError:
                pass
    return None


def _generate_dfm(payload: EngineeringArtifactReq) -> dict:
    drawing = payload.drawing
    ai_raw = payload.ai_raw or {}
    processes = _artifact_process_names(ai_raw, payload.rows)
    intelligence = ai_raw.get("engineering_intelligence") or {}
    classification = (
        str(intelligence.get("primary_manufacturing_type") or "").strip()
        or _dfm_classification(processes, ai_raw)
    )
    checks: list[dict] = []

    def add_check(area: str, result: str, finding: str, recommendation: str, standard: str = ""):
        checks.append({
            "area": area,
            "result": result,
            "finding": finding,
            "recommendation": recommendation,
            "standard": standard,
        })

    material_ok = bool(drawing.material and drawing.material.casefold() not in {"not detected", "unknown"})
    add_check(
        "Material definition",
        "PASS" if material_ok else "REVIEW",
        drawing.material if material_ok else "Material/grade is not fully defined.",
        "Confirm material family, grade and applicable material specification before release.",
    )

    if "Fabrication" in classification:
        add_check(
            "Sheet / plate thickness",
            "PASS" if drawing.thickness_mm > 0 else "FAIL",
            f"Thickness detected: {drawing.thickness_mm:g} mm." if drawing.thickness_mm > 0 else "Thickness is missing for a fabrication route.",
            "Verify thickness against selected stock and cutting/forming capability." if drawing.thickness_mm > 0 else "Add or confirm thickness before production planning.",
            "ISO 2768 / ISO 2768-1",
        )

    dimensions = ai_raw.get("dimensions") or []
    has_tolerance = any(
        isinstance(item, dict)
        and any(item.get(key) not in (None, "", "Not detected") for key in ("tolerance", "upper_tolerance", "lower_tolerance", "plus_minus"))
        for item in dimensions
    )
    add_check(
        "Dimensional tolerances",
        "PASS" if has_tolerance else "REVIEW",
        "Explicit tolerance information detected." if has_tolerance else "No explicit dimensional tolerance was detected in the extracted features.",
        "Confirm general tolerance note/class or add critical feature tolerances.",
        "ISO 2768 / ISO 2768-1",
    )

    confidence = ai_raw.get("confidence") or {}
    if isinstance(confidence, dict) and confidence:
        low_fields = [str(key) for key, value in confidence.items() if float(value or 0) < 70]
        add_check(
            "Drawing extraction confidence",
            "REVIEW" if low_fields else "PASS",
            f"Low-confidence fields: {', '.join(low_fields[:6])}" if low_fields else "No low-confidence extracted fields.",
            "Engineer-check every low-confidence feature before production release.",
        )

    if drawing.thickness_mm > 0 and ai_raw.get("holes"):
        risky_holes = []
        for item in ai_raw.get("holes") or []:
            diameter = _feature_number(item, ("diameter_mm", "diameter", "size_mm", "size"))
            if diameter is not None and diameter < 0.8 * drawing.thickness_mm:
                risky_holes.append(diameter)
        if risky_holes:
            add_check(
                "Small holes vs thickness",
                "REVIEW",
                f"{len(risky_holes)} hole(s) are smaller than ~0.8 × material thickness.",
                "Confirm cutting/drilling method, pierce quality and tolerance capability.",
            )

    if drawing.thickness_mm > 0 and ai_raw.get("bends"):
        tight_bends = []
        for item in ai_raw.get("bends") or []:
            radius = _feature_number(item, ("inside_radius_mm", "radius_mm", "radius", "r"))
            if radius is not None and radius < drawing.thickness_mm:
                tight_bends.append(radius)
        if tight_bends:
            add_check(
                "Bend radius",
                "REVIEW",
                f"{len(tight_bends)} bend-radius value(s) are below material thickness.",
                "Confirm material ductility, tooling radius and cracking risk.",
            )

    if ai_raw.get("welds"):
        weld_has_detail = any(
            isinstance(item, dict)
            and any(str(item.get(key) or "").strip() for key in ("type", "size", "length", "symbol", "process"))
            for item in ai_raw.get("welds") or []
        )
        add_check(
            "Weld definition / accessibility",
            "PASS" if weld_has_detail else "REVIEW",
            "Weld callouts detected." if weld_has_detail else "Weld features are present but the extracted weld definition is incomplete.",
            "Confirm weld type, size, access, sequence and inspection requirement.",
            "ISO 2553:2019",
        )

    if ai_raw.get("threads"):
        add_check(
            "Thread manufacturability",
            "REVIEW",
            f"{len(ai_raw.get('threads') or [])} threaded-feature callout(s) detected.",
            "Verify metric-thread tolerance class, engagement depth, tool access and edge distance.",
            "ISO 965-1:2026",
        )

    process_text = " ".join(processes).casefold()
    if any(name in process_text for name in ("laser", "plasma", "oxyfuel", "thermal cut")):
        add_check(
            "Thermal-cut quality",
            "REVIEW",
            "A thermal cutting process is included in the manufacturing route.",
            "Confirm cut-quality class, edge condition and dimensional tolerance required by the drawing/customer specification.",
            "ISO 9013:2017 + Amd 1:2024",
        )

    if len(ai_raw.get("holes") or []) >= 2:
        add_check(
            "Hole / feature pattern",
            "REVIEW",
            f"{len(ai_raw.get('holes') or [])} hole feature(s) detected; pattern/location capability should be confirmed.",
            "Verify positional scheme, datums and combined-pattern requirements where they are specified.",
            "ISO 5458:2018 / ISO 1101:2017",
        )

    surface_items = ai_raw.get("surface_finish") or []
    if surface_items:
        add_check(
            "Surface texture",
            "REVIEW",
            f"{len(surface_items)} surface-finish / texture callout(s) detected.",
            "Verify symbol interpretation, required parameter/value and whether the selected process can achieve it.",
            "ISO 21920-1:2021",
        )

    notes_text = " ".join(str(note) for note in (ai_raw.get("notes") or drawing.notes or []))
    if "sharp" in notes_text.casefold() or "deburr" in notes_text.casefold():
        add_check(
            "Edge condition",
            "PASS",
            "Edge/deburr requirement detected in drawing notes.",
            "Carry edge condition into the manufacturing and inspection plan.",
            "ISO 13715:2017",
        )
    else:
        add_check(
            "Edge condition",
            "REVIEW",
            "No explicit extracted edge-break/deburr requirement was found.",
            "Confirm whether sharp-edge removal / edge-break is required.",
            "ISO 13715:2017",
        )

    process_plan = []
    for index, process in enumerate(processes, 1):
        process_plan.append({
            "sequence": index,
            "process": process,
            "tooling": "Confirm machine/tooling from feature size, tolerance and material.",
            "feasibility": "PASS",
            "inspection": "Verify critical drawing features after this operation.",
        })

    fail_count = sum(1 for item in checks if item["result"] == "FAIL")
    review_count = sum(1 for item in checks if item["result"] == "REVIEW")
    status = "ATTENTION" if fail_count else ("REVIEW" if review_count else "READY")

    return {
        "id": f"DFM-{uuid.uuid4().hex[:10].upper()}",
        "created_at": now(),
        "name": f"DFM - {drawing.drawing_no or payload.filename or 'Drawing'}",
        "file_hash": payload.file_hash,
        "filename": payload.filename,
        "drawing_no": drawing.drawing_no,
        "revision": drawing.revision,
        "description": drawing.description,
        "classification": classification,
        "document_type": str(intelligence.get("document_type") or ai_raw.get("document_type") or "Part Drawing"),
        "part_form": str(intelligence.get("part_form") or ai_raw.get("part_form") or "Unknown"),
        "classification_confidence": int(intelligence.get("classification_confidence") or ai_raw.get("classification_confidence") or 0),
        "status": status,
        "standards": DFM_STANDARD_REFERENCES,
        "checks": checks,
        "process_plan": process_plan,
        "notes": [
            "Automated first-pass DFM screening.",
            "Final feasibility remains subject to engineer/tooling/machine capability review.",
        ],
    }


def _bom_item(item_no: int, category: str, description: str, material: str, specification: str, dimensions: str, quantity: float, unit: str, weight_kg: float, unit_cost: float, source: str) -> dict:
    return {
        "item_no": item_no,
        "category": category,
        "description": description,
        "material": material,
        "specification": specification,
        "dimensions": dimensions,
        "quantity": quantity,
        "unit": unit,
        "weight_kg": round(max(0.0, weight_kg), 4),
        "unit_cost": round(max(0.0, unit_cost), 2),
        "total_cost": round(max(0.0, quantity) * max(0.0, unit_cost), 2),
        "source": source,
        "remarks": "",
    }


def _generate_bom(payload: EngineeringArtifactReq) -> dict:
    drawing = payload.drawing
    ai_raw = payload.ai_raw or {}
    items: list[dict] = []

    material_row = next(
        (row for row in payload.rows if row.category.upper() == "MATERIAL"),
        None,
    )

    material_meta = ai_raw.get("material") or {}
    if not isinstance(material_meta, dict):
        material_meta = {}

    assembly_parts = [
        item for item in (ai_raw.get("assembly_parts") or [])
        if isinstance(item, dict)
    ]

    # Assembly drawings are decomposed into their own BOM component rows.
    # Unknown dimensions stay blank; nothing is fabricated from another source.
    if assembly_parts:
        for index, part in enumerate(assembly_parts, 1):
            dims = []
            for key, label in (("length_mm", "L"), ("width_mm", "W"), ("height_mm", "H"), ("thickness_mm", "T")):
                value = part.get(key)
                if value not in (None, "", 0):
                    dims.append(f"{label} {value} mm")

            description = str(part.get("part_name") or part.get("description") or f"Assembly component {index}")
            qty = max(1, int(part.get("quantity") or 1))
            material = str(part.get("material") or "")
            drawing_ref = str(part.get("drawing_no") or "").strip()
            remarks = f"Drawing {drawing_ref}" if drawing_ref else "Assembly extraction"

            row = _bom_item(
                index,
                "Customer Supplied" if ai_raw.get("quotation_scope") in ("Welding only", "Customer-supplied components") else ("Standard Part" if standard_component(description) else "Manufactured Part"),
                description,
                material,
                "",
                " × ".join(dims),
                qty,
                "each",
                0,
                0,
                "Assembly drawing",
            )
            row["remarks"] = remarks
            items.append(row)

    if not assembly_parts and ai_raw.get("manufacturing_category") == "Standard Components":
        items.append(_bom_item(1, "Customer Supplied" if ai_raw.get("quotation_scope") in ("Welding only", "Customer-supplied components") else "Standard Part", drawing.description or drawing.drawing_no, drawing.material, str(material_meta.get("specification") or ""), "", max(1, drawing.quantity), "each", drawing.weight_kg, 0, "Classification — confirm specification and supplier rate"))

    if material_row and ai_raw.get("manufacturing_category") != "Standard Components" and ai_raw.get("quotation_scope") not in ("Welding only", "Customer-supplied components", "Customer-supplied raw material"):
        items.append(_bom_item(
            len(items) + 1,
            "Raw Material",
            "Assembly raw material allowance" if assembly_parts else drawing.description or "Manufactured part material",
            drawing.material,
            str(material_meta.get("specification") or material_meta.get("grade") or ""),
            material_row.drawingQty,
            material_row.costingQty,
            material_row.unit,
            material_row.costingQty if material_row.unit.casefold() == "kg" else drawing.weight_kg,
            material_row.rate,
            "Drawing + Rate Master",
        ))

    item_no = len(items) + 1

    for stud in ai_raw.get("studs") or []:
        if not isinstance(stud, dict):
            continue
        qty = _feature_number(stud, ("quantity", "qty")) or 1
        size = str(stud.get("size") or stud.get("thread") or stud.get("diameter") or "")
        items.append(_bom_item(
            item_no,
            "Standard Part",
            "Stud / Fastener",
            str(stud.get("material") or ""),
            str(stud.get("standard") or ""),
            size,
            qty,
            "each",
            0,
            0,
            "Drawing feature",
        ))
        item_no += 1

    for part in ai_raw.get("purchased_callouts") or []:
        if any(str(item.get("description", "")).casefold() == str(part.get("description", "")).casefold() and str(item.get("specification", "")).casefold() == str(part.get("specification", "")).casefold() for item in items):
            continue
        items.append(_bom_item(item_no, "Customer Supplied" if ai_raw.get("quotation_scope") in ("Welding only", "Customer-supplied components") else "Standard Part", part["description"], "", part["specification"], "", part["quantity"], "each", 0, 0, part["source"]))
        item_no += 1

    standard_part_pattern = re.compile(r"\b((?:M\d+(?:\.\d+)?)?\s*(?:bolt|nut|washer|screw|fastener|weld neck flange|slip-on flange|blind flange|elbow|tee|reducer|coupling|union|nipple|pipe cap|gasket|bearing|circlip|ball valve|gate valve))\b", re.IGNORECASE)
    found_standard: set[str] = set()

    for note in [str(note) for note in (ai_raw.get("notes") or drawing.notes or [])]:
        if re.search(r"\b(?:holes?|clearance|PCD|drill)\b", note, re.I):
            continue
        for match in standard_part_pattern.findall(note):
            clean = " ".join(match.split())
            key = clean.casefold()
            if not standard_component(note) or key in found_standard or any(re.search(r"\b" + re.escape(clean) + r"\b", str(item.get("description", "")), re.I) for item in items):
                continue
            found_standard.add(key)
            items.append(_bom_item(
                item_no,
                "Customer Supplied" if ai_raw.get("quotation_scope") in ("Welding only", "Customer-supplied components") else "Standard Part",
                clean.title(),
                "",
                "",
                "",
                1,
                "each",
                0,
                0,
                "Drawing note",
            ))
            item_no += 1

    if not items:
        items.append(_bom_item(
            1,
            "Customer Supplied" if ai_raw.get("quotation_scope") in ("Welding only", "Customer-supplied components", "Customer-supplied raw material") else "Manufactured Part",
            drawing.description or drawing.drawing_no or "Drawing item",
            drawing.material,
            "",
            "",
            max(1, drawing.quantity),
            "each",
            drawing.weight_kg,
            0,
            "Drawing",
        ))

    return {
        "id": f"BOM-{uuid.uuid4().hex[:10].upper()}",
        "created_at": now(),
        "name": f"BOM - {drawing.drawing_no or payload.filename or 'Drawing'}",
        "file_hash": payload.file_hash,
        "filename": payload.filename,
        "drawing_no": drawing.drawing_no,
        "revision": drawing.revision,
        "description": drawing.description,
        "status": "READY",
        "items": items,
        "notes": [
            "Generated from source-specific engineering extraction and current costing rows.",
            "Assembly components are kept as independent BOM rows when detected.",
            "Engineer-verify any quantity/material/cost that is not explicit in the released source.",
        ],
    }


def rates_list() -> list[dict]:
    rows = load("rates", default_rate_items())
    return rows if isinstance(rows, list) else default_rate_items()


def rate_by_id(rate_id: str | None) -> dict | None:
    if not rate_id:
        return None
    return next((r for r in rates_list() if r.get("id") == rate_id and r.get("active", True)), None)


def find_rate(category: str, name: str, grade: str = "") -> dict | None:
    candidates = [
        r
        for r in rates_list()
        if r.get("active", True)
        and r.get("category") == category
        and r.get("name", "").casefold() == name.casefold()
    ]
    if grade:
        exact = next(
            (r for r in candidates if r.get("grade", "").casefold() == grade.casefold()),
            None,
        )
        if exact:
            return exact
    return candidates[0] if candidates else None


def row_from_rate(
    row_id: str,
    category: str,
    item: str,
    drawing_qty: str,
    costing_qty: float,
    confidence: str,
    rate_id: str | None,
    fallback_unit: str,
    fallback_rate: float = 0,
    fallback_critical: int = 30,
    fallback_source: str = "Included / Manual",
) -> Row:
    saved = rate_by_id(rate_id)
    if saved:
        rate = float(saved.get("price", 0))
        unit = saved.get("unit", fallback_unit)
        critical = int(saved.get("critical_score", 50))
        source = "Rate Master"
    else:
        rate = fallback_rate
        unit = fallback_unit
        critical = fallback_critical
        source = fallback_source
    return Row(
        id=row_id,
        category=category,
        item=item,
        drawingQty=drawing_qty,
        costingQty=costing_qty,
        unit=unit,
        rate=rate,
        cost=costing_qty * rate,
        confidence=confidence,
        rateId=rate_id if saved else None,
        rateSource=source,
        criticalScore=critical,
    )


def calc(
    rows: list[Row],
    material_wastage_pct: float | None = None,
    overhead_pct: float | None = None,
    markup_pct: float | None = None,
    material_wastage_override: float | None = None,
    overhead_override: float | None = None,
    markup_override: float | None = None,
    selling_price_override: float | None = None,
) -> Summary:
    """
    Costing rules:
    - Material/process/labour values come from the cost rows / Rate Master.
    - Commercial PERCENTAGES come from Settings.
    - Commercial AMOUNTS may be manually overridden in the cost sheet.
    - Legacy explicit percentage inputs are accepted only for compatibility.
    """
    settings = load("settings", defaults_settings())

    waste_rate = find_rate("COMMERCIAL", "Material Wastage")
    overhead_rate = find_rate("COMMERCIAL", "Factory Overhead")
    markup_rate = find_rate("COMMERCIAL", "Profit / Markup")

    # Settings are the user-controlled source of truth for these percentages.
    default_waste = float(settings["material_wastage_pct"])
    default_overhead = float(settings["overhead_pct"])
    default_markup = float(settings["markup_pct"])

    # Backward-compatible API callers can still explicitly provide a percentage.
    waste_pct = (
        max(0.0, float(material_wastage_pct))
        if material_wastage_pct is not None
        else default_waste
    )
    overhead_pct_value = (
        max(0.0, float(overhead_pct))
        if overhead_pct is not None
        else default_overhead
    )
    markup_pct_value = (
        max(0.0, float(markup_pct))
        if markup_pct is not None
        else default_markup
    )

    direct = sum(
        max(0, r.costingQty) * max(0, r.rate)
        for r in rows
    )

    material_for_wastage = sum(
        max(0, r.costingQty) * max(0, r.rate)
        for r in rows
        if r.category.upper() == "MATERIAL"
        and r.id != "ai-material-stock"
    )

    automatic_wastage = material_for_wastage * waste_pct / 100
    wastage = (
        max(0.0, float(material_wastage_override))
        if material_wastage_override is not None
        else automatic_wastage
    )

    automatic_overhead = (direct + wastage) * overhead_pct_value / 100
    overhead = (
        max(0.0, float(overhead_override))
        if overhead_override is not None
        else automatic_overhead
    )

    manufacturing = direct + wastage + overhead

    automatic_markup = manufacturing * markup_pct_value / 100
    markup = (
        max(0.0, float(markup_override))
        if markup_override is not None
        else automatic_markup
    )

    selling_price = manufacturing + markup

    if selling_price_override is not None:
        selling_price = max(0.0, float(selling_price_override))

    return Summary(
        direct_cost=round(direct, 2),
        material_wastage=round(wastage, 2),
        overhead=round(overhead, 2),
        manufacturing_cost=round(manufacturing, 2),
        markup=round(markup, 2),
        selling_price=round(selling_price, 2),
        material_wastage_pct=round(waste_pct, 2),
        overhead_pct=round(overhead_pct_value, 2),
        markup_pct=round(markup_pct_value, 2),
        material_wastage_critical=int(
            waste_rate.get("critical_score", 50)
        ) if waste_rate else 50,
        overhead_critical=int(
            overhead_rate.get("critical_score", 50)
        ) if overhead_rate else 50,
        markup_critical=int(
            markup_rate.get("critical_score", 50)
        ) if markup_rate else 50,
    )


def clean_filename_description(filename: str) -> str:
    stem = Path(filename or "drawing").stem
    stem = re.sub(r"^\[?PID[#\s_-]*\d+\]?\s*", "", stem, flags=re.I)
    stem = re.sub(r"\s*-\s*R\d+(?:\.\d+)?(?:-\d{4}-\d{2}-\d{2})?\s*$", "", stem, flags=re.I)
    return re.sub(r"[_]+", " ", stem).strip() or "Engineering Drawing"


def extract_pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(content))
        chunks = []
        for page in reader.pages:
            try:
                chunks.append(page.extract_text() or "")
            except Exception:
                continue
        return "\n".join(chunks)
    except Exception:
        return ""


def extract_pdf_text_pymupdf(content: bytes) -> str:
    """Fast second text-layer reader for CAD-generated PDFs.

    PyPDF and PyMuPDF decode embedded CAD fonts differently. Combining both
    materially improves title-block and dimension extraction without OCR/API
    cost and keeps the approved fast path.
    """
    try:
        doc = fitz.open(stream=content, filetype="pdf")
        try:
            chunks = []
            for page in doc:
                try:
                    chunks.append(page.get_text("text") or "")
                except Exception:
                    continue
            return "\n".join(chunks)
        finally:
            doc.close()
    except Exception:
        return ""


def _merge_text_sources(*values: str) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for value in values:
        for line in str(value or "").splitlines():
            clean = " ".join(line.split()).strip()
            key = clean.casefold()
            if clean and key not in seen:
                seen.add(key)
                lines.append(clean)
    return "\n".join(lines)


def _extract_pdf_text_parallel(content: bytes) -> tuple[str, dict[str, float]]:
    """Run the two independent PDF text engines concurrently.

    PyPDF and PyMuPDF often expose different CAD text because of embedded-font
    mappings. Running them together improves coverage without serial latency.
    """
    started = perf_counter()
    timings: dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="pdf-extract") as pool:
        pypdf_future = pool.submit(extract_pdf_text, content)
        mupdf_future = pool.submit(extract_pdf_text_pymupdf, content)
        pypdf_text = pypdf_future.result() or ""
        mupdf_text = mupdf_future.result() or ""
    timings["pdf_text_ms"] = round((perf_counter() - started) * 1000, 1)
    return _merge_text_sources(pypdf_text, mupdf_text), timings


def _extract_pdf_native_callout_text(content: bytes) -> str:
    """Recover split engineering callouts from approved native PDF regions.

    The existing product-region partition is the authority for what belongs to
    the manufactured part. This helper only rejoins neighbouring fragments in
    those already-approved regions (for example ``LENGTH`` in one cell and
    ``188 mm`` in the next). It therefore improves CAD-PDF extraction without
    reintroducing title-block, revision-table or note-box numbers.
    """
    try:
        from app.extraction.product_regions import native_regions, partition
        product, _metadata, _excluded = partition(native_regions(content))
    except Exception:
        return ""

    pages: dict[int, list[dict]] = {}
    for row in product:
        if not isinstance(row, dict) or not row.get("text") or len(row.get("box", [])) != 4:
            continue
        pages.setdefault(int(row.get("page", 0)), []).append(row)

    recovered: list[str] = []
    for rows in pages.values():
        rows.sort(key=lambda r: (((float(r["box"][1]) + float(r["box"][3])) / 2), float(r["box"][0])))
        grouped: list[list[dict]] = []
        centers: list[float] = []
        for row in rows:
            x0, y0, x1, y1 = (float(v) for v in row["box"])
            center = (y0 + y1) / 2
            height = max(.003, y1 - y0)
            best = None
            best_delta = 1e9
            for index, existing_center in enumerate(centers):
                delta = abs(center - existing_center)
                if delta <= max(.005, height * .65) and delta < best_delta:
                    best = index
                    best_delta = delta
            if best is None:
                grouped.append([row])
                centers.append(center)
            else:
                grouped[best].append(row)
                centers[best] = (centers[best] * (len(grouped[best]) - 1) + center) / len(grouped[best])

        for group in grouped:
            group.sort(key=lambda r: float(r["box"][0]))
            line = " ".join(" ".join(str(r.get("text") or "").split()) for r in group).strip()
            line = " ".join(line.split()).strip()
            if not line or len(line) > 260:
                continue
            # A bare R2.01/R3 etc. is overwhelmingly a revision identifier,
            # not a radius. Keep real radius callouts such as "R 2.0 mm".
            if re.fullmatch(r"R\d+(?:[.,]\d+)?", line, re.I):
                continue
            strong_geometry = bool(re.search(
                r"\b(?:overall(?:\s+size)?|length|len|width|wid|height|thickness|thk|thick|"
                r"od|id|pcd|bcd|pitch\s+circle|diameter|dia|radius|slot|holes?|thru|through|"
                r"thread|tap|counterbore|countersink|chamfer|bend|weld|surface\s+finish|roughness|ra)\b",
                line, re.I
            ))
            numeric_callout = bool(re.search(
                r"(?:[Ø⌀∅]\s*\d|(?:^|\s)R\s*\d|\bM\d+(?:[.,]\d+)?(?:\s*[X×x]\s*\d+(?:[.,]\d+)?)?|"
                r"\d+\s*[X×]\s*[Ø⌀∅]|\d+(?:[.,]\d+)?\s*(?:mm|cm|m|inches|inch|in|ft|[\"']))",
                line, re.I
            ))
            if strong_geometry or numeric_callout:
                recovered.append(line)

    return _merge_text_sources("\n".join(recovered))


def first_match(patterns: list[str], text: str, flags=re.I | re.M):
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match
    return None


def detect_material(text: str, filename: str):
    """Detect common manufacturing material grades without guessing.

    The normalized value is intentionally conservative: a grade is returned only
    when an explicit drawing/file callout is present.
    """
    hay = f"{filename}\n{text}"

    ss = first_match(
        [
            r"\bAISI\s*(201|202|304L?|316L?|321|430)\b",
            r"\bSUS\s*(201|202|304L?|316L?|321|430)\b",
            r"\b(201|202|304L?|316L?|321|430)\s*(?:SS|STAINLESS(?:\s+STEEL)?)\b",
            r"\bSS\s*[-_/ ]?\s*(201|202|304L?|316L?|321|430)\b",
            r"\bEN\s*1\.(4301|4307|4401|4404)\b",
        ],
        hay,
    )
    if ss:
        grade = ss.group(1).upper()
        en_map = {"4301": "304", "4307": "304L", "4401": "316", "4404": "316L"}
        grade = en_map.get(grade, grade)
        rate = find_rate("MATERIAL", "Stainless Steel", f"AISI {grade}")
        return f"AISI {grade} Stainless Steel", (rate or {}).get("id")

    # ASTM A240 is frequently printed next to stainless grades.
    astm_ss = first_match([r"\bASTM\s*A240[^\n\r]{0,40}?\b(304L?|316L?|321|430)\b"], hay)
    if astm_ss:
        grade = astm_ss.group(1).upper()
        rate = find_rate("MATERIAL", "Stainless Steel", f"AISI {grade}")
        return f"AISI {grade} Stainless Steel", (rate or {}).get("id")

    ms = first_match([
        r"\bIS\s*2062[^\n\r]{0,30}?\b(E250|E350)\b",
        r"\b(E250|E350)\b",
        r"\b(S275(?:JR)?|S355(?:JR|J2|J0)?)\b",
    ], hay)
    if ms:
        grade = ms.group(1).upper()
        lookup_grade = f"IS 2062 {grade}" if grade.startswith("E") else grade
        rate = find_rate("MATERIAL", "Mild Steel", lookup_grade)
        return f"Mild Steel {lookup_grade}", (rate or {}).get("id")

    if re.search(r"\b(?:MILD\s*STEEL|CARBON\s*STEEL|\bMS\b)\b", hay, re.I):
        return "Mild Steel", None

    al = first_match([
        r"\b(?:AL(?:UMINIUM|UMINUM)?\s*)?(5052(?:-H32)?|6061(?:-T6)?|6082(?:-T6)?)\b",
        r"\b(5052(?:-H32)?|6061(?:-T6)?|6082(?:-T6)?)\s*(?:AL|ALUMINIUM|ALUMINUM)\b",
    ], hay)
    if al:
        grade = al.group(1).upper()
        grade_lookup = {
            "5052": "5052-H32", "5052-H32": "5052-H32",
            "6061": "6061-T6", "6061-T6": "6061-T6",
            "6082": "6082-T6", "6082-T6": "6082-T6",
        }.get(grade, grade)
        rate = find_rate("MATERIAL", "Aluminium", grade_lookup)
        return f"Aluminium {grade_lookup}", (rate or {}).get("id")

    if re.search(r"\bC110(?:00)?\b|\bCOPPER\b", hay, re.I):
        return "Copper", None
    if re.search(r"\bBRASS\b|\bC360(?:00)?\b", hay, re.I):
        return "Brass", None

    return "Not detected", None

def parse_float_match(match, group=1, default=0.0) -> float:
    if not match:
        return default
    try:
        return float(match.group(group).replace(",", "."))
    except Exception:
        return default


def analyze_dxf_geometry(content: bytes, filename: str):
    import ezdxf
    from ezdxf import bbox, units
    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as h:
        h.write(content); temp_name=h.name
    try:
        doc=ezdxf.readfile(temp_name); msp=doc.modelspace()
        texts=[]; counts={}; measured=[]
        unit_scale=1.0
        try:
            if doc.units: unit_scale=units.conversion_factor(doc.units,units.MM)
        except (ValueError,TypeError): pass
        for e in msp:
            if dxf_administrative(e): continue
            t=e.dxftype(); counts[t]=counts.get(t,0)+1
            if t=="TEXT" and not administrative(str(e.dxf.text or "")): texts.append(str(e.dxf.text or ""))
            elif t=="MTEXT":
                try:
                    text=str(e.plain_text() or "")
                    if not administrative(text): texts.append(text)
                except Exception:pass
            elif t=="DIMENSION":
                try:
                    kind=int(e.dxf.dimtype)&7
                    if kind in (0,1,3,4):
                        measurement=float(e.get_measurement())*unit_scale
                        label={3:'Diameter',4:'Radius'}.get(kind,'Linear dimension')
                        if measurement>0:
                            measured.append({'label':label,'value_mm':round(measurement,6),'source_handle':e.dxf.handle,'confidence':95})
                except Exception:pass
            elif t in ('CIRCLE','ARC'):
                radius=positive(e.dxf.radius)*unit_scale
                if radius>0:
                    measured.append({'label':'Circle diameter' if t=='CIRCLE' else 'Arc radius','value_mm':round(radius*(2 if t=='CIRCLE' else 1),6),'source_handle':e.dxf.handle,'confidence':95})
        try:
            profile=[e for e in msp if not dxf_administrative(e) and e.dxftype() in {'LINE','ARC','CIRCLE','ELLIPSE','LWPOLYLINE','POLYLINE','SPLINE','3DFACE','SOLID','INSERT'}]
            s=bbox.extents(profile,fast=True).size; x,y,z=float(s.x)*unit_scale,float(s.y)*unit_scale,float(s.z)*unit_scale
        except Exception:x=y=z=0.0
        material,_=detect_material("\n".join(texts),filename)
        ai_raw={
          "drawing_no":Path(filename).stem[:120],"revision":"","description":clean_filename_description(filename),"drawing_type":"mixed","assembly_parts":[],
          "material":{"family":material if material!="Not detected" else "","grade":"","specification":""},"thickness_mm":None,"weight_kg":None,"product_quantity":1,
          "dimensions":[{"label":label,"value_mm":val,"tolerance":"","quantity":1,"confidence":95} for label,val in (("Overall X",x),("Overall Y",y),("Overall Z",z)) if val>0]+measured[:100],
          "holes":[],"threads":[],"chamfers":[],"bends":[],"studs":[],"welds":[],"surface_finish":[],
          "manufacturing_processes":[{"process":"Laser Cutting","reason":"DXF profile geometry detected; verify final process.","confidence":70}],
          "notes":[f"DXF entities: {counts}",f"Overall profile extents: {x:g} × {y:g} × {z:g} mm"]+([] if doc.units else ["DXF drawing units are unspecified; values assume millimetres. Confirm units."]),
          "confidence":{"drawing_no":80,"material":50 if material!="Not detected" else 0,"dimensions":95 if (x>0 or y>0 or z>0) else 0,"processes":70},
          "missing_or_uncertain":["Confirm material grade, thickness, tolerances and final manufacturing route."]
        }
        recover_printed_thickness(ai_raw,"\n".join(texts))
        normalize_thickness(ai_raw)
        drawing=ai_result_to_drawing(ai_raw); rows=ai_result_to_rows(ai_raw,drawing)
        return ai_raw,drawing,rows,list(ai_raw["missing_or_uncertain"])
    finally:
        try:Path(temp_name).unlink(missing_ok=True)
        except Exception:pass


def _extract_printed_weight_kg(text: str) -> float:
    """Extract explicit title-block WEIGHT/MASS/WT values only; never infer mass."""
    source = re.sub(r"[\t ]+", " ", text or "")
    label = r"(?:NET\s+WEIGHT|UNIT\s+WEIGHT|WEIGHT|MASS|WT\.?)"
    unit = r"(?:KG|KGS|KILOGRAMS?|G|GRAMS?|LB|LBS|POUNDS?)"
    number = r"(?:\d+(?:[.,]\d+)?)"

    # Covers common title-block layouts, including:
    # WEIGHT: 7.67 kg, WEIGHT (kg) 7.67, WT KG 7.67, 7.67 KG WEIGHT.
    patterns = [
        rf"\b{label}\s*(?:\(\s*(?P<unit1>{unit})\s*\))?\s*[:=\-]?\s*(?P<value1>{number})\s*(?P<unit2>{unit})?\b",
        rf"\b{label}\s*[:=\-]?\s*(?P<unit3>{unit})\s*(?P<value2>{number})\b",
        rf"\b(?P<value3>{number})\s*(?P<unit4>{unit})\s*{label}\b",
    ]

    for pattern in patterns:
        match = re.search(pattern, source, re.I)
        if not match:
            continue
        groups = match.groupdict()
        raw_value = groups.get("value1") or groups.get("value2") or groups.get("value3")
        raw_unit = groups.get("unit1") or groups.get("unit2") or groups.get("unit3") or groups.get("unit4") or "KG"
        try:
            value = float(str(raw_value).replace(",", "."))
        except (TypeError, ValueError):
            continue
        normalized_unit = str(raw_unit).upper().rstrip("S")
        if normalized_unit in {"G", "GRAM"}:
            value /= 1000.0
        elif normalized_unit in {"LB", "POUND"}:
            value *= 0.45359237
        if 0 < value < 1_000_000:
            return value
    return 0.0

def _ai_has_explicit_weight_evidence(ai_raw: dict | None) -> bool:
    """Only trust AI weight as printed when the model supplied explicit visual evidence."""
    if not isinstance(ai_raw, dict):
        return False
    for row in ai_raw.get("evidence") or []:
        if not isinstance(row, dict):
            continue
        field = str(row.get("field") or "").lower()
        basis = str(row.get("basis") or "").lower()
        value = str(row.get("value") or "").lower()
        text = f"{field} {basis} {value}"
        if any(token in text for token in ("weight", "mass", "unit weight", "net weight", " wt ")):
            try:
                confidence = int(row.get("confidence") or 0)
            except Exception:
                confidence = 0
            if confidence >= 60 and any(unit in text for unit in ("kg", "kgs", "gram", " lb", "lbs", "pound")):
                return True
    return False


def _mark_drawing_stated_weight(ai_raw: dict | None, *, require_evidence: bool = False) -> dict | None:
    """Tag a true printed drawing weight; never promote a geometry/model estimate."""
    if not isinstance(ai_raw, dict):
        return ai_raw
    if require_evidence and not _ai_has_explicit_weight_evidence(ai_raw):
        # The model may have produced a numeric weight without proving it was
        # printed. Do not let that number outrank deterministic geometry later.
        ai_raw.pop("drawing_stated_weight_kg", None)
        ai_raw.pop("weight_source", None)
        ai_raw["weight_kg"] = None
        return ai_raw
    try:
        value = float(ai_raw.get("drawing_stated_weight_kg") or ai_raw.get("weight_kg") or 0)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0:
        ai_raw["drawing_stated_weight_kg"] = value
        ai_raw["weight_kg"] = value
        ai_raw["weight_source"] = "drawing_stated"
    return ai_raw



_LOCAL_OCR_ENGINE = None
_LOCAL_OCR_ERROR = ""


def _local_ocr_enabled() -> bool:
    return os.getenv("LOCAL_OCR_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}


def _local_ocr_runtime_available() -> bool:
    return bool(ocr_configuration()["available"])


def _ocr_unavailable_warning() -> str:
    reason = ocr_configuration()["reason"]
    if reason == "disabled_by_environment":
        return "Detailed drawing reader disabled. Set LOCAL_OCR_ENABLED=true in the Render backend, then rebuild and redeploy."
    if reason == "insufficient_memory_for_ocr":
        return "The backend has insufficient container memory for local ONNX OCR. Native drawing PDF text was analyzed; for optical dimensions use at least 1 GB Render RAM."
    return "Detailed drawing reader dependencies missing. Install requirements-render.txt on the backend and redeploy."


def _get_local_ocr_engine():
    """Lazy-load the free local OCR engine used by FastAPI.

    RapidOCR runs fully on the backend using ONNX Runtime. No cloud API key,
    quota, or external AI service is required.
    """
    global _LOCAL_OCR_ENGINE, _LOCAL_OCR_ERROR
    if not _local_ocr_runtime_available():
        _LOCAL_OCR_ERROR = _ocr_unavailable_warning()
        return None
    if _LOCAL_OCR_ENGINE is not None:
        return _LOCAL_OCR_ENGINE
    try:
        from rapidocr import RapidOCR
        _LOCAL_OCR_ENGINE = RapidOCR()
        _LOCAL_OCR_ERROR = ""
        return _LOCAL_OCR_ENGINE
    except Exception as exc:
        _LOCAL_OCR_ERROR = str(exc)
        return None


def _ocr_pil_image(image) -> tuple[str, float]:
    engine = _get_local_ocr_engine()
    if engine is None:
        return "", 0.0
    try:
        import numpy as np
        rgb = image.convert("RGB")
        result = engine(np.asarray(rgb))
    except Exception:
        return "", 0.0

    lines: list[str] = []
    scores: list[float] = []

    # RapidOCR 3.x exposes txts/scores on RapidOCROutput. Keep a small
    # compatibility path for older output shapes so upgrades remain safe.
    if hasattr(result, "txts"):
        texts = list(getattr(result, "txts", None) or [])
        raw_scores = list(getattr(result, "scores", None) or [])
        for index, value in enumerate(texts):
            text = str(value or "").strip()
            try:
                score = float(raw_scores[index]) if index < len(raw_scores) else 0.0
            except Exception:
                score = 0.0
            if text and score >= 0.35:
                lines.append(text)
                scores.append(score)
    else:
        legacy = result[0] if isinstance(result, tuple) and result else result
        for item in legacy or []:
            try:
                text = str(item[1] or "").strip()
                score = float(item[2] or 0)
            except Exception:
                continue
            if text and score >= 0.35:
                lines.append(text)
                scores.append(score)

    return "\n".join(lines), (sum(scores) / len(scores) if scores else 0.0)


def _extract_local_ocr_text(content: bytes, filename: str, *, text_hint: str = "", title_only: bool = False) -> tuple[str, list[str]]:
    """Read all applicable pages at high resolution with source coordinates."""
    import shutil
    if not _local_ocr_runtime_available():
        return "", [_ocr_unavailable_warning()]
    engine = None if shutil.which("tesseract") else _get_local_ocr_engine()
    if not shutil.which("tesseract") and engine is None:
        return "", ["Detailed drawing reader initialization failed; check Render model/runtime logs and /api/ocr/health."]
    try:
        regions, warnings = read_detail(content, filename, engine)
        return geometry_text(content, filename, regions), warnings
    except Exception as exc:
        return "", [f"Detailed drawing reader failed ({type(exc).__name__}); verify the source drawing."]


def extract_drawing_fields(content: bytes, filename: str, supplemental_text: str = "", primary_text: str | None = None):
    suffix = Path(filename or "").suffix.lower()
    warnings: list[str] = []
    raw_text = ""

    if suffix == ".pdf":
        raw_text = primary_text if primary_text is not None else extract_pdf_text(content)
        source = "pdf_parser"
        if supplemental_text.strip():
            raw_text = f"{raw_text}\n{supplemental_text}".strip()
            source = "pdf_parser_local_ocr"
        if len(raw_text.strip()) < 20:
            warnings.append(
                "PDF text could not be read reliably; local OCR will be attempted by FastAPI."
            )
    else:
        if supplemental_text.strip():
            raw_text = supplemental_text
            source = "local_ocr"
        else:
            source = "file_specific_blank"
            warnings.append(
                f"{suffix or 'This file type'} could not be read by the local parser. "
                "The app intentionally does not reuse another drawing's data."
            )

    hay = f"{filename}\n{raw_text}"
    drawing_match = first_match(
        [
            r"\bPID\s*[#:\-]?\s*(\d{3,})\b",
            r"\[PID#(\d+)\]",
            r"\bDRAWING\s*(?:NO\.?|NUMBER)?\s*[:#\-]?\s*([A-Z0-9._/-]{3,})",
        ],
        hay,
    )
    drawing_no = drawing_match.group(1).strip() if drawing_match else ""
    if not drawing_no:
        file_pid = re.search(r"PID[#\s_-]*(\d+)", filename or "", re.I)
        drawing_no = file_pid.group(1) if file_pid else Path(filename or "drawing").stem[:60]

    rev_match = first_match(
        [
            r"\bREV(?:ISION)?\s*[:#\-]?\s*(R?\d+(?:\.\d+)?)\b",
            r"\b(R\d+(?:\.\d+)?)\b",
        ],
        hay,
    )
    revision = rev_match.group(1).upper() if rev_match else ""

    material, material_rate_id = detect_material(raw_text, filename)

    thickness_match = first_match(
        [
            r"\bTHICKNESS\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(?:THK|THICK)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bT\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*MM\s*(?:THK|THICK)\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:THK|THICK)\b",
            r"\b(?:PLATE|SHEET)\s*(?:THK|THICKNESS)?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*T\b",
        ],
        hay,
    )
    thickness = parse_float_match(thickness_match)
    if thickness <= 0:
        # Many released drawing filenames/titles encode plate stock as
        # "... Flange/Plate ... x 3" without the word THK. Restrict this
        # inference to thin/plate-like part names and a realistic thickness
        # range so unrelated dimensions are not promoted to thickness.
        title_thickness = first_match(
            [
                r"\b(?:FLANGE|PLATE|BRACKET|COVER|PANEL|SHEET|STRUT)\b[^\n\r]{0,120}?\b[X×]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
                r"\b(?:FLANGE|PLATE|BRACKET|COVER|PANEL|SHEET|STRUT)\b[^\n\r]{0,120}?[-/]\s*(\d+(?:[.,]\d+)?)\s*MM\b",
            ],
            hay,
        )
        inferred = parse_float_match(title_thickness)
        if 0 < inferred <= 100:
            thickness = inferred

    # Explicit drawing/title-block weight has priority over every geometric estimate.
    # Accept common engineering labels and normalize g/lb to kg.
    weight = _extract_printed_weight_kg(hay)

    qty_match = first_match(
        [
            r"\bQTY(?:\.|UANTITY)?\s*[:=]?\s*(\d+)\b",
            r"\bQUANTITY\s*[:=]?\s*(\d+)\b",
        ],
        hay,
    )
    qty = int(qty_match.group(1)) if qty_match else 1

    description = clean_filename_description(filename)
    desc_match = first_match(
        [
            r"\bDESCRIPTION\s*[:=]\s*([^\n\r]{3,100})",
            r"\bTITLE\s*[:=]\s*([^\n\r]{3,100})",
        ],
        raw_text,
    )
    if desc_match and not cloud_providers.is_view_label(desc_match.group(1)):
        description = desc_match.group(1).strip()

    notes = []
    note_rules = [
        (r"FULLY\s*WELD(?:ED|ING)", "Fully welded fabrication"),
        (r"GRIND(?:ING)?\s*(?:AND|&)?\s*FLUSH", "Grind and flush welded edges"),
        (r"DEBURR", "Deburr all sharp edges"),
        (r"\bTIG\b", "TIG welding specified"),
        (r"\bMIG\b", "MIG welding specified"),
        (r"\bPASSIVAT", "Passivation specified"),
        (r"\bPOLISH", "Polishing specified"),
        (r"\bPOWDER\s*COAT", "Powder coating specified"),
    ]
    for pattern, label in note_rules:
        if re.search(pattern, hay, re.I):
            notes.append(label)

    hole_match = first_match(
        [
            r"(?:Ø|DIA(?:METER)?\.?)\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?[^\n\r]{0,40}?\b(\d+)\s*(?:PLS|PLACES|NOS?)\b",
            r"\b(\d+)\s*(?:PLS|PLACES)\b[^\n\r]{0,40}?(?:Ø|DIA)",
        ],
        hay,
    )
    hole_count = 0
    hole_dia = 0.0
    if hole_match:
        try:
            if hole_match.lastindex and hole_match.lastindex >= 2:
                hole_dia = float(hole_match.group(1).replace(",", "."))
                hole_count = int(hole_match.group(2))
            else:
                hole_count = int(hole_match.group(1))
        except Exception:
            pass
    if hole_count:
        notes.append(
            f"Detected hole pattern: {hole_count} place(s)"
            + (f", Ø{hole_dia:g} mm" if hole_dia else "")
        )

    stud_match = first_match(
        [
            r"\b(\d+)\s*[X×]\s*[^\n\r]{0,30}?\bM(\d+)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*MM\b",
            r"\b(\d+)\s*(?:STUDS?|PLS)[^\n\r]{0,30}?\bM(\d+)\b",
        ],
        hay,
    )
    stud_count = int(stud_match.group(1)) if stud_match else 0
    if stud_count:
        notes.append(f"Detected studs: {stud_count}")

    drawing = Drawing(
        drawing_no=drawing_no,
        revision=revision,
        description=description,
        material=material,
        thickness_mm=thickness,
        weight_kg=weight,
        quantity=max(1, qty),
        notes=notes,
    )

    rows: list[Row] = []

    if material != "Not detected":
        material_item = material.replace(" Stainless Steel", " SS")
        if weight > 0:
            rows.append(
                row_from_rate(
                    "mat",
                    "MATERIAL",
                    material_item,
                    f"{weight:g} kg net",
                    weight,
                    "Exact",
                    material_rate_id,
                    "kg",
                    fallback_critical=95,
                    fallback_source="Material detected; rate not found",
                )
            )
        else:
            rows.append(
                row_from_rate(
                    "mat",
                    "MATERIAL",
                    material_item,
                    "Weight not detected",
                    0,
                    "Estimated",
                    material_rate_id,
                    "kg",
                    fallback_critical=100,
                    fallback_source="Weight needs review",
                )
            )

    upper = hay.upper()

    if "LASER" in upper:
        rows.append(row_from_rate("laser", "PROCESS", "Laser Cutting", "Detected", 1, "Estimated", "PROC-LASER", "job"))

    if re.search(r"\bBEND(?:ING)?\b|\bPRESS\s*BRAKE\b|\bFORM(?:ING)?\b", upper):
        rows.append(row_from_rate("bend", "PROCESS", "Press Brake Forming", "Detected", 1, "Estimated", "PROC-BEND", "job"))

    if hole_count:
        drill_rate = rate_by_id("PROC-DRILL")
        rows.append(
            row_from_rate(
                "holes",
                "PROCESS",
                f"Drilling / holes" + (f" Ø{hole_dia:g} mm" if hole_dia else ""),
                f"{hole_count} holes",
                hole_count,
                "Exact",
                "PROC-DRILL" if drill_rate else None,
                "hole",
                0,
                60,
                "Hole count detected; verify manufacturing method",
            )
        )

    if "TIG" in upper:
        rows.append(row_from_rate("weld", "PROCESS", "TIG Welding", "Weld length not detected", 0, "Estimated", "PROC-TIG", "m", fallback_critical=100))
    elif "MIG" in upper:
        rows.append(row_from_rate("weld", "PROCESS", "MIG Welding", "Weld length not detected", 0, "Estimated", "PROC-MIG", "m", fallback_critical=100))
    elif "WELD" in upper:
        rows.append(
            row_from_rate(
                "weld",
                "PROCESS",
                "Welding — type/length review required",
                "Welding detected",
                0,
                "Estimated",
                None,
                "m",
                0,
                100,
                "Needs weld type + length",
            )
        )

    if stud_count:
        rows.append(row_from_rate("stud", "PROCESS", "Stud Welding", f"{stud_count} studs", stud_count, "Exact", "PROC-STUD", "stud"))

    if re.search(r"GRIND", upper):
        rows.append(row_from_rate("grind", "PROCESS", "Grinding & Flush", "Detected", 1, "Exact", "PROC-GRIND", "job"))

    if re.search(r"DEBURR", upper):
        rows.append(row_from_rate("deburr", "PROCESS", "Deburring", "Detected", 1, "Exact", "PROC-DEBURR", "job"))

    if re.search(r"POLISH", upper):
        rows.append(row_from_rate("polish", "PROCESS", "Polishing", "Area not detected", 0, "Estimated", "PROC-POLISH", "m2"))

    if re.search(r"PASSIVAT", upper):
        rows.append(row_from_rate("passivation", "PROCESS", "Passivation", "Detected", 1, "Estimated", "PROC-PASS", "job"))

    if re.search(r"POWDER\s*COAT", upper):
        rows.append(row_from_rate("coat", "PROCESS", "Powder Coating", "Area not detected", 0, "Estimated", "PROC-COAT", "m2"))

    # Labour is deliberately conservative: only add when a related process is detected.
    if any(r.category == "PROCESS" for r in rows):
        rows.append(row_from_rate("fab", "LABOUR", "Fabricator", "Estimated", 1, "Assumed", "LAB-FAB", "hr"))

    if any("TIG" in r.item for r in rows):
        rows.append(row_from_rate("tig-labour", "LABOUR", "TIG Welder", "Estimated", 1, "Assumed", "LAB-TIG", "hr"))
    elif any("MIG" in r.item for r in rows):
        rows.append(row_from_rate("mig-labour", "LABOUR", "MIG Welder", "Estimated", 1, "Assumed", "LAB-MIG", "hr"))

    if any(("Grinding" in r.item or "Deburring" in r.item or "Polishing" in r.item) for r in rows):
        rows.append(row_from_rate("finish-labour", "LABOUR", "Finishing Operator", "Estimated", 0.5, "Assumed", "LAB-FINISH", "hr"))

    if not raw_text.strip() and suffix == ".pdf":
        source = "pdf_text_unreadable"

    if not rows:
        warnings.append(
            "No reliable costing rows were detected. This is intentional: the system will not copy a previous drawing's values."
        )

    return drawing, rows, source, warnings, raw_text[:1500]




def _extract_named_linear_mm(text: str, labels: tuple[str, ...]) -> float:
    """Read a named engineering dimension from local PDF/OCR text."""
    source = str(text or "")
    label_expr = "|".join(re.escape(label) for label in labels)
    patterns = [
        rf"\b(?:{label_expr})\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(?:Ø|⌀|DIA(?:METER)?\.?\s*)?(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
        rf"\b(?:Ø|⌀|DIA(?:METER)?\.?)\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:{label_expr})\b",
    ]
    match = first_match(patterns, source)
    value = parse_float_match(match)
    return value if 0 < value < 1_000_000 else 0.0


def _derive_local_geometry_weight(ai_raw: dict, drawing: Drawing, text: str) -> tuple[float, str, int]:
    """Calculate a conservative local weight from extracted geometry.

    Printed weight always wins.  This function is used only when the drawing
    does not state a mass.  It intentionally supports geometries that can be
    calculated deterministically from common engineering drawing data.
    """
    if drawing.weight_kg > 0:
        return float(drawing.weight_kg), "drawing_stated", 95

    try:
        thickness = float(ai_raw.get("thickness_mm") or drawing.thickness_mm or 0)
    except (TypeError, ValueError):
        thickness = 0.0
    if thickness <= 0:
        return 0.0, "", 0

    material_key = _internal_material_key(ai_raw, drawing)
    material_known = any(key in material_key for key in _INTERNAL_DENSITY_KG_PER_MM3)
    if not material_known:
        return 0.0, "", 0
    density = _internal_density(ai_raw, drawing)

    description = _norm(f"{drawing.description} {' '.join(str(x) for x in (ai_raw.get('notes') or []))}")

    if is_round_tube(ai_raw):
        od, inner = pipe_dimensions(ai_raw)
        length = developed_tube_length(ai_raw)
        if od > inner > 0 and length > 0 and abs((od-inner)/2-thickness)<=max(.01,thickness*.01):
            return round(math.pi*(od**2-inner**2)/4*length*density,4), 'geometry_tube: verified-role diameters and developed length', 65
        return 0.0, '', 0

    # Flange / washer / ring / adaptor: annular-cylinder calculation when OD
    # and ID/bore can be read by name. Hole subtraction is applied when known.
    if any(token in description for token in ("FLANGE", "RING", "WASHER", "ADAPTOR", "ADAPTER")):
        od = _extract_named_linear_mm(text, ("OD", "O.D", "OUTER DIA", "OUTER DIAMETER"))
        bore = _extract_named_linear_mm(text, ("ID", "I.D", "INNER DIA", "INNER DIAMETER", "BORE"))

        diameters: list[float] = []
        for dim in ai_raw.get("dimensions") or []:
            if not isinstance(dim, dict):
                continue
            if "DIAM" not in _norm(str(dim.get("label") or "")):
                continue
            try:
                value = float(dim.get("value_mm") or 0)
            except (TypeError, ValueError):
                continue
            if value > 0:
                diameters.append(value)
        diameters = sorted(set(round(v, 4) for v in diameters), reverse=True)
        if od <= 0 and diameters and not ai_raw.get("product_region_policy"):
            od = diameters[0]

        # Only infer the bore from diameter ordering when the part is explicitly
        # ring/flange-like and there is a clear large secondary diameter. Avoid
        # using small bolt-hole diameters as a bore.
        if bore <= 0 and od > 0 and not ai_raw.get("product_region_policy"):
            plausible = [d for d in diameters[1:] if od * 0.20 <= d <= od * 0.80]
            if plausible:
                bore = plausible[-1] if len(plausible) > 1 else plausible[0]

        if od > 0:
            outer_volume = math.pi * (od / 2.0) ** 2 * thickness
            inner_volume = math.pi * (bore / 2.0) ** 2 * thickness if 0 < bore < od else 0.0
            volume = max(0.0, outer_volume - inner_volume)
            for hole in ai_raw.get("holes") or []:
                if not isinstance(hole, dict):
                    continue
                try:
                    dia = float(hole.get("diameter_mm") or 0)
                    count = max(0, int(hole.get("quantity") or 0))
                except (TypeError, ValueError):
                    continue
                if dia > 0 and count > 0 and dia < od * 0.30:
                    volume -= math.pi * (dia / 2.0) ** 2 * thickness * count
            volume = max(0.0, volume)
            # Geometry-derived weight is always PER PIECE. Product quantity is
            # applied later by the costing engine exactly once.
            weight = volume * density
            if weight > 0:
                basis = f"geometry_flange:OD{od:g}"
                if bore > 0:
                    basis += f"/ID{bore:g}"
                basis += f"xT{thickness:g}mm"
                return round(weight, 4), basis, 76 if bore > 0 else 64


    # Flat sheet / plate / bracket: use the two overall envelope dimensions.
    size = _internal_part_length_width(ai_raw, drawing)
    if size and _is_sheet_based_part(ai_raw, drawing):
        length, width = size
        net = length * width * thickness * density
        if net > 0:
            return round(net, 4), f"geometry_plate:{length:g}x{width:g}x{thickness:g}mm", 88

    # Mandatory L × W × T fallback requested for drawings where a more exact
    # part-volume model is unavailable. The dimensions must already have been
    # extracted from drawing text/OCR; no standard size or guessed dimension is
    # introduced here. This gives a deterministic bounding-box mass per piece.
    size = _internal_part_length_width(ai_raw, drawing)
    if size:
        length, width = size
        net = length * width * thickness * density
        if net > 0:
            return round(net, 4), f"geometry_lwt:{length:g}x{width:g}x{thickness:g}mm", 74

    return 0.0, "", 0

def _quick_mandatory_measurements(text: str, drawing: Drawing | None = None) -> dict[str, float]:
    """Quickly determine which mandatory L/W/T values are already visible.

    This is intentionally conservative and is used only to decide whether OCR
    recovery is required. It never writes guessed values into the drawing.
    """
    hay = str(text or "")
    values: dict[str, float] = {}
    patterns = {
        "length_mm": [
            r"\b(?:OVERALL\s+LENGTH|TOTAL\s+LENGTH|LENGTH|LEN|OAL)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bL\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:LONG|LENGTH)\b",
        ],
        "width_mm": [
            r"\b(?:OVERALL\s+WIDTH|TOTAL\s+WIDTH|WIDTH|WID)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bW\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:WIDE|WIDTH)\b",
        ],
        "thickness_mm": [
            r"\b(?:THICKNESS|THK|THICK)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bT\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:THK|THICK)\b",
            r"\bPL(?:ATE)?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
        ],
    }
    for key, options in patterns.items():
        match = first_match(options, hay)
        value = parse_float_match(match)
        if value > 0:
            values[key] = value

    stock = first_match([
        r"\b(?:SIZE|STOCK|BLANK|PLATE|SHEET|OVERALL\s+SIZE)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
    ], hay)
    if stock and stock.lastindex and stock.lastindex >= 3:
        context = hay[stock.start(): min(len(hay), stock.end() + 28)].upper()
        if not any(token in context for token in ("CHAMFER", "CHMF")):
            try:
                l = float(stock.group(1).replace(",", "."))
                w = float(stock.group(2).replace(",", "."))
                t = float(stock.group(3).replace(",", "."))
            except Exception:
                l = w = t = 0.0
            if l > 0 and w > 0 and 0 < t <= 500:
                values.setdefault("length_mm", l)
                values.setdefault("width_mm", w)
                values.setdefault("thickness_mm", t)

    if drawing is not None and float(getattr(drawing, "thickness_mm", 0) or 0) > 0:
        values.setdefault("thickness_mm", float(drawing.thickness_mm))
    return values


def _mandatory_measurements_complete(values: dict[str, float]) -> bool:
    return all(float(values.get(key) or 0) > 0 for key in ("length_mm", "width_mm", "thickness_mm"))


def _resolve_overall_axes_from_dimensions(
    dimensions: list[dict],
    named_values: dict[str, float],
    conflicting_fields: set[str],
    source_text: str,
) -> tuple[float | None, float | None, list[str]]:
    """Resolve overall X/Y only from explicit extracted callouts.

    This is a conservative fallback for drawings that do not literally print
    ``LENGTH`` / ``WIDTH`` labels.  It never scans arbitrary numbers: only
    structured dimension rows already accepted by the engineering parser are
    considered.  Rotational flange/ring parts may use a single explicit outer
    diameter as both X and Y envelope.
    """
    notes: list[str] = []
    length = None if "Length" in conflicting_fields else (
        named_values.get("Length")
        or next((float(d.get("value_mm") or 0) for d in dimensions if d.get("label") == "Length" and float(d.get("value_mm") or 0) > 0), None)
    )
    width = None if "Width" in conflicting_fields else (
        named_values.get("Width")
        or next((float(d.get("value_mm") or 0) for d in dimensions if d.get("label") == "Width" and float(d.get("value_mm") or 0) > 0), None)
    )

    upper = str(source_text or "").upper()
    rotational = bool(re.search(r"\b(?:FLANGE|RING|WASHER)\b", upper))

    # A flange/ring drawing often prints only an outer diameter, not LENGTH /
    # WIDTH.  A single-part OD is an exact planar envelope for this form.
    if rotational and (length is None or width is None):
        diameter_candidates: list[float] = []
        for dim in dimensions:
            if not isinstance(dim, dict):
                continue
            label = _norm(str(dim.get("label") or ""))
            callout = str(dim.get("callout") or "")
            try:
                value = float(dim.get("value_mm") or 0)
                qty = int(dim.get("quantity") or 1)
                confidence = int(dim.get("confidence") or 0)
            except (TypeError, ValueError):
                continue
            if value <= 0 or qty != 1 or confidence < 75:
                continue
            if label not in {"DIAMETER", "OUTERDIAMETER", "OD"} and not re.search(r"(?:Ø|⌀|DIA(?:METER)?\.?|\bOD\b)", callout, re.I):
                continue
            if re.search(r"\b(?:HOLE|THRU|THROUGH|PCD|BCD|PITCH|CBORE|COUNTERBORE|CSK|COUNTERSINK)\b", callout, re.I):
                continue
            diameter_candidates.append(value)
        if diameter_candidates:
            od = max(diameter_candidates)
            if length is None:
                length = od
            if width is None:
                width = od
            notes.append(f"Overall X/Y derived from explicit flange outer diameter Ø{od:g} mm; engineer confirmation recommended.")

    # Native CAD PDFs often provide unlabelled dimensions whose orientation is
    # still explicit in the vector drawing. Use the largest supported horizontal
    # and vertical callouts as provisional overall axes. These remain reviewable
    # and never override explicitly named Length/Width values.
    if length is None or width is None:
        horizontal=[]; vertical=[]
        for dim in dimensions:
            if not isinstance(dim, dict): continue
            label=str(dim.get("label") or "")
            try:
                value=float(dim.get("value_mm") or 0); confidence=int(dim.get("confidence") or 0); qty=int(dim.get("quantity") or 1)
            except (TypeError,ValueError): continue
            if value <= 0 or confidence < 85 or qty != 1: continue
            if label == "Horizontal Dimension": horizontal.append(value)
            elif label == "Vertical Dimension": vertical.append(value)
        if length is None and horizontal:
            length=max(horizontal); notes.append(f"Overall length provisionally mapped from the largest supported horizontal PDF dimension ({length:g} mm); confirm before release.")
        if width is None and vertical:
            width=max(vertical); notes.append(f"Overall width provisionally mapped from the largest supported vertical PDF dimension ({width:g} mm); confirm before release.")

    # For ordinary prismatic drawings, two strong generic linear callouts can
    # provide the envelope when the title block omits LENGTH/WIDTH labels.  Do
    # not use feature dimensions, low-confidence OCR, or duplicated values.
    if length is None or width is None:
        candidates: list[float] = []
        for dim in dimensions:
            if not isinstance(dim, dict) or str(dim.get("label") or "") != "Linear Dimension":
                continue
            try:
                value = float(dim.get("value_mm") or 0)
                qty = int(dim.get("quantity") or 1)
                confidence = int(dim.get("confidence") or 0)
            except (TypeError, ValueError):
                continue
            callout = str(dim.get("callout") or "")
            if value <= 0 or qty != 1 or confidence < 85:
                continue
            if re.search(r"\b(?:HOLE|THRU|THREAD|CHAMFER|CHMF|RADIUS|R\s*\d|PCD|BCD|PITCH|SLOT|DEPTH|DEEP)\b", callout, re.I):
                continue
            candidates.append(value)
        unique = sorted({round(v, 6) for v in candidates}, reverse=True)
        if length is None and width is None and len(unique) >= 2:
            length, width = unique[0], unique[1]
            notes.append(
                f"Overall length/width derived from the two largest high-confidence linear callouts ({length:g} × {width:g} mm); confirm orientation before release."
            )
        elif length is None and unique:
            length = unique[0]
            notes.append(f"Overall length derived from a high-confidence linear callout ({length:g} mm); confirm before release.")
        elif width is None:
            remaining = [v for v in unique if length is None or abs(v - float(length)) > 1e-6]
            if remaining:
                width = remaining[0]
                notes.append(f"Overall width derived from a high-confidence linear callout ({width:g} mm); confirm before release.")

    return length, width, notes


def _local_fastapi_engineering_extract(content: bytes, filename: str, include_ocr: bool = True, external_regions=None) -> tuple[dict, Drawing, list[Row], list[str], str]:
    """Free/local engineering extraction used by FastAPI.

    No cloud AI is called here. Vector/text PDFs are parsed with PyPDF/PyMuPDF
    and deterministic engineering regex/rules. Image-only/scanned files return
    a review warning rather than silently calling a paid provider.
    """
    suffix = Path(filename or "").suffix.lower()
    extraction_started = perf_counter()
    stage_timings: dict[str, float] = {}
    if suffix == ".pdf":
        vector_text, pdf_timings = _extract_pdf_text_parallel(content)
        stage_timings.update(pdf_timings)
        native_callout_text = _extract_pdf_native_callout_text(content)
        stage_timings["native_callout_rows"] = len(native_callout_text.splitlines())
    else:
        vector_text = ""
        native_callout_text = ""

    ocr_text = ""
    ocr_warnings: list[str] = []
    if include_ocr:
        ocr_started = perf_counter()
        ocr_text, ocr_warnings = _extract_local_ocr_text(content, filename, text_hint=vector_text)
        stage_timings["ocr_ms"] = round((perf_counter() - ocr_started) * 1000, 1)
    positioned_regions = [*(cached_regions(content) if include_ocr else []), *(external_regions or [])]
    raw_text, metadata_text, full_text, excluded_count = source_text(content, filename, positioned_regions)
    # No filename or title-block values in dimensional regex input. Keep
    # document identifiers and separately stated material/weight as metadata.
    combined = _merge_text_sources(raw_text, metadata_text, native_callout_text)
    drawing, base_rows, _source, warnings, text_preview = extract_drawing_fields(
        content, "drawing" + suffix, supplemental_text=raw_text if suffix != ".pdf" else "", primary_text=raw_text if suffix == ".pdf" else None
    )
    title_match = re.search(r"(?:^|\n)\s*(?:TITLE|DESCRIPTION)\s*[:=]\s*([^\n]{3,160})", full_text, re.I)
    if title_match and not cloud_providers.is_view_label(title_match.group(1)):
        drawing.description = title_match.group(1).strip()
    elif drawing.description == clean_filename_description("drawing" + suffix) or cloud_providers.is_view_label(drawing.description):
        drawing.description = clean_filename_description(filename)
    # A source PDF's explicit title-block identifier always wins. Filename
    # identifiers are lower-confidence fallbacks only, never drawing geometry.
    filename_stem = Path(filename).stem
    pid_from_filename = re.search(r"\bPID\s*#\s*(\d{3,})", filename_stem, re.I)
    drawing.drawing_no = (f"PID#{pid_from_filename.group(1)}" if pid_from_filename else filename_stem[:60])
    drawing.thickness_mm = 0
    drawing.weight_kg = _extract_printed_weight_kg(combined)
    # Prevent an ordinary linear dimension of 6061/5052/etc. from becoming
    # an alloy. Bare numeric alloy/steel grades need the material field label.
    material_lines = [line for line in combined.splitlines() if re.search(
        r"\b(?:material|matl|grade|AISI|SUS|SS|STAINLESS|MILD\s+STEEL|CARBON\s+STEEL|IS\s*2062|ASTM|EN\s*1\.|AL(?:UMINIUM|UMINUM)?|COPPER|BRASS|BRONZE|CAST\s+IRON|S275|S355|E250|E350)\b"
        r"|\b(?:201|202|304L?|316L?|321|430)\s*(?:SS|STAINLESS)\b", line, re.I
    )]
    drawing.material, _ = detect_material("\n".join(material_lines), "")
    material_from_filename = False
    material_from_secondary_text = False
    if drawing.material == "Not detected" and vector_text.strip():
        # PyPDF may recover literal title-block labels that the positioned PDF
        # extractor cannot decode. Only use it for material, not dimensions.
        secondary_material, _ = detect_material(vector_text, "")
        if secondary_material != "Not detected":
            drawing.material = secondary_material
            material_from_secondary_text = True
    if drawing.material == "Not detected":
        # The uploaded filename may explicitly say "316SS", but that is a
        # suggestion requiring engineer review, not verified PDF evidence.
        filename_material, _ = detect_material("", filename_stem)
        if filename_material != "Not detected":
            drawing.material = filename_material
            material_from_filename = True
    doc_match = first_match([r"\bDRAWING\s*(?:NO\.?|NUMBER)\s*[:#\-]?\s*([A-Z0-9._/-]{3,})", r"\bPID\s*[#:\-]?\s*(\d{3,})\b"], full_text)
    if not doc_match and vector_text.strip():
        doc_match = first_match([r"\bDRAWING\s*(?:NO\.?|NUMBER)\s*[:#\-]?\s*([A-Z0-9._/-]{3,})", r"\bPID\s*[#:\-]?\s*(\d{3,})\b"], vector_text)
    if doc_match:
        drawing.drawing_no = doc_match.group(1)
    elif pid_from_filename:
        warnings.append("Drawing identifier derived from filename; confirm against the source title block.")
    rev_match = first_match([r"\bREV(?:ISION)?\s*[:#\-]?\s*([A-Z0-9][A-Z0-9.\-]*)\b"], full_text)
    if not rev_match and vector_text.strip():
        rev_match = first_match([r"\bREV(?:ISION)?\s*[:#\-]?\s*([A-Z0-9][A-Z0-9.\-]*)\b"], vector_text)
    if rev_match:
        drawing.revision = rev_match.group(1)
    else:
        rev_filename = re.search(r"(?:^|[-_\s])(?P<rev>R\d+(?:\.\d+)?)(?:[-_\s]*20\d{2}[-_]\d{2}[-_]\d{2})?$", filename_stem, re.I)
        drawing.revision = rev_filename.group('rev').upper() if rev_filename else ""
        if rev_filename:
            warnings.append("Revision derived from filename; confirm against the source title block.")
    if material_from_filename:
        warnings.append("Material inferred from filename only; confirm the actual grade on the source drawing before costing.")
    elif material_from_secondary_text:
        warnings.append("Material recovered from secondary PDF text; verify the title-block grade.")
    warnings = [*ocr_warnings, *warnings]
    # Native positioned rows recover split CAD callouts (for example
    # ``LENGTH | 188 mm``) without requiring OCR. Product-region text remains
    # first so the existing anti-title-block safeguards still have priority.
    hay = normalize_length_units(_merge_text_sources(raw_text, native_callout_text))
    upper = hay.upper()

    dimensions: list[dict] = []
    seen_dims: set[tuple[str, float]] = set()

    def add_dim(label: str, value: float, confidence: int = 82, quantity: int = 1, callout: str = "", tolerance: str = "") -> None:
        if not (0 < value < 1_000_000):
            return
        key = (label.casefold(), round(float(value), 4))
        if key in seen_dims:
            existing = next((row for row in dimensions if row['label'].casefold()==key[0] and round(row['value_mm'],4)==key[1]), None)
            if existing is not None:
                if tolerance and existing.get('tolerance') and existing['tolerance'] != tolerance:
                    dimensions.append({**existing, 'tolerance': tolerance, 'callout': callout})
                elif tolerance: existing['tolerance'] = tolerance
                if quantity > existing.get('quantity',1): existing['quantity'] = quantity; existing['callout'] = callout or existing['callout']
            return
        seen_dims.add(key)
        dimensions.append({
            "label": label,
            "value_mm": round(float(value), 4),
            "original_value": round(float(value), 4),
            "original_unit": "mm",
            "callout": callout or f"{value:g} mm",
            "tolerance": tolerance,
            "quantity": max(1, int(quantity or 1)),
            "confidence": confidence,
        })

    # Diameter callouts are high-value deterministic features on mechanical drawings.
    dia_patterns = [
        r"(?P<qty>\d+)\s*[X×]\s*(?:Ø|⌀|DIA(?:METER)?\.?)\s*(?P<value>\d+(?:[.,]\d+)?)",
        r"(?:Ø|⌀|DIA(?:METER)?\.?)\s*(?P<value>\d+(?:[.,]\d+)?)\s*(?:MM)?(?:[^\n\r]{0,28}?)(?P<qty>\d+)\s*(?:PLS|PLACES|NOS?|HOLES?)",
        r"(?:Ø|⌀|DIA(?:METER)?\.?)\s*(?P<value>\d+(?:[.,]\d+)?)",
    ]
    for pattern in dia_patterns:
        for match in re.finditer(pattern, hay, re.I):
            try:
                value = float(match.group("value").replace(",", "."))
            except Exception:
                continue
            try:
                qty = int(match.groupdict().get("qty") or 1)
            except Exception:
                qty = 1
            add_dim("Diameter", value, 90, qty, match.group(0)[:120])
            if len(dimensions) >= 40:
                break
        if len(dimensions) >= 40:
            break

    # Common overall/title-block dimensions (L x W x T) where explicitly printed.
    for match in re.finditer(
        r"\b(?:OVERALL(?:\s+SIZE)?|SIZE|STOCK(?:\s+SIZE)?|BLANK|PLATE|SHEET)\s*[:=\-]?\s*(?P<a>\d+(?:[.,]\d+)?)\s*[X×]\s*(?P<b>\d+(?:[.,]\d+)?)(?:\s*[X×]\s*(?P<c>\d+(?:[.,]\d+)?))?\s*(?:MM)?\b",
        hay,
        re.I,
    ):
        nearby = hay[match.start(): min(len(hay), match.end() + 24)].upper()
        # Do not reinterpret chamfer notation (for example 2 x 3 x 45 CHAMFER)
        # as L x W x T stock dimensions.
        if any(token in nearby for token in ("CHAMFER", "CHMF", " C X ")):
            continue
        values = []
        for key in ("a", "b", "c"):
            raw = match.groupdict().get(key)
            if raw:
                try: values.append(float(raw.replace(",", ".")))
                except Exception: pass
        labels = ["Length", "Width", "Thickness"] if len(values) == 3 else ["Length", "Width"]
        for label, value in zip(labels, values):
            add_dim(label, value, 72, 1, match.group(0)[:120])
        if drawing.thickness_mm <= 0 and len(values) == 3 and 0 < values[2] <= 200:
            drawing.thickness_mm = values[2]
        if len(dimensions) >= 50:
            break

    # Mandatory overall size recovery for costing. Prefer explicitly named
    # LENGTH / WIDTH / THICKNESS callouts and place them in the structured
    # dimensions table so Review, Cost Sheet and Quotation all see the same
    # editable engineering basis. This never invents a number: every value
    # must come from the PDF/OCR text.
    named_dimension_patterns = {
        "Length": [
            r"\b(?:OVERALL\s+LENGTH|TOTAL\s+LENGTH|LENGTH|LEN|OAL)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bL\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:LONG|LENGTH)\b",
        ],
        "Width": [
            r"\b(?:OVERALL\s+WIDTH|TOTAL\s+WIDTH|WIDTH|WID)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bW\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:WIDE|WIDTH)\b",
        ],
        "Height": [
            r"\b(?:OVERALL\s+HEIGHT|TOTAL\s+HEIGHT|HEIGHT)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bH\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
        ],
        "Thickness": [
            r"\b(?:THICKNESS|THK|THICK)\b\s*(?:\(\s*MM\s*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\bT\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
            r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:THK|THICK)\b",
        ],
    }
    named_values: dict[str, float] = {}
    conflicting_fields: set[str] = set()
    for label, patterns in named_dimension_patterns.items():
        matches={}; overall_matches={}
        for pattern in patterns:
            for match in re.finditer(pattern.replace(r"\s*",r"[^\S\r\n]*"), hay, re.I):
                line=hay[hay.rfind("\n",0,match.start())+1:hay.find("\n",match.end()) if "\n" in hay[match.end():] else len(hay)]
                explicit_overall=bool(re.search(r"\b(?:OVERALL|TOTAL|OAL)\b",match.group(0),re.I))
                if not explicit_overall and re.search(r"\b(?:slot|hole|thread|chamfer|weld|bend|pitch|counterbore|countersink|pocket|groove)\b",line,re.I):
                    # These are local features, not overall axes. Explicit
                    # wall/material thickness on its own remains eligible.
                    if label!="Thickness" or not re.search(r"\b(?:wall|sheet|plate|material)\s+(?:thk|thickness)\b",line,re.I): continue
                value=parse_float_match(match)
                if value>0:
                    matches.setdefault(round(value,7),match.group(0))
                    if explicit_overall: overall_matches.setdefault(round(value,7),match.group(0))
        if overall_matches: matches=overall_matches
        if len(matches)==1:
            value,callout=next(iter(matches.items()))
            named_values[label] = value
            add_dim(label, value, 96, 1, callout[:120])
        elif len(matches)>1:
            conflicting_fields.add(label)
            for value,callout in matches.items(): add_dim(label+" (Review)", value,55,1,callout[:120])

    if named_values.get("Thickness", 0) > 0:
        drawing.thickness_mm = named_values["Thickness"]

    # Stock/blank notation is a strong L × W × T source. Re-run a strict
    # version here so all three values become explicit structured dimensions
    # even when the earlier generic pass encountered other callouts first.
    stock_match = first_match([
        r"\b(?:SIZE|STOCK|BLANK|PLATE|SHEET|OVERALL\s+SIZE)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
        r"\b(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:LONG|LENGTH)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:WIDE|WIDTH)\s*[X×]\s*(\d+(?:[.,]\d+)?)\s*(?:MM)?\s*(?:THK|THICK)\b",
    ], hay)
    if stock_match and stock_match.lastindex and stock_match.lastindex >= 3:
        try:
            stock_l = float(stock_match.group(1).replace(",", "."))
            stock_w = float(stock_match.group(2).replace(",", "."))
            stock_t = float(stock_match.group(3).replace(",", "."))
        except Exception:
            stock_l = stock_w = stock_t = 0.0
        context = hay[stock_match.start(): min(len(hay), stock_match.end() + 28)].upper()
        if not any(token in context for token in ("CHAMFER", "CHMF")) and stock_l > 0 and stock_w > 0 and 0 < stock_t <= 500:
            add_dim("Length", stock_l, 94, 1, stock_match.group(0)[:120])
            add_dim("Width", stock_w, 94, 1, stock_match.group(0)[:120])
            add_dim("Thickness", stock_t, 94, 1, stock_match.group(0)[:120])
            if drawing.thickness_mm <= 0:
                drawing.thickness_mm = stock_t

    # Explicit linear/radius/angular dimensions with tolerances. These are
    # deliberately stricter than a generic number scan to avoid treating title
    # block dates, drawing numbers or quantities as engineering dimensions.
    tolerance_patterns = [
        r"(?P<value>\d+(?:[.,]\d+)?)\s*(?P<tol>±\s*\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
        r"(?P<value>\d+(?:[.,]\d+)?)\s*(?P<tol>\+\s*\d+(?:[.,]\d+)?\s*/\s*-\s*\d+(?:[.,]\d+)?)\s*(?:MM)?\b",
        r"(?P<value>\d+(?:[.,]\d+)?)\s*(?P<tol>[A-HJ-NP-Z]\d{1,2})\b",
    ]
    for pattern in tolerance_patterns:
        for match in re.finditer(pattern, hay, re.I):
            try:
                value = float(match.group("value").replace(",", "."))
            except Exception:
                continue
            line=hay[hay.rfind("\n",0,match.start())+1:hay.find("\n",match.end()) if "\n" in hay[match.end():] else len(hay)]
            # Preserve tolerance on its named measurement instead of creating a second numerical row.
            named = next((d for d in dimensions if d['label'] in ('Length','Width','Height','Thickness') and d['value_mm']==value and d.get('callout','') in line), None)
            label = named['label'] if named else 'Linear Dimension'
            add_dim(label, value, 92, 1, match.group(0)[:120], re.sub(r"\s+", "", match.group("tol")))
            if len(dimensions) >= 70:
                break

    for match in re.finditer(r"\bR\s*(?P<value>\d+(?:[.,]\d+)?)\s*(?:MM)?\b", hay, re.I):
        context = hay[max(0, match.start() - 12):match.end()].upper()
        if re.search(r"REV(?:ISION)?\s*[:#\-]?\s*$", context[: max(0, len(context) - len(match.group(0)))], re.I):
            continue
        try: value = float(match.group("value").replace(",", "."))
        except Exception: continue
        add_dim("Radius", value, 88, 1, match.group(0)[:120])
        if len(dimensions) >= 75: break

    # Unlabelled real dimensional callouts remain generic linear dimensions;
    # never infer L/W/H from magnitude, page orientation or a revision cell.
    for line in hay.splitlines():
        match=re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*mm\s*",line,re.I)
        if match: add_dim("Linear Dimension",parse_float_match(match),90,1,line.strip())
    if suffix == ".pdf":
        vector_values: set[float] = set()
        try:
            for value,callout in vector_dimension_callouts(content):
                vector_values.add(round(float(value), 6))
                add_dim("Linear Dimension",value,90,1,callout)
        except Exception as exc:
            warnings.append(f"Vector dimension-line analysis could not complete ({type(exc).__name__}); review unlabelled callouts.")
        # Some CAD exporters draw arrowheads as filled paths rather than short
        # line segments. In that case vector_dimension_callouts cannot prove the
        # baseline, although the native PDF text still exposes the dimension
        # value in the product view. Recover only standalone product-region
        # numeric tokens and keep them generic/reviewable.
        try:
            oriented = native_oriented_dimension_callouts(content)
            oriented_keys = set()
            for item in oriented:
                value=float(item.get("value_mm") or 0); callout=str(item.get("callout") or "")
                orientation=str(item.get("orientation") or "")
                label = "Diameter" if item.get("diameter") else ("Horizontal Dimension" if orientation == "horizontal" else "Vertical Dimension" if orientation == "vertical" else "Linear Dimension")
                add_dim(label, value, int(item.get("confidence") or 88), 1, callout)
                oriented_keys.add((round(value,6),callout))
            for value, callout in native_standalone_dimension_callouts(content):
                if (round(float(value),6),str(callout)) in oriented_keys: continue
                confidence = 88 if round(float(value), 6) in vector_values else 82
                add_dim("Linear Dimension", value, confidence, 1, callout)
        except Exception as exc:
            warnings.append(f"Native standalone dimension recovery could not complete ({type(exc).__name__}); review unlabelled callouts.")

    dimensions = clean_dimensions(dimensions)
    holes: list[dict] = []
    seen_holes: set[tuple[float, int, str]] = set()
    for dim in dimensions:
        if dim.get("label") == "Diameter" and int(dim.get("quantity") or 1) > 1:
            callout = str(dim.get("callout", ""))
            hole_type = "Counterbore" if re.search(r"C'BORE|CBORE|COUNTERBORE", callout, re.I) else ("Countersink" if re.search(r"C'SINK|CSK|COUNTERSINK", callout, re.I) else "Hole")
            key = (float(dim["value_mm"]), int(dim["quantity"]), hole_type)
            if key not in seen_holes:
                seen_holes.add(key)
                holes.append({
                    "diameter_mm": dim["value_mm"],
                    "quantity": dim["quantity"],
                    "type": hole_type,
                    "through": bool(re.search(r"THRU|THROUGH", callout, re.I)),
                    "depth_mm": None,
                    "callout": callout,
                    "confidence": dim.get("confidence", 85),
                })

    # Explicit drilling/slot/counterbore patterns that may not be captured by diameter parsing.
    for match in re.finditer(r"(?:(?P<qty>\d+)\s*[X×]\s*)?(?P<callout>(?:Ø|⌀|DIA(?:METER)?\.?)\s*(?P<dia>\d+(?:[.,]\d+)?)[^\n\r]{0,45}?(?:THRU|THROUGH|DEEP|C'BORE|CBORE|COUNTERBORE|CSK|COUNTERSINK|HOLE|SLOT))", hay, re.I):
        try:
            dia=float(match.group('dia').replace(',', '.')); qty=int(match.group('qty') or 1)
        except Exception:
            continue
        callout=match.group('callout')[:140]
        hole_type = "Counterbore" if re.search(r"C'BORE|CBORE|COUNTERBORE", callout, re.I) else ("Countersink" if re.search(r"CSK|COUNTERSINK", callout, re.I) else ("Slot" if re.search(r"SLOT", callout, re.I) else "Hole"))
        depth_match=re.search(r"(?:DEPTH|DEEP)\s*(\d+(?:[.,]\d+)?)", callout, re.I)
        key=(dia,qty,hole_type)
        if key in seen_holes: continue
        seen_holes.add(key)
        holes.append({"diameter_mm":dia,"quantity":qty,"type":hole_type,"through":bool(re.search(r"THRU|THROUGH",callout,re.I)),"depth_mm":float(depth_match.group(1).replace(',','.')) if depth_match else None,"callout":callout,"confidence":90})

    # Slots often omit the DIA symbol and therefore need a dedicated parser.
    for match in re.finditer(
        r"(?:(?P<qty>\d+)\s*[X×]\s*)?(?:SLOT\s*)?(?P<w>\d+(?:[.,]\d+)?)\s*[X×]\s*(?P<l>\d+(?:[.,]\d+)?)\s*(?:MM)?\s*SLOTS?\b|"
        r"(?:(?P<qty2>\d+)\s*[X×]\s*)?SLOTS?\s*(?P<w2>\d+(?:[.,]\d+)?)\s*[X×]\s*(?P<l2>\d+(?:[.,]\d+)?)",
        hay, re.I
    ):
        try:
            width = float((match.group("w") or match.group("w2")).replace(",", "."))
            length = float((match.group("l") or match.group("l2")).replace(",", "."))
            qty = int(match.group("qty") or match.group("qty2") or 1)
        except Exception:
            continue
        holes.append({
            "diameter_mm": width, "slot_width_mm": width, "slot_length_mm": length,
            "quantity": qty, "type": "Slot", "through": True, "depth_mm": None,
            "callout": match.group(0)[:140], "confidence": 90
        })

    threads: list[dict] = []
    seen_threads: set[str] = set()
    thread_patterns = [
        r"(?:(?P<qty>\d+)\s*[X×]\s*)?\b(?P<thread>M\d+(?:[.,]\d+)?(?:\s*[X×x]\s*\d+(?:[.,]\d+)?)?)\b(?P<tail>[^\n\r]{0,35})",
        r"(?:(?P<qty>\d+)\s*[X×]\s*)?\b(?P<thread>\d+(?:/\d+)?-\d+\s*(?:UNC|UNF|UNEF))\b(?P<tail>[^\n\r]{0,35})",
        r"(?:(?P<qty>\d+)\s*[X×]\s*)?\b(?P<thread>G\s*\d+(?:/\d+)?)\b(?P<tail>[^\n\r]{0,35})",
    ]
    for pattern in thread_patterns:
        for match in re.finditer(pattern, hay, re.I):
            designation = re.sub(r"\s+", "", match.group("thread").upper()).replace(",", ".")
            tail = str(match.groupdict().get("tail") or "")
            if re.search(r"\b(?:STUD|FASTENER)\b", tail, re.I):
                continue
            key = f"{designation}:{match.groupdict().get('qty') or 1}:{'THRU' if re.search(r'THRU|THROUGH', tail, re.I) else ''}"
            if key in seen_threads:
                continue
            seen_threads.add(key)
            depth_match = re.search(r"(?:DEPTH|DEEP)\s*(\d+(?:[.,]\d+)?)", tail, re.I)
            threads.append({
                "designation": designation,
                "quantity": int(match.groupdict().get("qty") or 1),
                "through": bool(re.search(r"THRU|THROUGH", tail, re.I)),
                "depth_mm": float(depth_match.group(1).replace(',', '.')) if depth_match else None,
                "callout": (match.group(0) or "")[:140],
                "confidence": 90,
            })
            if len(threads) >= 30:
                break
        if len(threads) >= 30:
            break

    chamfers: list[dict] = []
    for match in re.finditer(r"(?:(?P<qty>\d+)\s*[X×]\s*)?(?P<size>\d+(?:[.,]\d+)?)\s*[X×]\s*(?P<angle>30|45|60)\s*°?\s*(?:CHAMFER|CHMF|C\s*[X×])?", hay, re.I):
        chamfers.append({"size_mm": float(match.group('size').replace(',','.')), "angle_deg": float(match.group('angle')), "quantity": int(match.group('qty') or 1), "confidence": 84})
        if len(chamfers)>=20: break

    bends: list[dict] = []
    seen_bends=set()
    for match in re.finditer(r"(?:(?P<qty>\d+)\s*[X×]\s*)?(?:BEND|FORM|FOLD)[^\n\r]{0,35}?(?P<angle>\d{1,3}(?:[.,]\d+)?)\s*°[^\n\r]{0,25}", hay, re.I):
        angle=float(match.group('angle').replace(',','.')); qty=int(match.group('qty') or 1); key=(angle,qty)
        if key in seen_bends: continue
        seen_bends.add(key); bends.append({"angle_deg":angle,"quantity":qty,"callout":match.group(0)[:120],"confidence":90})
    for match in re.finditer(r"(?P<angle>\d{1,3}(?:[.,]\d+)?)\s*°[^\n\r]{0,25}?(?:BEND|FOLD)", hay, re.I):
        angle=float(match.group('angle').replace(',','.')); key=(angle,1)
        if key not in seen_bends: seen_bends.add(key); bends.append({"angle_deg":angle,"quantity":1,"callout":match.group(0)[:120],"confidence":86})

    # Attach bend radius where the callout explicitly provides it.
    for bend in bends:
        callout = str(bend.get("callout") or "")
        radius_match = re.search(r"(?:R|RADIUS)\s*(\d+(?:[.,]\d+)?)", callout, re.I)
        if radius_match:
            bend["radius_mm"] = float(radius_match.group(1).replace(",", "."))

    studs: list[dict] = []
    seen_studs: set[tuple[str, float, int]] = set()
    for match in re.finditer(
        r"(?:(?P<qty>\d+)\s*[X×]\s*)?(?P<size>M\d+(?:[.,]\d+)?)\s*[X×]\s*(?P<length>\d+(?:[.,]\d+)?)\s*(?:MM)?[^\n\r]{0,20}?(?:STUD|FASTENER)",
        hay, re.I
    ):
        try:
            size = match.group("size").upper().replace(",", ".")
            length = float(match.group("length").replace(",", "."))
            qty = int(match.group("qty") or 1)
        except Exception:
            continue
        key = (size, length, qty)
        if key in seen_studs: continue
        seen_studs.add(key)
        studs.append({"size": size, "length_mm": length, "quantity": qty, "material": "", "callout": match.group(0)[:140], "confidence": 88})

    welds: list[dict] = []
    for match in re.finditer(r"(?:(?P<size>\d+(?:[.,]\d+)?)\s*(?:MM)?\s*)?(?P<kind>FILLET|BUTT|TIG|MIG)?\s*WELD(?:ING)?(?:[^\n\r]{0,30}?(?P<length>\d+(?:[.,]\d+)?)\s*(?:MM))?", hay, re.I):
        if not match.group(0).strip(): continue
        welds.append({"type": (match.group('kind') or 'Weld').title(), "size_mm": float(match.group('size').replace(',','.')) if match.group('size') else None, "length_mm": float(match.group('length').replace(',','.')) if match.group('length') else None, "location":"", "quantity":1, "callout":match.group(0)[:120], "confidence":82})
        if len(welds)>=20: break

    surface_finish: list[dict] = []
    for match in re.finditer(r"\bRA\s*(\d+(?:[.,]\d+)?)\s*(?:µM|UM|MICRON)?", hay, re.I):
        surface_finish.append({"type": "Ra", "value": match.group(1).replace(",", "."), "unit": "µm", "confidence": 90})
        if len(surface_finish) >= 10:
            break

    processes: list[dict] = []
    def add_process(name: str, reason: str, confidence: int) -> None:
        if any(str(item.get("process") or "").casefold() == name.casefold() for item in processes):
            return
        processes.append({"process": name, "reason": reason, "confidence": confidence})

    keyword_processes = [
        (r"\bCNC\b|\bMILL(?:ING)?\b", "CNC Milling", "CNC/milling callout detected", 92),
        (r"\bTURN(?:ING)?\b|\bLATHE\b", "CNC Turning", "Turning/lathe callout detected", 92),
        (r"\bLASER\b", "Laser Cutting", "Laser cutting callout detected", 94),
        (r"\bPRESS\s*BRAKE\b|\bBEND(?:ING)?\b", "Press Brake Forming", "Bending/forming callout detected", 90),
        (r"\bDRILL(?:ING)?\b", "Drilling", "Drilling callout detected", 90),
        (r"\bTIG\b", "TIG Welding", "TIG callout detected", 95),
        (r"\bMIG\b", "MIG Welding", "MIG callout detected", 95),
        (r"\bWELD(?:ING|ED)?\b", "Welding", "Weld callout detected", 82),
        (r"\bGRIND(?:ING)?\b", "Grinding", "Grinding callout detected", 90),
        (r"\bPOLISH(?:ING)?\b", "Polishing", "Polishing callout detected", 90),
        (r"\bPASSIVAT(?:E|ED|ION)?\b", "Passivation", "Passivation callout detected", 90),
    ]
    for pattern, name, reason, confidence in keyword_processes:
        if re.search(pattern, upper, re.I):
            add_process(name, reason, confidence)

    if any(str(item.get("process") or "") in {"TIG Welding", "MIG Welding"} for item in processes):
        processes = [item for item in processes if str(item.get("process") or "") != "Welding"]

    # Conservative form-based inference when the title/filename clearly identifies a machined part.
    if not processes and re.search(r"\bFLANGE\b|\bADAPTOR\b|\bADAPTER\b|\bBUSH\b|\bSHAFT\b|\bSPACER\b", upper):
        if re.search(r"\bFLANGE\b|\bBUSH\b|\bSHAFT\b|\bSPACER\b", upper):
            add_process("CNC Turning", "Rotational machined-part form inferred from drawing title; engineer verify route", 74)
        else:
            add_process("CNC Milling", "Machined-part form inferred from drawing title; engineer verify route", 68)

    material_family = drawing.material if drawing.material != "Not detected" else ""
    material_grade = ""
    grade_source = combined
    if material_from_secondary_text:
        grade_source += "\n" + vector_text
    if material_from_filename:
        grade_source += "\n" + filename_stem
    grade_match = re.search(
        r"\b(?:AISI|SUS|SS|ASTM\s*A240|MATERIAL(?:\s+GRADE)?\s*[:=]?)\s*[-_/ ]?(201|202|304L?|316L?|321|430)\b"
        r"|\b(201|202|304L?|316L?|321|430)\s*(?:SS|STAINLESS)\b",
        grade_source, re.I,
    )
    en_grade = re.search(r"\bEN\s*1\.(4301|4307|4401|4404)\b", combined, re.I)
    if grade_match or en_grade:
        raw_grade = (grade_match.group(1) or grade_match.group(2)).upper() if grade_match else {"4301":"304","4307":"304L","4401":"316","4404":"316L"}[en_grade.group(1)]
        material_grade = f"AISI {raw_grade}"
        material_family = "Stainless Steel"
    elif (m := re.search(r"\bS(275|355)(?:JR|J2|J0)?\b", "\n".join(material_lines))):
        material_grade = m.group(0).upper(); material_family = "Mild Steel"
    elif (m := re.search(r"\bIS\s*2062[^\n\r]{0,20}?\b(E250|E350)\b", "\n".join(material_lines))):
        material_grade = f"IS 2062 {m.group(1).upper()}"; material_family = "Mild Steel"
    elif (m := re.search(r"\b(?:ASTM\s*A240|A240)[^\n\r]{0,24}?\b(304L?|316L?|321|430)\b", "\n".join(material_lines))):
        material_grade = f"AISI {m.group(1).upper()}"; material_family = "Stainless Steel"
    elif (m := re.search(r"\b(5052(?:-H32)?|6061(?:-T6)?|6082(?:-T6)?)\b", "\n".join(material_lines))):
        material_grade = m.group(1).upper(); material_family = "Aluminium"
    explicit_weight = _extract_printed_weight_kg(combined)

    # Resolve the primary overall L/W values from the structured dimension
    # rows. Named Length/Width callouts win; otherwise the two largest usable
    # non-feature linear dimensions are used as the drawing envelope.
    primary_length_mm, primary_width_mm, envelope_notes = _resolve_overall_axes_from_dimensions(
        dimensions, named_values, conflicting_fields, hay
    )
    if envelope_notes:
        drawing.notes = list(dict.fromkeys([*drawing.notes, *envelope_notes]))
    if "Thickness" in conflicting_fields: drawing.thickness_mm=0

    ai_raw = {
        "drawing_no": drawing.drawing_no,
        "revision": drawing.revision,
        "description": drawing.description,
        "drawing_type": "part",
        "assembly_parts": [],
        "material": {"family": material_family, "grade": material_grade, "specification": ""},
        "length_mm": primary_length_mm,
        "width_mm": primary_width_mm,
        "height_mm": named_values.get("Height"),
        "thickness_mm": drawing.thickness_mm or None,
        "weight_kg": explicit_weight or (drawing.weight_kg or None),
        "drawing_stated_weight_kg": explicit_weight or (drawing.weight_kg or None),
        "weight_source": "drawing_stated" if (explicit_weight or drawing.weight_kg > 0) else "",
        "product_quantity": max(1, drawing.quantity),
        "dimensions": dimensions,
        "holes": holes,
        "threads": threads,
        "chamfers": chamfers,
        "bends": bends,
        "studs": studs,
        "welds": welds,
        "surface_finish": surface_finish,
        "manufacturing_processes": processes,
        "notes": list(drawing.notes),
        "confidence": {
            "drawing_no": (92 if doc_match else 55 if pid_from_filename else 35) if drawing.drawing_no else 0,
            "revision": 90 if rev_match else 55 if drawing.revision else 0,
            "material": (55 if material_from_filename else 76 if material_from_secondary_text else 88) if material_family else 0,
            "thickness": 84 if drawing.thickness_mm > 0 else 0,
            "weight": 95 if explicit_weight > 0 else (75 if drawing.weight_kg > 0 else 0),
            "dimensions": 88 if dimensions else 0,
            "processes": max([int(x.get("confidence") or 0) for x in processes], default=0),
        },
        "evidence": [
            {"field": "weight", "basis": "FastAPI PDF/OCR title-block extraction", "value": f"{explicit_weight:g} kg", "confidence": 95}
        ] if explicit_weight > 0 else [],
        "missing_or_uncertain": (
            ["Material grade originates from the filename, not the drawing; engineer confirmation required."]
            if material_from_filename else []
        ),
        "material_source": "filename_review_required" if material_from_filename else "secondary_pdf_text" if material_from_secondary_text else "drawing_text" if material_family else "unknown",
        "extraction_engine": "fastapi_local",
        "product_region_policy": "positioned_product_only",
        "excluded_administrative_regions": excluded_count,
        "conflicting_fields": sorted(conflicting_fields),
        "extraction_meta": {
            "pipeline_version": EXTRACTION_PIPELINE_VERSION,
            "stages": ["pypdf", "pymupdf", *( ["detail_ocr"] if ocr_text else [] ), "engineering_rules", "geometry_weight", "rate_master"],
            "timings_ms": stage_timings,
        },
    }

    # A diameter symbol alone does not identify a tube wall. Use named
    # semantic roles from the current drawing, never largest/smallest sorting.
    recover_positioned_round(ai_raw, content, filename, positioned_regions)
    # Recover explicit thickness/OD/ID from both native and optical source
    # before calculating the mass and building the costing rows.
    if not positive(ai_raw.get("thickness_mm")) and "Thickness" not in conflicting_fields:
        recover_printed_thickness(ai_raw, hay)
        normalize_thickness(ai_raw)
        if positive(ai_raw.get("thickness_mm")):
            drawing.thickness_mm = ai_raw["thickness_mm"]

    # If the drawing does not print a weight, calculate one locally from
    # deterministic geometry only when material density + usable geometry exist.
    # This happens before costing rows are built so Material qty/rates populate
    # the Cost Sheet instead of remaining at zero.
    # A filename-suggested alloy grade is not a safe density for automatic
    # costing: wait for a confirmed drawing grade or engineer input.
    derived_weight, weight_basis, weight_confidence = _derive_local_geometry_weight(ai_raw, drawing, hay)
    if explicit_weight <= 0 and derived_weight > 0:
        if material_from_filename:
            # Keep the reviewed engineering weight unresolved until the grade is
            # confirmed, but retain a clearly provisional quantity so the Cost
            # Sheet can still be prepared instead of returning an empty quote.
            ai_raw["provisional_weight_kg"] = derived_weight
            ai_raw["provisional_weight_basis"] = weight_basis
            ai_raw["confidence"]["weight"] = min(weight_confidence, 55)
            ai_raw.setdefault("evidence", []).append({
                "field": "Provisional Weight",
                "basis": f"{weight_basis}; filename-inferred material",
                "value": f"{derived_weight:g} kg",
                "confidence": min(weight_confidence, 55),
            })
            ai_raw.setdefault("notes", []).append(
                f"Provisional costing weight from drawing geometry and filename-inferred material: {derived_weight:g} kg ({weight_basis}); confirm material grade before quotation release."
            )
        else:
            drawing.weight_kg = derived_weight
            ai_raw["weight_kg"] = derived_weight
            ai_raw["calculated_weight_kg"] = derived_weight
            ai_raw["weight_source"] = "calculated_geometry"
            ai_raw["confidence"]["weight"] = weight_confidence
            ai_raw.setdefault("evidence", []).append({
                "field": "Calculated Weight",
                "basis": weight_basis,
                "value": f"{derived_weight:g} kg",
                "confidence": weight_confidence,
            })
            ai_raw.setdefault("notes", []).append(
                f"Weight calculated locally from drawing geometry: {derived_weight:g} kg ({weight_basis})."
            )

    ai_raw["field_applicability"] = field_applicability(ai_raw, hay)
    mandatory_status = {
        "length_mm": float(ai_raw.get("length_mm") or 0) > 0,
        "width_mm": float(ai_raw.get("width_mm") or 0) > 0 or ai_raw["field_applicability"].get("width")=="not_applicable",
        "thickness_mm": float(ai_raw.get("thickness_mm") or drawing.thickness_mm or 0) > 0 or ai_raw["field_applicability"].get("thickness")=="not_applicable",
        "material": bool(material_family) and not material_from_filename,
        "material_grade": bool(material_grade) and not material_from_filename,
        "weight_kg": float(ai_raw.get("weight_kg") or drawing.weight_kg or 0) > 0,
    }
    ai_raw["mandatory_fields"] = mandatory_status
    ai_raw["missing_or_uncertain"].extend(f"Conflicting {field.lower()} callouts in product views; confirm the intended measurement." for field in sorted(conflicting_fields))
    ai_raw["mandatory_complete"] = all(
        mandatory_status[key]
        for key in ("length_mm", "width_mm", "thickness_mm", "material", "weight_kg")
    )

    if suffix == ".pdf" and len(raw_text.strip()) < 20:
        warnings = [
            "This PDF appears to be scanned/image-only and local OCR did not recover enough readable engineering text; review critical values manually."
        ]
        ai_raw["missing_or_uncertain"].append("Scanned/image-only PDF: local OCR could not recover reliable title-block text.")
    else:
        if not material_family:
            ai_raw["missing_or_uncertain"].append("Material/grade was not detected from the drawing text.")
        if primary_length_mm is None:
            ai_raw["missing_or_uncertain"].append("Overall length was not reliably detected from drawing data.")
        if primary_width_mm is None and ai_raw["field_applicability"].get("width")!="not_applicable":
            ai_raw["missing_or_uncertain"].append("Overall width was not reliably detected from drawing data.")
        if drawing.thickness_mm <= 0 and ai_raw["field_applicability"].get("thickness")!="not_applicable":
            ai_raw["missing_or_uncertain"].append("Thickness was not reliably detected from drawing data.")
        if not dimensions:
            ai_raw["missing_or_uncertain"].append("No reliable dimensional callouts were parsed from the text layer.")

    from app.extraction.positioned_fields import category_from_source
    source_category = category_from_source(raw_text, metadata_text)
    if source_category:
        ai_raw['manufacturing_category'] = source_category
        ai_raw['manufacturing_category_source'] = 'explicit_source_wording_prediction'
    if positioned_regions or include_ocr:
        ai_raw["optical_text_regions"] = positioned_regions
        ai_raw["missing_or_uncertain"].extend(ocr_warnings)
    ai_raw = enrich_engineering_intelligence(
        ai_raw,
        filename=filename,
        source_format=suffix.lstrip(".").upper() or "FILE",
    )

    # Rebuild costing rows from the local structured extraction so detected
    # processes/features feed the same existing costing logic as before.
    local_rows = ai_result_to_rows(ai_raw, drawing)
    ai_raw = enrich_engineering_intelligence(
        ai_raw,
        filename=filename,
        source_format=suffix.lstrip(".").upper() or "FILE",
        rows=local_rows,
    )

    if local_rows:
        warnings = [
            warning for warning in warnings
            if "No reliable costing rows were detected" not in str(warning)
        ]
    local_warnings = list(dict.fromkeys([
        *warnings,
        *[str(x) for x in ai_raw.get("missing_or_uncertain") or []],
    ]))
    extraction_meta = ai_raw.setdefault("extraction_meta", {})
    timings = extraction_meta.setdefault("timings_ms", {})
    timings["total_ms"] = round((perf_counter() - extraction_started) * 1000, 1)
    extraction_meta["coverage"] = {
        "material": bool(material_family),
        "grade": bool(material_grade),
        "length": bool(primary_length_mm and primary_length_mm > 0),
        "width": bool(primary_width_mm and primary_width_mm > 0),
        "thickness": bool(drawing.thickness_mm > 0),
        "weight": bool(drawing.weight_kg > 0),
        "dimensions": len(dimensions),
        "holes": len(holes),
        "threads": len(threads),
        "chamfers": len(chamfers),
        "bends": len(bends),
        "studs": len(ai_raw.get("studs") or []),
        "welds": len(welds),
        "surface_finish": len(surface_finish),
        "processes": len(processes),
    }
    return ai_raw, drawing, local_rows, local_warnings, hay[:1500]

def _gemini_api_key() -> str:
    return str(os.getenv("GEMINI_API_KEY") or "").strip()


def _gemini_model_candidates() -> list[str]:
    configured = str(os.getenv("GEMINI_MODEL") or "").strip().removeprefix("models/")
    ordered = [configured] if configured else []
    # Flash-Lite is the latency-first fallback; 3.8 Flash is the quality fallback.
    ordered.extend(["gemini-3.5-flash-lite", "gemini-3.8-flash"])
    seen: set[str] = set()
    return [m for m in ordered if m and not (m in seen or seen.add(m))]


def _json_from_gemini_response(payload: dict) -> dict:
    try:
        parts = payload["candidates"][0]["content"]["parts"]
        text = "".join(str(part.get("text") or "") for part in parts if isinstance(part, dict)).strip()
    except Exception:
        return {}
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except Exception:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return {}
        try:
            value = json.loads(match.group(0))
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}


def _gemini_extract_engineering(content: bytes, filename: str, extracted_text: str = "") -> tuple[dict, str]:
    """Optional server-side Gemini fallback. Returns ({}, reason) on any failure.

    The API key never reaches the browser. Text is preferred for latency; the
    original PDF/image is attached only when local extraction produced too little
    readable text and the upload is small enough for a bounded fallback request.
    """
    api_key = _gemini_api_key()
    if not api_key:
        return {}, "Gemini fallback not configured"

    prompt = """Extract manufacturing drawing data into JSON only. Never invent values.
Return this shape (empty arrays / null when absent):
{
  "drawing_no":"", "revision":"", "description":"",
  "material":{"family":"","grade":"","specification":""},
  "length_mm":null, "width_mm":null, "thickness_mm":null,
  "weight_kg":null, "product_quantity":1,
  "dimensions":[{"label":"","value_mm":0,"tolerance":"","quantity":1,"callout":""}],
  "holes":[{"diameter_mm":0,"quantity":1,"type":"Hole","through":false,"depth_mm":null,"callout":""}],
  "threads":[{"designation":"","quantity":1,"through":false,"depth_mm":null,"callout":""}],
  "chamfers":[{"size_mm":null,"angle_deg":null,"quantity":1,"callout":""}],
  "bends":[{"angle_deg":null,"radius_mm":null,"quantity":1,"callout":""}],
  "studs":[{"size":"","length_mm":null,"quantity":1,"callout":""}],
  "welds":[{"type":"","size_mm":null,"length_mm":null,"quantity":1,"callout":""}],
  "surface_finish":[{"type":"Ra","value":"","unit":"µm","callout":""}],
  "manufacturing_processes":[{"process":"","reason":"","confidence":0}],
  "notes":[]
}
Rules:
- Inspect only product views, sections, and part callouts for dimensions and features. Exclude sheet/frame sizes, administrative title blocks, dates, and revision tables from all engineering measurements. Use explicitly labelled title-block drawing identifiers/material/product weight only for their matching metadata fields.
- Never invent a value. Use null when it is genuinely absent/unreadable.
- Printed drawing weight/mass is authoritative. Convert g to kg when needed.
- Preserve hole/slot/thread/bend/weld quantities and original callouts.
- Use mm and kg.
- Distinguish overall Length, Width and Thickness from hole diameters, radii, chamfers and other feature dimensions.
- For sheet-metal/fabrication drawings, look carefully for thickness in section views, plate/stock size strings and THK/T callouts.
"""
    parts: list[dict] = [{"text": prompt + f"\nFilename: {filename}\n"}]
    text = (extracted_text or "").strip()
    if text:
        parts.append({"text": "Locally extracted drawing text (use only as supporting evidence; inspect the actual drawing too):\n" + text[:28000]})

    # When Gemini is invoked it means local extraction is incomplete. Always
    # attach the actual PDF/image as visual evidence when bounded in size, even
    # if a text layer exists. Many CAD dimensions are vector glyphs/geometry and
    # do not survive ordinary PDF text extraction reliably.
    suffix = Path(filename).suffix.lower()
    mime = {
        ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg", ".webp": "image/webp"
    }.get(suffix)
    if mime and len(content) <= 12 * 1024 * 1024:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(content).decode("ascii")}})
    elif len(text) < 80:
        return {}, "Gemini fallback skipped: drawing could not be attached and local text is insufficient"

    body = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 2200,
            "responseMimeType": "application/json"
        }
    }).encode("utf-8")

    last_reason = "Gemini fallback failed"
    for model in _gemini_model_candidates():
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        request = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        )
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                payload = json.loads(response.read().decode("utf-8"))
            parsed = _json_from_gemini_response(payload)
            if parsed:
                parsed["gemini_model"] = model
                return parsed, ""
            last_reason = f"{model} returned no structured extraction"
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8")[:500]
            except Exception:
                detail = ""
            last_reason = f"{model} HTTP {exc.code}: {detail or exc.reason}"
            # Try the second model for model-access, quota or transient service errors.
            if exc.code not in {404, 429, 500, 502, 503, 504}:
                break
        except Exception as exc:
            last_reason = f"{model}: {type(exc).__name__}: {exc}"
    return {}, last_reason


def _merge_engineering_candidate(local: dict, candidate: dict, drawing: Drawing, source_tag: str) -> dict:
    """Merge a second extraction pass into the current engineering result.

    Existing authoritative local values win. Missing scalars are filled and
    feature arrays are unioned so a partial Gemini/OCR result cannot suppress
    holes, bends, threads or dimensions found by another engine.
    """
    merged = dict(local or {})
    candidate = candidate or {}

    material = dict(merged.get("material") or {})
    cmat = candidate.get("material") if isinstance(candidate.get("material"), dict) else {}
    for key in ("family", "grade", "specification"):
        if not str(material.get(key) or "").strip() and str(cmat.get(key) or "").strip():
            material[key] = str(cmat.get(key)).strip()
    merged["material"] = material

    for key in ("drawing_no", "revision", "description", "length_mm", "width_mm", "thickness_mm", "product_quantity"):
        current = merged.get(key)
        candidate_value = candidate.get(key)
        if current in (None, "", 0, 0.0) and candidate_value not in (None, "", 0, 0.0):
            merged[key] = candidate_value

    # Never overwrite an already resolved/printed weight. A secondary engine
    # may fill it only when the current result truly has no usable weight.
    try:
        local_weight = float(merged.get("weight_kg") or drawing.weight_kg or 0)
    except Exception:
        local_weight = 0.0
    if local_weight <= 0:
        try:
            candidate_weight = float(candidate.get("drawing_stated_weight_kg") or candidate.get("weight_kg") or 0)
        except Exception:
            candidate_weight = 0.0
        if candidate_weight > 0:
            merged["weight_kg"] = candidate_weight
            if candidate.get("drawing_stated_weight_kg") or str(candidate.get("weight_source") or "").startswith("drawing"):
                merged["drawing_stated_weight_kg"] = candidate_weight
            merged["weight_source"] = str(candidate.get("weight_source") or source_tag)

    if candidate.get("optical_text_regions"):
        merged["optical_text_regions"] = candidate["optical_text_regions"]
    if positive(candidate.get("drawing_stated_weight_kg")) and not positive(merged.get("drawing_stated_weight_kg")):
        merged["drawing_stated_weight_kg"] = candidate["drawing_stated_weight_kg"]
        merged["weight_kg"] = candidate["drawing_stated_weight_kg"]
        merged["weight_source"] = "drawing_stated"
    array_fields = ("dimensions", "holes", "threads", "chamfers", "bends", "studs", "welds", "surface_finish", "manufacturing_processes")
    for key in array_fields:
        current_items = list(merged.get(key) or []) if isinstance(merged.get(key), list) else []
        candidate_items = list(candidate.get(key) or []) if isinstance(candidate.get(key), list) else []
        if not candidate_items:
            continue
        seen = {json.dumps(item, sort_keys=True, default=str) for item in current_items}
        for item in candidate_items:
            signature = json.dumps(item, sort_keys=True, default=str)
            if signature not in seen:
                current_items.append(item)
                seen.add(signature)
        merged[key] = current_items

    notes = list(merged.get("notes") or [])
    for note in candidate.get("notes") or []:
        text = str(note).strip()
        if text and text not in notes:
            notes.append(text)
    merged["notes"] = notes
    merged.setdefault("fallback_sources", [])
    if source_tag not in merged["fallback_sources"]:
        merged["fallback_sources"].append(source_tag)
    return merged


def _merge_gemini_into_local(local: dict, gemini: dict, drawing: Drawing) -> dict:
    merged = _merge_engineering_candidate(local, gemini, drawing, "gemini")
    merged["gemini_fallback_used"] = True
    merged["gemini_model"] = gemini.get("gemini_model")
    return merged


def _mandatory_or_feature_incomplete(ai_raw: dict, drawing: Drawing, text_hint: str = "") -> bool:
    mandatory = ai_raw.get("mandatory_fields") if isinstance(ai_raw, dict) else {}
    if not isinstance(mandatory, dict):
        mandatory = {}
    mandatory_ok = all(bool(mandatory.get(k)) for k in ("length_mm", "width_mm", "thickness_mm", "material", "weight_kg"))
    if not mandatory_ok:
        return True

    upper = str(text_hint or "").upper()
    feature_checks = [
        (("HOLE", "DIA", "Ø", "⌀", "CBORE", "CSK", "SLOT"), "holes"),
        (("BEND", "FOLD"), "bends"),
        (("THREAD", "TAP", "UNC", "UNF"), "threads"),
    ]
    for tokens, field in feature_checks:
        if any(token in upper for token in tokens) and not list(ai_raw.get(field) or []):
            return True
    return False


def ai_result_to_drawing(ai_data: dict) -> Drawing:
    """Convert Vision-AI JSON into the Drawing model used by the web app."""

    material_data = ai_data.get("material") or {}
    family = str(material_data.get("family") or "").strip()
    grade = str(material_data.get("grade") or "").strip()
    specification = str(material_data.get("specification") or "").strip()

    material_parts = []
    for value in [family, grade, specification]:
        if value and value.casefold() not in {x.casefold() for x in material_parts}:
            material_parts.append(value)

    material = " ".join(material_parts).strip() or "Not detected"

    notes: list[str] = []

    for note in ai_data.get("notes") or []:
        if note:
            notes.append(str(note).strip())

    for process in ai_data.get("manufacturing_processes") or []:
        if isinstance(process, dict):
            process_name = str(process.get("process") or "").strip()
            confidence = process.get("confidence")
            if process_name:
                suffix = f" ({confidence}% confidence)" if confidence is not None else ""
                notes.append(f"Process: {process_name}{suffix}")

    for item in ai_data.get("missing_or_uncertain") or []:
        if item:
            notes.append(f"Review required: {item}")

    # Preserve important engineering features in the current Review UI.
    # The frontend model does not yet have dedicated tables for these fields,
    # so they are shown as structured notes instead of being discarded.
    dimensions = ai_data.get("dimensions") or []
    for dim in dimensions:
        if not isinstance(dim, dict):
            continue
        value = dim.get("value_mm")
        label = str(dim.get("label") or dim.get("type") or "").strip()
        tolerance = str(dim.get("tolerance") or "").strip()
        qty = int(dim.get("quantity") or 1)
        if positive(value):
            detail = f"Dimension: {label + ' ' if label else ''}{value} mm"
            if tolerance:
                detail += f" ({tolerance})"
            if qty > 1:
                detail += f" × {qty}"
            notes.append(detail)

    threads = ai_data.get("threads") or []
    for thread in threads:
        if not isinstance(thread, dict):
            continue
        designation = str(thread.get("designation") or "").strip()
        qty = int(thread.get("quantity") or 0)
        through = bool(thread.get("through"))
        if designation:
            detail = f"Thread: {designation}"
            if qty:
                detail += f" × {qty}"
            if through:
                detail += " THRU"
            notes.append(detail)

    chamfers = ai_data.get("chamfers") or []
    for chamfer in chamfers:
        if not isinstance(chamfer, dict):
            continue
        size = chamfer.get("size_mm")
        angle = chamfer.get("angle_deg")
        qty = int(chamfer.get("quantity") or 0)
        if size is not None or angle is not None:
            detail = "Chamfer:"
            if size is not None:
                detail += f" {size} mm"
            if angle is not None:
                detail += f" × {angle}°"
            if qty:
                detail += f" ({qty} place(s))"
            notes.append(detail)

    bends = ai_data.get("bends") or []
    for bend in bends:
        if not isinstance(bend, dict):
            continue
        angle = bend.get("angle_deg")
        qty = int(bend.get("quantity") or 0)
        if angle is not None:
            notes.append(f"Bend: {angle}° × {qty or 1}")

    for finish in ai_data.get("surface_finish") or []:
        if finish:
            notes.append(f"Surface finish: {finish}")

    holes = ai_data.get("holes") or []
    for hole in holes:
        if not isinstance(hole, dict):
            continue
        qty = int(hole.get("quantity") or 0)
        dia = hole.get("diameter_mm")
        hole_type = str(hole.get("type") or "").strip()
        if qty:
            detail = f"Holes: {qty}"
            if dia is not None:
                detail += f" × Ø{dia} mm"
            if hole_type:
                detail += f" {hole_type}"
            notes.append(detail)

    studs = ai_data.get("studs") or []
    for stud in studs:
        if not isinstance(stud, dict):
            continue
        qty = int(stud.get("quantity") or 0)
        size = str(stud.get("size") or "").strip()
        length = stud.get("length_mm")
        if qty:
            detail = f"Studs: {qty}"
            if size:
                detail += f" × {size}"
            if length is not None:
                detail += f" × {length} mm"
            notes.append(detail)

    welds = ai_data.get("welds") or []
    for weld in welds:
        if not isinstance(weld, dict):
            continue
        weld_type = str(weld.get("type") or "").strip()
        length = weld.get("length_mm")
        location = str(weld.get("location") or "").strip()
        if weld_type or length is not None or location:
            detail = "Weld"
            if weld_type:
                detail += f": {weld_type}"
            if length is not None:
                detail += f", {length} mm"
            if location:
                detail += f", {location}"
            notes.append(detail)

    def safe_float(value, default=0.0):
        try:
            return float(value) if value is not None else default
        except (TypeError, ValueError):
            return default

    def safe_int(value, default=1):
        try:
            parsed = int(value) if value is not None else default
            return max(1, parsed)
        except (TypeError, ValueError):
            return default

    ref_note = historical_note(ai_data.get("drawing_no"))
    if ref_note: notes.append(ref_note)
    return Drawing(
        drawing_no=str(ai_data.get("drawing_no") or "").strip(),
        revision=str(ai_data.get("revision") or "").strip(),
        description=str(ai_data.get("description") or "Engineering Drawing").strip(),
        material=material,
        thickness_mm=safe_float(ai_data.get("thickness_mm")),
        weight_kg=safe_float(ai_data.get("weight_kg")),
        quantity=safe_int(ai_data.get("product_quantity"), 1),
        notes=notes,
    )


def _norm(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())


def find_material_rate_from_ai(ai_data: dict) -> dict | None:
    """Match AI material family/grade/specification to an active MATERIAL rate."""
    material = ai_data.get("material") or {}
    family = str(material.get("family") or "")
    grade = str(material.get("grade") or "")
    spec = str(material.get("specification") or "")

    combined = _norm(f"{family} {grade} {spec}")
    if not combined or combined in {"NOTDETECTED", "UNKNOWN", "PREDICTEDREVIEWREQUIRED"}: return None

    stainless = re.search(r'(?:AISI|SUS|SS|STAINLESSSTEEL)(201|202|304L?|316L?|321|430)(?![0-9L])', combined)
    if not stainless:
        stainless = re.fullmatch(r'(201|202|304L?|316L?|321|430)(?:SS)?', _norm(grade or family))
    if stainless:
        canonical = stainless.group(1)
        matches = [r for r in rates_list() if r.get('active', True) and r.get('category') == 'MATERIAL' and str(r.get('unit','')).lower() in ('kg','kgs','kilogram','kilograms','inr/kg','₹/kg') and re.fullmatch(r'(?:AISI|SUS|SS)?'+canonical, _norm(r.get('grade') or r.get('name')))]
        return matches[0] if len(matches)==1 else None

    if 'COLDROLLED' in combined:
        found = rate_by_id('MAT-CRS-MANUAL')
        if found: return found
    if 'ALMG' in combined and not any(x in combined for x in ('5052','6061','6082')):
        found = rate_by_id('MAT-AL-MANUAL')
        if found: return found
    if any(x in combined for x in ("DX51D", "HDG", "HOTDIPZINC", "GALVANIZED")):
        found = rate_by_id("MAT-GI-DX51")
        if found: return found
    # Strong known-grade aliases first.
    aliases = {
        "S355J0": "MAT-CS-S355J0",
        "10553": "MAT-CS-S355J0",
        "AISI304": "MAT-SS-304",
        "304SS": "MAT-SS-304",
        "AISI304L": "MAT-SS-304L",
        "AISI316": "MAT-SS-316",
        "AISI316L": "MAT-SS-316L",
        "AISI430": "MAT-SS-430",
        "IS2062E250": "MAT-MS-E250",
        "IS2062E350": "MAT-MS-E350",
        "ASTMA36": "MAT-CS-A36",
        "6061T6": "MAT-AL-6061",
        "6082T6": "MAT-AL-6082",
        "5052H32": "MAT-AL-5052",
    }

    for alias, rate_id in sorted(aliases.items(), key=lambda pair: -len(pair[0])):
        if alias in combined:
            found = rate_by_id(rate_id)
            if found:
                return found

    # Generic grade/name comparison.
    for rate in rates_list():
        if rate.get("category") != "MATERIAL" or not rate.get("active", True) or str(rate.get("unit", "")).lower() not in ("kg", "kgs", "kilogram", "kilograms", "inr/kg", "₹/kg"):
            continue
        rate_grade = _norm(rate.get("grade", ""))
        rate_name = _norm(rate.get("name", ""))
        if rate_grade and (rate_grade in combined or combined in rate_grade):
            return rate
        if rate_name and rate_name in combined and not grade:
            return rate

    return None


def ai_confidence_label(score) -> Literal["Exact", "Estimated", "Assumed"]:
    try:
        value = float(score)
    except (TypeError, ValueError):
        value = 50.0

    if value >= 85:
        return "Exact"
    if value >= 60:
        return "Estimated"
    return "Assumed"


def process_rate_id(process_name: str) -> str | None:
    """Map AI process wording to Rate Master IDs, including user-added processes."""
    name = _norm(process_name)

    # User-maintained Rate Master is the source of truth. If Vision AI returns
    # the exact process name saved by the engineer, use that rate directly.
    for rate in rates_list():
        if (
            rate.get("active", True)
            and rate.get("category") == "PROCESS"
            and _norm(str(rate.get("name") or "")) == name
        ):
            return str(rate.get("id") or "") or None

    rules = [
        (("LASER",), "PROC-LASER"),
        (("SHEAR", "GUILLOTINE"), "PROC-SHEAR"),
        (("PLASMA",), "PROC-PLASMA"),
        (("WATERJET", "WATERJETCUT"), "PROC-WATERJET"),
        (("PRESSBRAKE", "BEND", "FORMING"), "PROC-BEND"),
        (("TIG",), "PROC-TIG"),
        (("MIG",), "PROC-MIG"),
        (("STUDWELD",), "PROC-STUD"),
        (("TACKWELD", "TACKWELDING", "GENERALWELD", "WELDING", "WELD"), "PROC-WELD"),
        (("GRIND",), "PROC-GRIND"),
        (("DEBURR",), "PROC-DEBURR"),
        (("PASSIV",), "PROC-PASS"),
        (("POLISH",), "PROC-POLISH"),
        (("POWDERCOAT",), "PROC-COAT"),
        (("INSPECT", "QC"), "PROC-QC"),
        (("SAW", "RAWCUT", "STOCKCUT", "TUBECUT", "PIPECUT", "MEMBERCUT"), "PROC-SAW"),
        (("CNCTURN", "TURNING", "LATHE"), "PROC-TURN"),
        (("CNCMILL", "MILLING"), "PROC-MILL"),
        (("MANUALMILL",), "PROC-MANUAL-MILL"),
        (("HANDGRIND", "CUTOFF", "CUT-OFF"), "PROC-HAND-GRIND"),
        (("BORING", "BORE"), "PROC-BORE"),
        (("DRILL",), "PROC-BORE"),
        (("THREAD", "TAPPING", "TAP"), "PROC-THREAD"),
        (("CHAMFER",), "PROC-CHAMFER"),
        (("MACHINING", "MACHINE"), "PROC-MACHINE"),
    ]

    for keys, rate_id in rules:
        if any(key in name for key in keys):
            return rate_id
    return None



# Internal stock assumptions used only for costing.
# They are not displayed in the application UI.
#
# Where we have a useful flat-sheet stock catalog, the engine chooses the
# smallest economical purchasable format. For other material families it uses
# the exact required blank rather than inventing an unknown supplier size.
_INTERNAL_STOCK_SIZES_MM = {
    "STAINLESS": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
        (2000.0, 4000.0),
    ],
    "ALUMINIUM": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
        (1525.0, 3660.0),
        (2000.0, 4000.0),
        (2000.0, 6000.0),
    ],
    "ALUMINUM": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
        (1525.0, 3660.0),
        (2000.0, 4000.0),
        (2000.0, 6000.0),
    ],
    "COPPER": [
        (500.0, 500.0),
        (600.0, 1220.0),
        (1000.0, 2000.0),
        (1220.0, 2440.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
        (2000.0, 4000.0),
    ],
    "MILDSTEEL": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
    ],
    "CARBONSTEEL": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
    ],
    "STRUCTURALSTEEL": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
    ],
    "GALVANIZEDSTEEL": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1250.0, 2500.0),
        (1500.0, 3000.0),
    ],
    "BRASS": [
        (500.0, 500.0),
        (1000.0, 2000.0),
        (1220.0, 2440.0),
    ],
}

_INTERNAL_DENSITY_KG_PER_MM3 = {
    "STAINLESS": 7.93e-6,
    "SS304": 7.93e-6,
    "SS316": 7.98e-6,
    "MILDSTEEL": 7.85e-6,
    "CARBONSTEEL": 7.85e-6,
    "STRUCTURALSTEEL": 7.85e-6,
    "GALVANIZEDSTEEL": 7.85e-6,
    "ALUMINIUM": 2.70e-6,
    "ALUMINUM": 2.70e-6,
    "COPPER": 8.96e-6,
    "BRASS": 8.50e-6,
}


def _internal_material_key(ai_data: dict, drawing: Drawing) -> str:
    material = ai_data.get("material") or {}
    return _norm(
        f"{material.get('family', '')} "
        f"{material.get('grade', '')} "
        f"{material.get('specification', '')} "
        f"{drawing.material}"
    )


def _internal_density(ai_data: dict, drawing: Drawing) -> float:
    key = _internal_material_key(ai_data, drawing)
    # A generic 'Stainless Steel' family must not shadow a specific grade.
    # In particular AISI 316 uses 7.98 g/cm³ rather than generic 7.93.
    if any(token in key for token in ("AISI316", "SS316", "316SS", "SUS316", "EN14401", "EN14404")):
        return _INTERNAL_DENSITY_KG_PER_MM3["SS316"]
    if any(token in key for token in ("AISI304", "SS304", "304SS", "SUS304", "EN14301", "EN14307")):
        return _INTERNAL_DENSITY_KG_PER_MM3["SS304"]
    for family, density in _INTERNAL_DENSITY_KG_PER_MM3.items():
        if family in key:
            return density
    return 7.85e-6


def _internal_stock_catalog(ai_data: dict, drawing: Drawing) -> list[tuple[float, float]]:
    key = _internal_material_key(ai_data, drawing)
    for family, sizes in _INTERNAL_STOCK_SIZES_MM.items():
        if family in key:
            return sizes
    return []


def _is_sheet_based_part(ai_data: dict, drawing: Drawing) -> bool:
    try:
        thickness = float(ai_data.get("thickness_mm") or drawing.thickness_mm or 0)
    except (TypeError, ValueError):
        thickness = 0

    if thickness <= 0:
        return False

    processes = " ".join(
        str(x.get("process") or "")
        for x in (ai_data.get("manufacturing_processes") or [])
        if isinstance(x, dict)
    )

    combined = _norm(
        f"{drawing.description} {drawing.material} "
        f"{processes} {' '.join(str(x) for x in (ai_data.get('notes') or []))}"
    )

    # Rotational/ring parts can have multiple large diameters and a small axial
    # thickness; they must not be mistaken for flat rectangular sheet merely
    # because two usable dimensions were extracted.
    if any(signal in combined for signal in ["FLANGE", "RING", "WASHER", "BUSH", "SHAFT"]):
        return False

    if any(
        signal in combined
        for signal in [
            "SHEET", "PLATE", "LASER", "PRESSBRAKE", "BEND",
            "FORMING", "STRUT", "TRAY", "PANEL", "BRACKET", "COVER"
        ]
    ):
        return True

    usable_dims = []
    for dim in ai_data.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue
        try:
            value = float(dim.get("value_mm") or 0)
        except (TypeError, ValueError):
            continue
        if value > max(20.0, thickness * 3):
            usable_dims.append(value)

    return len(usable_dims) >= 2


def _internal_part_length_width(
    ai_data: dict,
    drawing: Drawing,
) -> tuple[float, float] | None:
    if ai_data.get("product_region_policy"):
        length = positive(ai_data.get("length_mm"))
        width = positive(ai_data.get("width_mm"))
        return (length,width) if length and width else None
    try:
        thickness = float(ai_data.get("thickness_mm") or drawing.thickness_mm or 0)
    except (TypeError, ValueError):
        thickness = 0

    dimension_rows: list[tuple[float, str]] = []
    explicit_overall_rows: list[tuple[float, str]] = []

    for dim in ai_data.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue

        try:
            value = float(dim.get("value_mm") or 0)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue

        label = str(dim.get("label") or dim.get("type") or "").strip()
        norm_label = _norm(label)

        # Explicit overall Length/Width dimensions are authoritative for the
        # L × W × T mass fallback even on small parts. Do not discard a real
        # 12 mm width merely because the old generic-feature threshold was 20 mm.
        if any(key in norm_label for key in ["OVERALLLENGTH", "LENGTH", "OAL"]):
            explicit_overall_rows.append((value, "Length"))
            continue
        if any(key in norm_label for key in ["OVERALLWIDTH", "WIDTH"]):
            explicit_overall_rows.append((value, "Width"))
            continue
        if "HEIGHT" in norm_label and "THICK" not in norm_label:
            explicit_overall_rows.append((value, "Height"))
            continue

        # Generic dimensions remain filtered so hole diameters/radii/local
        # features do not become the product envelope.
        if value <= max(20.0, thickness * 3):
            continue
        if any(token in norm_label for token in ["DIAM", "RADIUS", "THREAD", "HOLE", "SLOT", "CHAMFER", "THICK"]):
            continue
        dimension_rows.append((value, label))

    named_length = [value for value, label in explicit_overall_rows if label == "Length"]
    named_width = [value for value, label in explicit_overall_rows if label == "Width"]
    if named_length and named_width:
        return max(named_length), max(named_width)

    preferred = explicit_overall_rows + dimension_rows
    if not preferred:
        return None

    source_rows = preferred
    values = sorted(
        {round(value, 3) for value, _ in source_rows if value > 0},
        reverse=True,
    )

    if not values:
        return None

    length = values[0]
    if len(values) < 2: return None
    width = values[1]
    return max(1.0, length), max(1.0, width)


_MATERIAL_BLANK_MARGIN_MM = 100.0


def _internal_sheet_material_basis(
    ai_data: dict,
    drawing: Drawing,
) -> tuple[float, float, float] | None:
    """
    Cost sheet/plate material from the actual extracted part envelope plus a
    simple 100 mm allowance on BOTH overall dimensions.

    Example:
      drawing envelope = 300 x 400 mm
      costing blank    = 400 x 500 mm

    We intentionally do NOT charge a full supplier sheet here. The user can
    still edit the resulting kg quantity/rate in the engineering cost sheet.
    """
    if not _is_sheet_based_part(ai_data, drawing):
        return None

    try:
        thickness = float(ai_data.get("thickness_mm") or drawing.thickness_mm or 0)
    except (TypeError, ValueError):
        return None

    if thickness <= 0:
        return None

    size = _internal_part_length_width(ai_data, drawing)
    if not size:
        return None

    part_length, part_width = size
    blank_length = max(1.0, part_length + _MATERIAL_BLANK_MARGIN_MM)
    blank_width = max(1.0, part_width + _MATERIAL_BLANK_MARGIN_MM)

    product_qty = max(1, int(drawing.quantity or 1))
    density = _internal_density(ai_data, drawing)

    total_area_mm2 = blank_length * blank_width * product_qty
    total_weight_kg = total_area_mm2 * thickness * density

    return (
        round(total_weight_kg, 4),
        round(blank_length, 1),
        round(blank_width, 1),
    )


def _internal_sheet_material_quantity_kg(
    ai_data: dict,
    drawing: Drawing,
) -> float | None:
    basis = _internal_sheet_material_basis(ai_data, drawing)
    return basis[0] if basis else None


def _feature_quantity(items: list, default_each: int = 1) -> int:
    total = 0
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            qty = int(item.get("quantity") if item.get("quantity") is not None else default_each)
        except (TypeError, ValueError):
            qty = default_each
        total += max(0, qty)
    return total


def _max_drawing_dimension(ai_data: dict) -> float:
    values: list[float] = []
    for dim in ai_data.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue
        try:
            value = float(dim.get("value_mm") or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            values.append(value)
    return max(values, default=100.0)


def _is_rotational_part(ai_data: dict, drawing: Drawing) -> bool:
    text = _norm(
        f"{drawing.description} {' '.join(str(x) for x in (ai_data.get('notes') or []))}"
    )
    if any(word in text for word in [
        "SHAFT", "BUSH", "BUSHING", "PIN", "SPINDLE", "SLEEVE",
        "ROLLER", "CYLINDER", "CYLINDRICAL", "ROUND BAR", "ROUNDBAR",
    ]):
        return True

    diameter_signals = 0
    for dim in ai_data.get("dimensions") or []:
        if not isinstance(dim, dict):
            continue
        label = _norm(str(dim.get("label") or dim.get("type") or ""))
        if any(key in label for key in ["DIAMETER", "DIA", "OD", "ID"]):
            diameter_signals += 1

    return diameter_signals >= 1 and not _is_sheet_based_part(ai_data, drawing)


def _recommended_processes(ai_data: dict, drawing: Drawing) -> list[tuple[str, str, int]]:
    """Research-informed starting recommendations; engineer remains final authority."""
    recommendations: list[tuple[str, str, int]] = []
    sheet = _is_sheet_based_part(ai_data, drawing)
    rotational = _is_rotational_part(ai_data, drawing)
    holes = _feature_quantity(ai_data.get("holes") or [], 1)
    threads = _feature_quantity(ai_data.get("threads") or [], 1)
    chamfers = _feature_quantity(ai_data.get("chamfers") or [], 1)
    bends = _feature_quantity(ai_data.get("bends") or [], 1)

    category = str(ai_data.get("manufacturing_category") or "")
    if category == "Standard Components":
        return []
    if category == "Piping":
        # A diameter on a tube is not a turning instruction. A cut length is
        # evidence for a provisional stock-cutting route, not a weld or hole.
        if positive(ai_data.get("developed_length_mm")) and not re.search(r"\b(?:elbow|reducer|valve|coupling|flange|tee)\b", drawing.description or "", re.I):
            recommendations.append(("PROC-SAW", "Predicted tube stock cutting from developed cut length; confirm operation", 75))
        if bends:
            recommendations.append(("PROC-BEND", f"{bends} bend feature(s) detected; confirm tube forming method.", 75))
    elif category in {"Casting", "Forging", "Extrusion", "Additive Manufacturing", "Assembly", "Pressure Vessel & Tank", "Structural Fabrication"}:
        # No blanket milling/turning from the envelope. Only explicit extracted
        # process routes or individually detected secondary features are priced.
        if category == "Structural Fabrication" and positive(ai_data.get("member_length_mm")):
            recommendations.append(("PROC-SAW", "Predicted member stock cutting from cut length", 75))
    elif category in {"Sheet Metal", "Plate Fabrication"} or (sheet and category not in {"Turning", "CNC Machining"}):
        recommendations.append(("PROC-LASER", "Predicted sheet/plate blanking; select actual cutting method", 78))
        if bends:
            recommendations.append(("PROC-BEND", f"{bends} bend feature(s) detected.", 90))
    elif category == "Turning" or (rotational and category != "CNC Machining"):
        recommendations.append(("PROC-TURN", "Predicted turning route from selected category / rotational form", 88))
        if holes >= 2 and any(word in _norm(str(hole.get("type") or hole.get("callout") or "")) for hole in (ai_data.get("holes") or []) if isinstance(hole, dict) for word in ["SLOT", "CROSS", "SIDE", "OFFAXIS"]):
            recommendations.append(("PROC-MILL", "Non-axis features; secondary milling may be required.", 70))
    elif category == "CNC Machining" or (not category or category == "Review Required") and (holes + threads + chamfers or ai_data.get("dimensions")):
        recommendations.append(("PROC-MILL", "Predicted CNC machining route; confirm tooling and cycle time", 72))

    if threads and not sheet:
        recommendations.append(("PROC-THREAD", f"{threads} thread feature(s) detected.", 90))
    if chamfers and not sheet:
        recommendations.append(("PROC-CHAMFER", f"{chamfers} chamfer feature(s) detected.", 85))

    return recommendations


_TIME_UNIT_HOURS = {
    "SEC": 1.0 / 3600.0,
    "SECOND": 1.0 / 3600.0,
    "SECONDS": 1.0 / 3600.0,
    "MIN": 1.0 / 60.0,
    "MINUTE": 1.0 / 60.0,
    "MINUTES": 1.0 / 60.0,
    "HR": 1.0,
    "HOUR": 1.0,
    "HOURS": 1.0,
    "SHIFT": 8.0,
    "DAY": 8.0,
}


def _time_unit_hours(unit: str) -> float | None:
    return _TIME_UNIT_HOURS.get(_norm(unit))


def _hours_to_rate_quantity(hours: float, unit: str) -> float:
    """Convert an engineering time estimate in hours into the Rate Master unit."""
    hours_per_unit = _time_unit_hours(unit)
    if hours_per_unit is None:
        return 1.0
    qty = max(0.0, float(hours or 0)) / hours_per_unit
    if _norm(unit) in {"SEC", "SECOND", "SECONDS"}:
        return round(qty)
    if _norm(unit) in {"MIN", "MINUTE", "MINUTES"}:
        return round(qty, 1)
    return round(qty, 2)


def _rate_quantity_to_hours(quantity: float, unit: str) -> float | None:
    hours_per_unit = _time_unit_hours(unit)
    if hours_per_unit is None:
        return None
    return max(0.0, float(quantity or 0)) * hours_per_unit


def _estimated_qty_for_process(
    rate_id: str | None,
    unit: str,
    ai_data: dict,
    drawing: Drawing,
) -> float:
    """
    Machine-time processes are estimated in hours internally, then converted
    to the engineer's selected Rate Master unit (sec/min/hr/shift/day).
    Fixed units such as job/setup remain quantity 1.
    """
    part_qty = max(1, drawing.quantity)
    if unit in {"hole", "holes"}:
        features = ai_data.get("holes") or []
        if rate_id == "PROC-THREAD":
            features = ai_data.get("threads") or [f for f in features if isinstance(f, dict) and re.search(r"thread|tap", str(f.get("type") or ""), re.I)]
        else:
            features = [f for f in features if isinstance(f, dict) and not re.search(r"thread|tap", str(f.get("type") or ""), re.I)]
        counts = [positive(f.get("quantity")) for f in features]
        return sum(counts) * part_qty if counts and all(n > 0 and n == int(n) for n in counts) else 0
    if unit == "bend":
        return feature_count(ai_data.get("bends")) * part_qty
    if unit == "operation":
        key = "clinching" if str(rate_id).startswith("PROC-CLINCH") else "grinding"
        return feature_count(ai_data.get(key)) * part_qty
    if unit == "kg" and rate_id in {"PROC-COAT", "PROC-PAINT-MANUAL", "PROC-BUFF-MANUAL", "PROC-BUFF-MANUAL-300"}:
        return positive(drawing.weight_kg) * part_qty
    if unit == "m·mm":
        return laser_units(ai_data.get("laser_cutting_length_mm"), drawing.thickness_mm, ai_data.get("piercing_count"), part_qty)
    if _time_unit_hours(unit) is not None:
        return _hours_to_rate_quantity(
            _estimate_process_hours(rate_id, ai_data, drawing),
            unit,
        )
    if unit.lower() in {"m", "metre", "meter", "mm", "inch", "in"}:
        if rate_id in {"PROC-TIG", "PROC-MIG", "PROC-WELD", "PROC-WELD-MANUAL"}:
            length = sum(positive(w.get("length_mm")) for w in ai_data.get("welds") or [] if isinstance(w,dict))
            factor = 1 if unit.lower()=="mm" else 1/25.4 if unit.lower() in {"inch","in"} else 1/1000
            return length*factor*part_qty
        return 0.0
    if unit.lower() in {"m2", "m²", "mm2", "mm²"}:
        area = positive((ai_data.get("cad_geometry") or {}).get("surface_area_mm2"))
        if not area:
            area = positive(ai_data.get("surface_area_mm2"))
        return area*part_qty/(1 if unit.lower() in {"mm2","mm²"} else 1e6)
    if unit.lower() in {"job", "setup", "lot"}:
        return 1.0
    if unit.lower() in {"each", "nos", "pc", "piece"}:
        return float(part_qty)
    if unit.lower() in {"stud", "studs"}:
        return feature_count(ai_data.get("studs"))*part_qty
    return 0.0


def _estimated_time_note(quantity: float, unit: str) -> str:
    if _time_unit_hours(unit) is None:
        return ""
    return f" · estimated {quantity:g} {unit}"


def _estimate_process_hours(rate_id: str | None, ai_data: dict, drawing: Drawing) -> float:
    """
    Editable first-pass machine-hour estimate. It is intentionally deterministic,
    based on drawing size/features, and is NOT treated as a guaranteed cycle time.
    """
    max_dim = max(20.0, _max_drawing_dimension(ai_data))
    size_factor = min(4.0, max(0.5, max_dim / 100.0))
    holes = _feature_quantity(ai_data.get("holes") or [], 1)
    threads = _feature_quantity(ai_data.get("threads") or [], 1)
    chamfers = _feature_quantity(ai_data.get("chamfers") or [], 1)
    qty = max(1, int(drawing.quantity or 1))

    if rate_id == "PROC-TURN":
        hours = 0.30 + 0.18 * size_factor + 0.04 * holes + 0.08 * threads + 0.03 * chamfers
    elif rate_id == "PROC-MILL":
        hours = 0.45 + 0.24 * size_factor + 0.07 * holes + 0.09 * threads + 0.04 * chamfers
    elif rate_id == "PROC-MANUAL-MILL":
        hours = 0.55 + 0.30 * size_factor + 0.09 * holes + 0.10 * threads + 0.05 * chamfers
    elif rate_id == "PROC-MACHINE":
        hours = 0.45 + 0.25 * size_factor + 0.06 * holes + 0.08 * threads + 0.04 * chamfers
    elif rate_id in {"PROC-BORE", "PROC-THREAD"}:
        hours = 0.15 + 0.04 * size_factor + 0.035 * (threads if rate_id == "PROC-THREAD" else holes)
    elif rate_id == "PROC-HAND-GRIND":
        hours = 0.25 + 0.08 * size_factor
    else:
        return 1.0

    # Round to quarter-hours so the starting estimate is practical to edit.
    total = max(0.25, hours * qty)
    return round(total * 4) / 4


def _add_labour_rows(rows: list[Row]) -> None:
    process_ids = {
        row.rateId
        for row in rows
        if row.category == "PROCESS" and row.rateId
    }

    labour_added: set[str] = set()

    def add_labour(
        row_id: str,
        rate_id: str,
        item: str,
        hours: float,
        description: str,
    ):
        if rate_id in labour_added:
            return
        labour_added.add(rate_id)

        saved_labour = rate_by_id(rate_id)
        labour_unit = str(saved_labour.get("unit") or "hr") if saved_labour else "hr"
        labour_qty = (
            _hours_to_rate_quantity(hours, labour_unit)
            if _time_unit_hours(labour_unit) is not None
            else 1.0
        )

        rows.append(
            row_from_rate(
                row_id,
                "LABOUR",
                item,
                description + _estimated_time_note(labour_qty, labour_unit),
                labour_qty,
                "Estimated",
                rate_id,
                labour_unit,
                fallback_critical=70,
            )
        )

    fabrication_ids = {"PROC-LASER", "PROC-BEND", "PROC-STUD", "PROC-SAW"}
    machining_ids = {"PROC-TURN", "PROC-MILL", "PROC-MANUAL-MILL", "PROC-BORE", "PROC-THREAD", "PROC-CHAMFER", "PROC-MACHINE"}
    finishing_ids = {"PROC-GRIND", "PROC-DEBURR", "PROC-POLISH", "PROC-PASS", "PROC-COAT"}

    if process_ids & fabrication_ids:
        add_labour(
            "lab-fabricator",
            "LAB-FAB",
            "Fabricator",
            1.0,
            "Default fabrication labour allowance",
        )

    if process_ids & {"PROC-LASER", "PROC-SAW"}:
        add_labour(
            "lab-machine-operator",
            "LAB-MACHINE",
            "Machine Operator",
            0.75,
            "Default machine-operation labour allowance",
        )

    if process_ids & machining_ids:
        machine_hours = sum(
            _rate_quantity_to_hours(row.costingQty, row.unit) or 0.0
            for row in rows
            if row.category == "PROCESS"
            and row.rateId in machining_ids
        )
        machining_count = len(process_ids & machining_ids)
        estimated_labour = machine_hours if machine_hours > 0 else max(0.75, machining_count * 0.75)
        add_labour(
            "lab-machinist",
            "LAB-MACH",
            "Machinist",
            round(estimated_labour, 2),
            "Machinist time follows estimated machining hours; editable before quotation",
        )

    if "PROC-TIG" in process_ids:
        add_labour(
            "lab-tig",
            "LAB-TIG",
            "TIG Welder",
            1.0,
            "Default welding labour allowance",
        )
    elif "PROC-MIG" in process_ids:
        add_labour(
            "lab-mig",
            "LAB-MIG",
            "MIG Welder",
            1.0,
            "Default welding labour allowance",
        )
    elif "PROC-WELD" in process_ids:
        add_labour(
            "lab-welder",
            "LAB-WELD",
            "Welder / Fabricator",
            1.0,
            "Default welding labour allowance",
        )

    if process_ids & finishing_ids:
        add_labour(
            "lab-finishing",
            "LAB-FINISH",
            "Finishing Operator",
            0.75,
            "Default finishing labour allowance",
        )

    if process_ids:
        add_labour(
            "lab-qc",
            "LAB-QC",
            "QC / Handling",
            0.5,
            "Default inspection/handling labour allowance",
        )

def _purchase_cost_rows(ai_data: dict, drawing: Drawing) -> list[Row]:
    from app.extraction.cost_relevance import purchase_candidates, match_purchase_rate
    result = []
    standard = ai_data.get("manufacturing_category") == "Standard Components"
    candidates = purchase_candidates(ai_data, drawing.model_dump())
    if not candidates:
        return result
    available = rates_list()
    for name, count, source in candidates:
        rate = match_purchase_rate(available, name)
        if not rate and standard and len(candidates) == 1:
            rate = match_purchase_rate(available, name+" "+drawing.material)
        unit = str(rate.get("unit") or "each") if rate else "each"
        price = float(rate.get("price") or 0) if rate else 0.0
        quantity = count * max(1, drawing.quantity)
        key = re.sub(r"[^a-z0-9]", "", name.lower())
        result.append(Row(id=f"bom-purchase-auto-{key}",category="OTHER",item=name,
                          drawingQty=f"{count or 'Enter quantity'} per part × {max(1,drawing.quantity)} · {source}",
                          costingQty=quantity,unit=unit,rate=price,cost=price*quantity,
                          confidence="Estimated",rateId=rate.get("id") if rate else None,
                          rateSource=("Web reference · confirm supplier" if str(rate.get("id") or "").startswith("STD-WEB-") else "Rate Master") if rate else "Rate required",
                          criticalScore=int(rate.get("critical_score",100)) if rate else 100))
    return result


def ai_result_to_rows(ai_data: dict, drawing: Drawing) -> list[Row]:
    """
    Convert Vision AI extraction into editable costing rows.
    Quantities come from the drawing/AI. Prices come ONLY from Rate Master.
    Missing rates are shown as 0 with Critical Score 100, rather than silently
    generating a fake quotation.
    """
    rows: list[Row] = []
    seen: set[str] = set()
    from app.extraction.cost_relevance import clean_extracted_features
    source_ai_data = ai_data
    ai_data = clean_extracted_features(ai_data)
    if ai_data.get("manufacturing_category") == "Standard Components":
        # A standard purchased item has no default fabrication/material charges.
        return _purchase_cost_rows(ai_data, drawing)

    material_rate = find_material_rate_from_ai(ai_data)
    material_name = drawing.material or "Material"

    material_conf = (ai_data.get("confidence") or {}).get("material", 0)
    weight_conf = (ai_data.get("confidence") or {}).get("weight", 0)
    material_row_conf = ai_confidence_label(min(
        float(material_conf or 0),
        float(weight_conf or material_conf or 0),
    ))

    if drawing.material != "Not detected":
        try:
            stated_weight = float(ai_data.get("drawing_stated_weight_kg") or 0)
        except (TypeError, ValueError):
            stated_weight = 0.0
        has_stated_weight = str(ai_data.get("weight_source") or "") == "drawing_stated" and stated_weight > 0
        has_cad_solid_weight = (
            str(ai_data.get("weight_source") or "") == "cad_solid_volume"
            and drawing.weight_kg > 0
        )
        try:
            provisional_weight = float(ai_data.get("provisional_weight_kg") or 0)
        except (TypeError, ValueError):
            provisional_weight = 0.0

        # Drawing-stated mass and exact STEP solid-volume mass are stronger than
        # a stock-envelope estimate. Keep the existing blank logic for ordinary
        # PDF/sheet flows, but use physical STEP mass for STEP material costing.
        internal_material_basis = None if (has_stated_weight or has_cad_solid_weight or ai_data.get("weight_source")=="historical_prediction") else _internal_sheet_material_basis(
            ai_data,
            drawing,
        )
        internal_material_qty = (
            internal_material_basis[0]
            if internal_material_basis
            else None
        )
        material_basis_note = (
            f"Drawing-stated weight {stated_weight:g} kg/piece × {max(1, drawing.quantity)} part(s)"
            if has_stated_weight
            else (
                f"STEP solid-volume weight {drawing.weight_kg:g} kg/piece × {max(1, drawing.quantity)} part(s)"
                if has_cad_solid_weight
                else (
                    f"PROVISIONAL: {provisional_weight:g} kg/piece × {max(1, drawing.quantity)} part(s), based on filename-inferred material; confirm grade before release"
                    if provisional_weight > 0
                    else (
                        f"{max(1, drawing.quantity)} part(s) · "
                        f"costing blank {internal_material_basis[1]:g} × "
                        f"{internal_material_basis[2]:g} mm each "
                        f"(drawing envelope + {_MATERIAL_BLANK_MARGIN_MM:g} mm)"
                        if internal_material_basis
                        else f"{max(1, drawing.quantity)} part(s)"
                    )
                )
            )
        )

        rate_id = material_rate.get("id") if material_rate else None
        fallback_source = (
            "Rate Master"
            if material_rate
            else "RATE MISSING - edit rate in this sheet"
        )

        costing_qty = (
            stated_weight * max(1, drawing.quantity)
            if has_stated_weight
            else (
                drawing.weight_kg * max(1, drawing.quantity)
                if has_cad_solid_weight
                else (
                    provisional_weight * max(1, drawing.quantity)
                    if provisional_weight > 0
                    else (
                        internal_material_qty
                        if internal_material_qty is not None
                        else (drawing.weight_kg * max(1, drawing.quantity) if drawing.weight_kg > 0 else 0)
                    )
                )
            )
        )

        if ai_data.get('weight_source') == 'historical_prediction':
            costing_qty = drawing.weight_kg * max(1, drawing.quantity)
            material_basis_note = 'Historical estimate · confirm finished kg per piece × quantity'
            material_row_conf = 'Estimated'
        if ai_data.get('assembly_weight_includes_purchased_parts'):
            costing_qty = 0
            material_basis_note = 'Tube stock weight required; assembly mass includes end fittings'
            if ai_data.get('manufacturing_category') == 'Piping' and ai_data.get('tube_vector_recovery'):
                od, inner, length = (positive(ai_data.get(k)) for k in ('outside_diameter_mm','inside_diameter_mm','developed_length_mm'))
                t=positive(ai_data.get('thickness_mm'))
                if od>inner>0 and length>0 and t>0 and abs((od-inner)/2-t)<.05 and re.search(r'\b316L?\b',drawing.material,re.I):
                    costing_qty=math.pi/4*(od*od-inner*inner)*length*8000/1e9*max(1,drawing.quantity)
                    material_basis_note='Predicted tube-only stock from OD, ID and cut length; excludes purchased fittings; verify wall specification' 
        rows.append(
            row_from_rate(
                "ai-material-stock" if internal_material_qty is not None else "ai-material",
                "MATERIAL",
                material_name,
                material_basis_note,
                costing_qty,
                material_row_conf,
                rate_id,
                "kg",
                fallback_rate=0,
                fallback_critical=100 if not material_rate else int(material_rate.get("critical_score", 95)),
                fallback_source=fallback_source,
            )
        )

    if not any(r.category == "MATERIAL" for r in rows):
        rows.append(row_from_rate("ai-material-required", "MATERIAL", "Material — review required", "Material grade and weight required", 0, "Estimated", None, "kg", fallback_critical=100, fallback_source="Material grade / rate review required"))

    # Use explicit normalized cutting-length callouts only, not a folded envelope.
    if not positive(ai_data.get("laser_cutting_length_mm")):
        lengths = [positive(d.get("value_mm")) for d in ai_data.get("dimensions", []) if isinstance(d, dict) and _norm(str(d.get("label") or "")) in {"LASERCUTTINGLENGTH", "CUTTINGLENGTH", "CUTLENGTH"}]
        if len(lengths) == 1: ai_data["laser_cutting_length_mm"] = source_ai_data["laser_cutting_length_mm"] = lengths[0]
    # Manufacturing processes extracted by Vision.
    for index, process in enumerate(ai_data.get("manufacturing_processes") or [], start=1):
        if not isinstance(process, dict):
            continue

        name = str(process.get("process") or "").strip()
        if not name:
            continue

        rate_id = process_rate_id(name)
        if rate_id == "PROC-LASER" and positive(ai_data.get("laser_cutting_length_mm")) and positive(drawing.thickness_mm):
            rate_id = "PROC-LASER-MANUAL"
        saved_rate = rate_by_id(rate_id) if rate_id else None

        # Avoid duplicate semantic process rows.
        semantic_key = rate_id or _norm(name)
        if semantic_key in seen:
            continue
        seen.add(semantic_key)

        confidence = ai_confidence_label(process.get("confidence"))
        reason = str(process.get("reason") or "").strip()

        process_unit = saved_rate.get("unit", "job") if saved_rate else "job"
        process_qty = (
            _estimated_qty_for_process(rate_id, process_unit, ai_data, drawing)
            if saved_rate
            else 1
        )
        qty_note = (
            (reason or "Detected by Vision AI")
            + _estimated_time_note(process_qty, process_unit)
        )

        rows.append(
            row_from_rate(
                f"ai-process-{index}",
                "PROCESS",
                (name if rate_id == "PROC-WELD" and "BUTT" in name.upper() else saved_rate.get("name")) if saved_rate else name,
                qty_note,
                process_qty,
                confidence,
                rate_id if saved_rate else None,
                process_unit,
                fallback_rate=0,
                fallback_critical=100 if not saved_rate else int(saved_rate.get("critical_score", 80)),
                fallback_source="RATE MISSING - add process rate in Rate Master" if not saved_rate else "Rate Master",
            )
        )

    # Research-informed default process recommendation. The AI-extracted process
    # remains preferred; these rows only fill gaps and are editable/dropdown-selectable.
    for rec_index, (rec_rate_id, rec_reason, rec_conf) in enumerate(
        _recommended_processes(ai_data, drawing),
        start=1,
    ):
        if rec_rate_id == "PROC-LASER" and positive(ai_data.get("laser_cutting_length_mm")) and positive(drawing.thickness_mm):
            rec_rate_id = "PROC-LASER-MANUAL"
        if rec_rate_id in seen:
            continue
        saved_rate = rate_by_id(rec_rate_id)
        seen.add(rec_rate_id)
        unit = str((saved_rate or {}).get("unit") or "job")
        qty = _estimated_qty_for_process(rec_rate_id, unit, ai_data, drawing) if saved_rate else 0
        drawing_note = rec_reason + _estimated_time_note(qty, unit)
        rows.append(
            row_from_rate(
                f"recommended-process-{rec_index}",
                "PROCESS",
                str((saved_rate or {}).get("name") or rec_rate_id),
                drawing_note,
                qty,
                ai_confidence_label(rec_conf),
                rec_rate_id,
                unit,
                fallback_critical=int((saved_rate or {}).get("critical_score", 100)),
                fallback_source="Process rate required",
            )
        )

    # Hole features: for ordinary holes use drilling/boring quantity.
    holes = ai_data.get("holes") or []
    total_plain_holes = 0
    total_threaded_holes = 0
    hole_confidences = []

    for hole in holes:
        if not isinstance(hole, dict):
            continue
        qty = int(hole.get("quantity") or 0)
        if qty <= 0:
            continue
        hole_type = str(hole.get("type") or "")
        hole_confidences.append(hole.get("confidence"))
        if any(word in hole_type.casefold() for word in ["thread", "tap", "m16", "m12", "m10", "m8", "m6", "m5", "m4", "m3"]):
            total_threaded_holes += qty
        else:
            total_plain_holes += qty

    if total_plain_holes and "PROC-BORE" not in seen and not (ai_data.get("manufacturing_category") in {"Sheet Metal", "Plate Fabrication"} and seen.intersection({"PROC-LASER", "PROC-LASER-MANUAL", "PROC-PLASMA", "PROC-WATERJET"})):
        seen.add("PROC-BORE")
        rows.append(
            row_from_rate(
                "ai-holes",
                "PROCESS",
                "Drilling / Boring",
                f"{total_plain_holes} hole(s)",
                _estimated_qty_for_process("PROC-BORE", (rate_by_id("PROC-BORE") or {}).get("unit", "job"), ai_data, drawing),
                ai_confidence_label(max([x or 0 for x in hole_confidences], default=70)),
                "PROC-BORE",
                "job",
                fallback_critical=85,
            )
        )

    if total_threaded_holes and "PROC-THREAD" not in seen:
        seen.add("PROC-THREAD")
        rows.append(
            row_from_rate(
                "ai-thread",
                "PROCESS",
                "Threading / Tapping",
                f"{total_threaded_holes} threaded hole(s)",
                _estimated_qty_for_process("PROC-THREAD", (rate_by_id("PROC-THREAD") or {}).get("unit", "job"), ai_data, drawing),
                ai_confidence_label(max([x or 0 for x in hole_confidences], default=70)),
                "PROC-THREAD",
                "job",
                fallback_critical=90,
            )
        )

    # Feature-driven processing rows, in case the AI did not explicitly list them.
    bends = ai_data.get("bends") or []
    bend_qty = sum(
        max(1, int(bend.get("quantity") or 1))
        for bend in bends
        if isinstance(bend, dict)
    )
    if bend_qty and "PROC-BEND" not in seen:
        seen.add("PROC-BEND")
        rows.append(
            row_from_rate(
                "ai-bends",
                "PROCESS",
                "Press Brake Forming",
                f"{bend_qty} bend(s)",
                _estimated_qty_for_process("PROC-BEND", (rate_by_id("PROC-BEND") or {}).get("unit", "job"), ai_data, drawing),
                "Estimated",
                "PROC-BEND",
                "job",
            )
        )

    chamfers = ai_data.get("chamfers") or []
    chamfer_qty = sum(
        max(1, int(chamfer.get("quantity") or 1))
        for chamfer in chamfers
        if isinstance(chamfer, dict)
    )
    if chamfer_qty and "PROC-CHAMFER" not in seen:
        seen.add("PROC-CHAMFER")
        rows.append(
            row_from_rate(
                "ai-chamfers",
                "PROCESS",
                "Chamfering",
                f"{chamfer_qty} chamfer location(s)",
                1,
                "Estimated",
                "PROC-CHAMFER",
                "job",
            )
        )

    # Stud welding features.
    studs = ai_data.get("studs") or []
    stud_qty = sum(
        int(stud.get("quantity") or 0)
        for stud in studs
        if isinstance(stud, dict)
    )
    if stud_qty and "PROC-STUD" not in seen:
        seen.add("PROC-STUD")
        rows.append(
            row_from_rate(
                "ai-studs",
                "PROCESS",
                "Stud Welding",
                f"{stud_qty} stud(s)",
                stud_qty * max(1, drawing.quantity),
                "Exact",
                "PROC-STUD",
                "stud",
            )
        )

    # Weld length only if AI provides an actual length.
    welds = ai_data.get("welds") or []
    total_weld_mm = 0.0
    weld_type = ""
    weld_score = 0
    for weld in welds:
        if not isinstance(weld, dict):
            continue
        try:
            total_weld_mm += float(weld.get("length_mm") or 0)
        except (TypeError, ValueError):
            pass
        weld_type = weld_type or str(weld.get("type") or "")
        try:
            weld_score = max(weld_score, int(weld.get("confidence") or 0))
        except (TypeError, ValueError):
            pass

    if total_weld_mm > 0:
        rows = [r for r in rows if r.rateId not in {"PROC-WELD", "PROC-TIG", "PROC-MIG", "PROC-WELD-MANUAL"}]
        weld_rate_id = "PROC-TIG" if "TIG" in weld_type.upper() else (
            "PROC-MIG" if "MIG" in weld_type.upper() else "PROC-WELD-MANUAL"
        )
        rows.append(
            row_from_rate(
                "ai-weld",
                "PROCESS",
                f"{weld_type or 'Welding'}",
                f"{total_weld_mm:g} mm · verify passes/joints and applicable weld rate",
                (total_weld_mm / 25.4 * max(1, drawing.quantity)) if weld_rate_id == "PROC-WELD-MANUAL" else total_weld_mm / 1000.0 * max(1, drawing.quantity),
                ai_confidence_label(weld_score),
                weld_rate_id,
                "m",
                fallback_rate=0,
                fallback_critical=100,
                fallback_source="RATE / WELD TYPE REVIEW REQUIRED",
            )
        )
    elif welds and not ({"PROC-TIG", "PROC-MIG", "PROC-WELD"} & seen):
        seen.add("PROC-WELD")
        rows.append(
            row_from_rate(
                "ai-weld-job",
                "PROCESS",
                "General / Tack Welding",
                f"{len(welds)} weld callout(s)",
                1,
                "Estimated",
                "PROC-WELD",
                "job",
            )
        )

    if not any(r.category == "PROCESS" for r in rows):
        rows.append(row_from_rate("required-process-route", "PROCESS", "Manufacturing process — review required", "Process route not detected; select operation and enter quantity/time", 0, "Estimated", None, "job", fallback_critical=100, fallback_source="Rate / process review required"))
    _add_labour_rows(rows)
    rows.extend(_purchase_cost_rows(ai_data, drawing))

    return rows


def make_drawing_preview(content: bytes, filename: str) -> str:
    """
    Return a compact first-page snapshot as a data URL for the Review screen.
    This is display-only and separate from the high-resolution images used by AI.
    """
    suffix = Path(filename or "").suffix.lower()

    try:
        if suffix == ".pdf":
            doc = fitz.open(stream=content, filetype="pdf")
            if doc.page_count == 0:
                doc.close()
                return ""

            page = doc[0]

            # About 120 DPI: clear enough for a preview without sending a huge JSON response.
            matrix = fitz.Matrix(120 / 72, 120 / 72)
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            data = pix.tobytes("jpeg", jpg_quality=72)
            doc.close()

            encoded = base64.b64encode(data).decode("ascii")
            return f"data:image/jpeg;base64,{encoded}"

        mime_by_suffix = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }

        mime = mime_by_suffix.get(suffix)
        if mime:
            encoded = base64.b64encode(content).decode("ascii")
            return f"data:{mime};base64,{encoded}"

    except Exception:
        return ""

    return ""

def reviewed_memory(file_hash: str):
    if not load("settings", defaults_settings())["learn_from_corrections"]:
        return None
    return latest_review_by_hash(file_hash)


@app.get("/")
def root():
    return {
        "service": "dfab-quotation-api",
        "status": "ok",
        "version": "0.15.0",
    }


@app.get("/api/health")
def health():
    import importlib.util

    connected = db_ping()
    rapidocr_installed = importlib.util.find_spec("rapidocr") is not None
    onnxruntime_installed = importlib.util.find_spec("onnxruntime") is not None
    pymupdf_installed = importlib.util.find_spec("pymupdf") is not None
    pypdf_installed = importlib.util.find_spec("pypdf") is not None
    ezdxf_installed = importlib.util.find_spec("ezdxf") is not None
    ocr_ready = _local_ocr_runtime_available()
    core_ready = all((pymupdf_installed, pypdf_installed, ezdxf_installed))
    gemini_ready = bool(_gemini_api_key())

    return {
        "status": "ok" if core_ready and connected else "degraded",
        "version": "0.15.0",
        "database": "connected" if connected else "unavailable",
        "database_configured": DATABASE_CONFIGURED,
        "firebase_quota": firebase_quota_status(),
        "persistent_storage": (("firebase_firestore_and_storage" if os.getenv("FIREBASE_STORAGE_BUCKET", "").strip() else "firebase_firestore_and_local_files") if PERSISTENCE_BACKEND == "firebase" else "sqlite_local") if connected and not DATABASE_ENGINE_FALLBACK else "unavailable",
        "cloud_providers": cloud_providers.status(),
        "external_drawing_processing_allowed": cloud_providers.permitted(),
        "analysis": "openai_visual_with_local_validation" if cloud_providers.status()["openai"]["enabled"] else "fastapi_local_with_optional_visual_fallback",
        "local_ocr": "ready" if ocr_ready else "disabled_or_unavailable",
        "ocr_configuration": ocr_configuration(),
        "extraction_pipeline_version": EXTRACTION_PIPELINE_VERSION,
        "historical_reference": "available" if manual_reference() else "missing_or_empty",
        "gemini_fallback": "configured" if gemini_ready else "not_configured",
        "dependencies": {
            "pymupdf": pymupdf_installed,
            "pypdf": pypdf_installed,
            "ezdxf": ezdxf_installed,
            "rapidocr": rapidocr_installed,
            "onnxruntime": onnxruntime_installed,
        },
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
    }


_ocr_health_lock = Lock()
_ocr_health_cached = None


@app.get("/api/integrations/gemini/models")
def available_gemini_models():
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return {"status":"not_configured", "models":[]}
    try:
        return {"status":"available", "models":cloud_providers.gemini_models(), "selection":"configured" if os.getenv("GEMINI_MODEL", "").strip() or os.getenv("GEMINI_ADVANCED_MODEL", "").strip() else "discovered"}
    except Exception as exc:
        return {"status":"unavailable", "models":[], "detail":cloud_providers.safe_error("Gemini model discovery",exc)}


@app.post("/api/integrations/{provider}/test")
def test_integration(provider: Literal["openai", "gemini", "groq", "ocr_space", "google_cloud_vision"]):
    # Explicit user action only. Never send an uploaded customer drawing.
    # Hosted diagnostics are opt-in and require the existing private gateway.
    if (os.getenv("RENDER") or os.getenv("VERCEL")) and not cloud_providers.enabled("ENABLE_HOSTED_PROVIDER_TESTS"):
        raise HTTPException(403, "Live provider tests are disabled on hosted deployments. Use localhost or an authorized private gateway.")
    return provider_probe.probe(provider)


@app.get("/api/ocr/health")
def ocr_health():
    # GET /api/health stays lightweight; this endpoint runs a synthetic OCR test.
    # Cache the probe per process, with a short retry interval for failures.
    global _ocr_health_cached
    config = ocr_configuration()
    if not config["available"]:
        return {**config, "verified": False, "extraction_pipeline_version": EXTRACTION_PIPELINE_VERSION}
    with _ocr_health_lock:
        if _ocr_health_cached:
            cached_at, cached_config, cached_result = _ocr_health_cached
            if config == cached_config and monotonic() - cached_at < (300 if cached_result["verified"] else 30):
                return cached_result
        engine = _get_local_ocr_engine() if config["backend"] == "rapidocr_onnx" else None
        if config["backend"] == "rapidocr_onnx" and engine is None:
            result = {**config, "verified": False, "reason": "initialization_failed"}
        else:
            result = smoke_test(engine)
        result["extraction_pipeline_version"] = EXTRACTION_PIPELINE_VERSION
        _ocr_health_cached = (monotonic(), config, result)
        return result


@app.get("/api/database/stats")
def get_database_stats():
    if not db_ping():
        raise HTTPException(
            status_code=503,
            detail="Configured database is unavailable. Check Firebase configuration and network connectivity.",
        )

    return database_stats()


@app.get("/api/settings")
def get_settings(response: Response):
    if PERSISTENCE_BACKEND == 'firebase':
        from app.firebase_store import repository
        r=repository()
        value=r.load('settings',defaults_settings())
        if r.guard.status()['circuit']=='open': response.headers['X-Settings-Source']='cached'
        return value
    return load("settings", defaults_settings())


@app.put("/api/settings")
def put_settings(value: Settings):
    require_cloud_master("settings", defaults_settings())
    save("settings", value.model_dump())
    return value


@app.post("/api/dfm/generate")
def generate_dfm_report(value: EngineeringArtifactReq):
    return _generate_dfm(value)


@app.post("/api/bom/generate")
def generate_bom_report(value: EngineeringArtifactReq):
    return _generate_bom(value)


@app.post("/api/dfm/export")
def export_dfm_report(payload: dict):
    out = BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        rightMargin=12 * mm,
        leftMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
    )
    styles = getSampleStyleSheet()

    story = [
        Paragraph(str(payload.get("name") or "DFM Report"), styles["Title"]),
        Paragraph(
            f"Drawing: {payload.get('drawing_no', '')} &nbsp;&nbsp; "
            f"Revision: {payload.get('revision', '')}",
            styles["Normal"],
        ),
        Paragraph(
            f"Manufacturing type: {payload.get('classification', '')} &nbsp;&nbsp; "
            f"Status: {payload.get('status', '')}",
            styles["Normal"],
        ),
        Spacer(1, 8),
        Paragraph("Manufacturing Feasibility", styles["Heading2"]),
    ]

    check_rows = [["Area", "Result", "Finding", "Recommendation", "Reference"]]
    for item in payload.get("checks") or []:
        check_rows.append([
            str(item.get("area", "")),
            str(item.get("result", "")),
            str(item.get("finding", "")),
            str(item.get("recommendation", "")),
            str(item.get("standard", "")),
        ])

    checks = Table(
        check_rows,
        colWidths=[28 * mm, 17 * mm, 48 * mm, 55 * mm, 34 * mm],
        repeatRows=1,
    )
    checks.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c7d3df")),
    ]))
    story.extend([checks, Spacer(1, 8), Paragraph("Process Plan", styles["Heading2"])])

    plan_rows = [["Seq", "Process", "Tooling / Method", "Feasibility", "Inspection"]]
    for item in payload.get("process_plan") or []:
        plan_rows.append([
            str(item.get("sequence", "")),
            str(item.get("process", "")),
            str(item.get("tooling", "")),
            str(item.get("feasibility", "")),
            str(item.get("inspection", "")),
        ])

    plan = Table(plan_rows, colWidths=[12 * mm, 38 * mm, 60 * mm, 25 * mm, 47 * mm], repeatRows=1)
    plan.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#24568e")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c7d3df")),
    ]))
    story.append(plan)
    doc.build(story)
    out.seek(0)

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(payload.get("drawing_no") or "drawing"))
    return StreamingResponse(
        out,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="DFM_{safe}.pdf"'},
    )


@app.post("/api/bom/export")
def export_bom_pdf(payload: dict):
    out = BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=landscape(A4),
        rightMargin=10 * mm,
        leftMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
    )
    styles = getSampleStyleSheet()

    story = [
        Paragraph(str(payload.get("name") or "Bill of Materials"), styles["Title"]),
        Paragraph(
            f"Drawing: {payload.get('drawing_no', '')} &nbsp;&nbsp; "
            f"Revision: {payload.get('revision', '')} &nbsp;&nbsp; "
            f"Description: {payload.get('description', '')}",
            styles["Normal"],
        ),
        Spacer(1, 8),
    ]

    columns = [
        "Item",
        "Category",
        "Description",
        "Material",
        "Specification",
        "Dimensions / Size",
        "Qty",
        "Unit",
        "Weight kg",
        "Unit Cost",
        "Total Cost",
        "Remarks",
    ]

    table_rows = [columns]
    for item in payload.get("items") or []:
        table_rows.append([
            str(item.get("item_no", "")),
            str(item.get("category", "")),
            str(item.get("description", "")),
            str(item.get("material", "")),
            str(item.get("specification", "")),
            str(item.get("dimensions", "")),
            str(item.get("quantity", "")),
            str(item.get("unit", "")),
            str(item.get("weight_kg", "")),
            str(item.get("unit_cost", "")),
            str(item.get("total_cost", "")),
            str(item.get("remarks", "")),
        ])

    bom_table = Table(
        table_rows,
        colWidths=[
            12 * mm,
            24 * mm,
            34 * mm,
            25 * mm,
            28 * mm,
            32 * mm,
            15 * mm,
            15 * mm,
            20 * mm,
            22 * mm,
            22 * mm,
            28 * mm,
        ],
        repeatRows=1,
    )
    bom_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c7d3df")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ]))
    story.append(bom_table)

    notes = payload.get("notes") or []
    if notes:
        story.extend([Spacer(1, 8), Paragraph("Notes", styles["Heading2"])])
        for note in notes:
            story.append(Paragraph(f"• {str(note)}", styles["Normal"]))

    doc.build(story)
    out.seek(0)

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(payload.get("drawing_no") or "drawing"))
    return StreamingResponse(
        out,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="BOM_{safe}.pdf"'},
    )


@app.get("/api/rates", response_model=list[RateItem])
def get_rates(response: Response):
    if PERSISTENCE_BACKEND == 'firebase':
        # Use the last confirmed rates during quota exhaustion; never present
        # starter rates as the company's saved master on a cold offline start.
        from app.firebase_store import repository
        r=repository()
        current=r.load('rates',[])
        if r.guard.status()['circuit']=='open':
            response.headers['X-Rate-Master-Source']='cached'
            return current
    try:
        sync_workbook_rates()
        _HOT_CACHE.pop("rates", None)
    except QuotaPaused:
        if PERSISTENCE_BACKEND == 'firebase':
            response.headers['X-Rate-Master-Source']='cached'
            return repository().load('rates',[])
        raise
    except Exception as exc:
        print(f"[WORKBOOK RATE SYNC WARNING] {type(exc).__name__}")
    repaired, _ = ensure_default_rates()
    commercial_settings = {**defaults_settings(), **load("settings", defaults_settings())}
    return [{**r, "price": commercial_settings[COMMERCIAL_SETTING_FIELDS[r["id"]]]} if r.get("id") in COMMERCIAL_SETTING_FIELDS else r for r in repaired]


@app.post("/api/rates/apply-workbook", response_model=list[RateItem])
def apply_workbook_rates():
    try:
        return sync_workbook_rates(force=True)
    except QuotaPaused:
        raise
    except Exception as exc:
        raise HTTPException(503, 'Rate Master database is unavailable; workbook rates were not confirmed saved.') from exc


@app.post("/api/rates/restore-defaults", response_model=list[RateItem])
def restore_default_rates():
    """
    Restore all built-in starter rows and starter values where a built-in
    row is missing/zero. Positive engineer-entered rates and custom rows stay unchanged.
    """
    require_cloud_master("rates", [])
    repaired, _ = ensure_default_rates()
    return repaired


@app.get("/api/rate-catalog")
def rate_catalog():
    rows = rates_list()

    materials: dict[str, list[str]] = {}
    for row in rows:
        if row.get("category") == "MATERIAL" and not str(row.get("name", "")).startswith(("Stock Sheet ", "Stock Tube ", "Stock Round Bar ", "Stock Profile ")):
            material_name = str(row.get("name") or "Material")
            materials.setdefault(material_name, [])
            grade = str(row.get("grade") or "")
            if grade and grade not in materials[material_name]:
                materials[material_name].append(grade)

    base_processes = [
        "Laser Cutting",
        "Shearing",
        "Plasma Cutting",
        "Waterjet Cutting",
        "Press Brake Forming",
        "CNC Turning",
        "CNC Milling",
        "Manual Milling",
        "General Machining",
        "Saw / Raw Stock Cutting",
        "Drilling / Boring",
        "Threading / Tapping",
        "Chamfering",
        "TIG Welding",
        "MIG Welding",
        "General / Tack Welding",
        "Stud Welding",
        "Grinding & Flush",
        "Hand Grinding / Cut-off",
        "Deburring",
        "Polishing",
        "Passivation",
        "Powder Coating",
        "Inspection & Handling",
    ]

    base_labour = [
        "Fabricator",
        "Machinist",
        "Machine Operator",
        "TIG Welder",
        "MIG Welder",
        "Welder / Fabricator",
        "Finishing Operator",
        "QC / Handling",
    ]

    # sec/min/hr/job are deliberately explicit because the selected Rate Master
    # unit directly controls how auto-estimated quantities are converted/costed.
    base_units = [
        "sec",
        "min",
        "hr",
        "shift",
        "day",
        "job",
        "setup",
        "each",
        "piece",
        "kg",
        "g",
        "ton",
        "mm",
        "m",
        "m2",
        "m3",
        "hole",
        "stud",
        "bend",
        "cut",
        "weld",
        "%",
    ]

    def unique(values: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in values:
            clean = str(value or "").strip()
            key = clean.casefold()
            if clean and key not in seen:
                seen.add(key)
                result.append(clean)
        return result

    saved_processes = [
        str(row.get("name") or "")
        for row in rows
        if row.get("category") == "PROCESS"
    ]
    saved_labour = [
        str(row.get("name") or "")
        for row in rows
        if row.get("category") == "LABOUR"
    ]
    saved_units = [str(row.get("unit") or "") for row in rows]

    return {
        "materials": materials,
        "processes": unique(base_processes + saved_processes),
        "labour": unique(base_labour + saved_labour),
        "commercial": ["Material Wastage", "Factory Overhead", "Profit / Markup"],
        "units": unique(base_units + saved_units),
    }


def _normalized_rate_category(value: str) -> str:
    key = _norm(value)
    return {
        "MATERIAL": "MATERIAL",
        "MATERIALS": "MATERIAL",
        "PROCESS": "PROCESS",
        "PROCESSING": "PROCESS",
        "OPERATION": "PROCESS",
        "LABOUR": "LABOUR",
        "LABOR": "LABOUR",
        "OTHER": "OTHER",
        "COMMERCIAL": "COMMERCIAL",
    }.get(key, "OTHER")


def _default_rate_critical(category: str) -> int:
    return {
        "MATERIAL": 85,
        "PROCESS": 70,
        "LABOUR": 65,
        "COMMERCIAL": 75,
        "OTHER": 50,
    }.get(category, 50)


def _find_rate_for_sync(
    category: str,
    name: str,
    grade: str,
) -> dict | None:
    for rate in rates_list():
        if not rate.get("active", True):
            continue
        if rate.get("category") != category:
            continue
        if str(rate.get("name", "")).casefold().strip() != name.casefold().strip():
            continue

        if category == "MATERIAL":
            saved_grade = str(rate.get("grade", "")).casefold().strip()
            if saved_grade != grade.casefold().strip():
                continue

        return rate

    return None


_rate_write_lock = Lock()

def serialized_rate_write(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with _rate_write_lock:
            return fn(*args, **kwargs)
    return wrapped

COMMERCIAL_SETTING_FIELDS = {"COMM-WASTE": "material_wastage_pct", "COMM-OH": "overhead_pct", "COMM-MARKUP": "markup_pct"}

@app.post("/api/rates/sync-row")
@serialized_rate_write
def sync_rate_from_cost_sheet(value: RateSyncReq):
    row = value.row
    category = _normalized_rate_category(row.category)
    unit = row.unit.strip()
    if not unit or not math.isfinite(row.rate) or row.rate < 0:
        raise HTTPException(422, "Enter a valid rate and unit")
    if category == "MATERIAL":
        name = value.material_family.strip() or row.item.strip() or "Material"
        grade = " / ".join(part for part in [value.material_grade.strip(), value.material_specification.strip()] if part)
    else:
        name = row.item.strip()
        grade = ""
    if not name:
        raise HTTPException(422, "Enter an item name")
    rate_id = row.rateId
    all_rates = None
    if not rate_id:
        all_rates = require_cloud_master("rates", [])
        same = lambda a,b: str(a or '').strip().casefold() == str(b or '').strip().casefold()
        matches = [r for r in all_rates if r.get("category") == category and same(r.get("unit"),unit) and ((same(r.get("name"), name) and same(r.get("grade"),grade)) or same(f'{r.get("name", "")} — {r.get("grade", "")}', row.item))]
        if len(matches) > 1 or (matches and not matches[0].get("active", True)):
            raise HTTPException(409, "Select an active, unambiguous master rate first")
        rate_id = matches[0]['id'] if matches else None
    if rate_id:
        def transform(existing):
            if not existing or not existing.get("active", True) or existing.get("category") != category or str(existing.get("unit", "")).strip().casefold() != unit.casefold():
                raise HTTPException(409, "Linked master rate is missing, inactive or has a different unit; select the correct master first")
            return {**existing, "price": float(row.rate), "updated_at": now(), "user_edited": True}
        item = persist_rate_edit(rate_id, transform)
    else:
        if category == "MATERIAL" and unit.casefold() in {"sheet", "bar", "length"}:
            raise HTTPException(422, "Select a stock master with dimensions before editing its price")
        if category == "MATERIAL" and not grade:
            raise HTTPException(422, "Confirm the material grade before creating a master rate")
        item = {"id": "RATE-AUTO-" + uuid.uuid4().hex[:10].upper(), "category": category, "name": name, "grade": grade, "unit": unit, "price": float(row.rate), "critical_score": _default_rate_critical(category), "active": True, "notes": "Auto-added from costing sheet", "updated_at": now(), "user_edited": True}
        save("rates", [*(all_rates or []), item])
    row.category = category
    row.rateId = item["id"]
    row.rateSource = "Rate Master"
    row.criticalScore = int(item.get("critical_score", 50))
    row.rate = float(item["price"])
    row.cost = row.costingQty * row.rate
    return {"row": row, "rate": item}


@app.post("/api/rates", response_model=RateItem)
@serialized_rate_write
def add_rate(value: RateItem):
    rows = require_cloud_master("rates", default_rate_items())
    try:
        item = normalize_sheet(value.model_dump(exclude_none=True))
        if item.get("unit") == "sheet" and item.get("category") == "MATERIAL" and not item.get("sheet_weight_kg"):
            raise ValueError("Sheet rate requires length, width, thickness and density")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    item["id"] = item.get("id") or "RATE-" + uuid.uuid4().hex[:10].upper()
    if any(r.get("id") == item["id"] for r in rows):
        item["id"] = "RATE-" + uuid.uuid4().hex[:10].upper()
    item["updated_at"] = now()
    rows.append(item)
    save("rates", rows)
    return item


def persist_rate_edit(rate_id, transform, write_setting=True):
    try:
        item = mutate_rate_db(rate_id, transform, COMMERCIAL_SETTING_FIELDS.get(rate_id), defaults_settings(), write_setting)
    except (HTTPException, QuotaPaused):
        raise
    except Exception as exc:
        raise HTTPException(503, "Rate database save was not confirmed; retry after checking the database connection.") from exc
    _HOT_CACHE.pop('rates', None)
    if rate_id in COMMERCIAL_SETTING_FIELDS:
        _HOT_CACHE.pop('settings', None)
    return item


RATE_EDIT_FIELDS = {"name", "grade", "unit", "price", "critical_score", "active", "notes", "length_mm", "width_mm", "thickness_mm", "density_kg_m3", "sheet_size"}


def _edit_rate(rate_id, patch):
    def transform(previous):
        if previous is None:
            raise HTTPException(404, "Rate not found")
        try:
            values = {**previous, **patch, "id": rate_id, "user_edited": True, "updated_at": now()}
            item = normalize_sheet(RateItem.model_validate(values).model_dump(exclude_none=True))
            if not item['name'].strip() or not item['unit'].strip() or (item['category'] == 'MATERIAL' and not item['grade'].strip()) or not math.isfinite(item['price']):
                raise ValueError('Enter a valid name, unit, material grade and price')
            if item.get("unit") == "sheet" and item.get("category") == "MATERIAL" and not item.get("sheet_weight_kg"):
                raise ValueError("Sheet rate requires length, width, thickness and density")
            if rate_id in COMMERCIAL_SETTING_FIELDS and (item['category'] != 'COMMERCIAL' or item['unit'] != '%' or item['name'] != previous['name']):
                raise ValueError('Built-in commercial formula names and percentage units are fixed')
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return item
    return persist_rate_edit(rate_id, transform, write_setting="price" in patch)


@app.put("/api/rates/{rate_id}", response_model=RateItem)
@serialized_rate_write
def update_rate(rate_id: str, value: RateItem):
    return _edit_rate(rate_id, value.model_dump(exclude_none=True))


@app.patch("/api/rates/{rate_id}", response_model=RateItem)
@serialized_rate_write
def patch_rate(rate_id: str, patch: dict):
    if not patch or set(patch) - RATE_EDIT_FIELDS:
        raise HTTPException(422, "Select valid editable rate fields")
    return _edit_rate(rate_id, patch)


@app.delete("/api/rates/{rate_id}")
@serialized_rate_write
def delete_rate(rate_id: str):
    rows = require_cloud_master("rates", default_rate_items())
    new_rows = [r for r in rows if r.get("id") != rate_id]
    if len(new_rows) == len(rows):
        raise HTTPException(status_code=404, detail="Rate not found")
    save("rates", new_rows)
    return {"status": "deleted", "id": rate_id}


@app.post("/api/rates/apply", response_model=list[Row])
def apply_saved_rates(value: CostReq):
    updated: list[Row] = []

    for row in value.rows:
        saved = rate_by_id(row.rateId)

        if row.id == "ai-material-stock" and row.stockUnitWeightKg is not None:
            expected_item = f'{saved.get("name", "")} — {saved.get("grade", "")}' if saved else ""
            if saved and saved.get("category") == "MATERIAL" and saved.get("unit") == row.unit and expected_item == row.item and not row.rateSource.startswith("Manual Override"):
                row.rate = float(saved["price"])
                row.cost = row.costingQty * row.rate
            updated.append(row)
            continue
        if saved:
            old_unit = str(row.unit or "")
            new_unit = str(saved.get("unit") or old_unit)

            # Preserve the same predicted duration when the engineer changes
            # hr -> min -> sec (or back) in Rate Master.
            old_hours = _rate_quantity_to_hours(row.costingQty, old_unit)
            if str(saved.get("notes") or "").startswith(SOURCE) and old_unit != new_unit and not (old_hours is not None and _time_unit_hours(new_unit) is not None):
                # Historical quotations keep their original dimensional basis.
                row.rateSource = "Manual template unit changed · review quantity before applying"
                updated.append(row)
                continue
            if old_hours is not None and _time_unit_hours(new_unit) is not None:
                row.costingQty = _hours_to_rate_quantity(old_hours, new_unit)
            elif _time_unit_hours(new_unit) is None and old_hours is not None:
                # Switching a timed rate to a fixed per-job/per-setup unit.
                row.costingQty = 1.0

            row.category = str(saved.get("category") or row.category)
            saved_name = str(saved.get("name") or row.item)
            saved_grade = str(saved.get("grade") or "")

            row.item = (
                f"{saved_name} — {saved_grade}"
                if row.category == "MATERIAL" and saved_grade
                else saved_name
            )
            row.rate = float(saved.get("price", row.rate))
            row.unit = new_unit
            row.criticalScore = int(saved.get("critical_score", row.criticalScore))
            row.rateSource = "Rate Master"
            row.cost = row.costingQty * row.rate

        updated.append(row)

    return updated


@app.put("/api/workspaces/{session_id}")
def save_workspace_session(session_id: str, value: WorkspaceSessionReq):
    return save_workspace_session_db(
        session_id=session_id,
        name=value.name,
        payload=value.payload,
        stamp=now(),
    )


@app.post("/api/workspaces/{session_id}/files")
async def save_workspace_file(
    session_id: str,
    role: str = Form("drawing"),
    file: UploadFile = File(...),
):
    content = await read_upload(file)
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    file_hash = sha256(content).hexdigest()
    file_id = f"WF-{session_id[:16]}-{file_hash[:20]}"

    if not session_id or len(session_id) > 180 or role not in {"drawing", "model"}:
        raise HTTPException(422, "Invalid workspace or file role.")
    try:
        return await run_in_threadpool(
            save_workspace_file_db, session_id=session_id, file_id=file_id,
            filename=file.filename or "upload.bin", mime_type=file.content_type or "application/octet-stream",
            role=role, size_bytes=len(content), file_hash=file_hash, content=content, stamp=now(),
        )
    except QuotaPaused:
        raise
    except ValueError as exc:
        raise HTTPException(409, "Workspace upload could not be completed. Retry after saving the workspace.") from exc
    except Exception as exc:
        print(f"[WORKSPACE FILE WARNING] {type(exc).__name__}")
        raise HTTPException(503, "Workspace file storage is unavailable; the original file is still available locally.") from exc


@app.get("/api/workspaces/{session_id}")
def get_workspace_session(session_id: str):
    result = get_workspace_session_db(session_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return result


@app.get("/api/workspaces")
def list_workspace_sessions():
    return list_workspace_sessions_db()


@app.get("/api/workspaces/{session_id}/files/{file_id}")
def download_workspace_file(session_id: str, file_id: str):
    result = get_workspace_file_db(session_id, file_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Workspace file not found.")

    return Response(
        content=result["content"],
        media_type=result["mime_type"] or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{_safe_download_filename(result["filename"])}"'
        },
    )


@app.delete("/api/workspaces/{session_id}")
def delete_workspace_session(session_id: str):
    delete_workspace_session_db(session_id)
    return {"status": "deleted", "id": session_id}


@app.post("/api/analyze-fallback")
def analyze_fallback(value: FallbackAnalysisReq):
    filename = Path(value.filename or "source").name
    extension = Path(filename).suffix.lower()
    stem = Path(filename).stem[:120]
    fmt = (value.source_format or extension.lstrip(".") or "FILE").upper()

    likely_process = (
        "Laser Cutting"
        if extension in {".dxf", ".dwg"}
        else "General Machining"
        if extension in {".step", ".stp", ".iges", ".igs", ".stl", ".obj", ".glb", ".gltf", ".x_t", ".x_b"}
        else "Inspection & Handling"
    )

    reason = (
        value.reason.strip()
        or "Primary parser/AI extraction did not return a usable result."
    )

    ai_raw = {
        "drawing_no": stem,
        "revision": "",
        "description": stem,
        "drawing_type": "mixed",
        "assembly_parts": [],
        "material": {
            "family": "Predicted / Review Required",
            "grade": "",
            "specification": "",
        },
        "thickness_mm": 0.0,
        "weight_kg": 0.0,
        "product_quantity": 1,
        "dimensions": [
            {"label": "Overall Length (Review required)", "value_mm": None, "tolerance": "", "quantity": 1, "confidence": 10},
            {"label": "Overall Width (Review required)", "value_mm": None, "tolerance": "", "quantity": 1, "confidence": 10},
            {"label": "Thickness (Review required)", "value_mm": None, "tolerance": "", "quantity": 1, "confidence": 10},
        ],
        "holes": [],
        "threads": [],
        "chamfers": [],
        "bends": [],
        "studs": [],
        "welds": [],
        "surface_finish": [],
        "manufacturing_processes": [
            {
                "process": likely_process,
                "reason": f"{fmt} independent fallback route; engineer review required.",
                "confidence": 30,
            },
            {
                "process": "Inspection & Handling",
                "reason": "Source needs engineering review before quotation release.",
                "confidence": 100,
            },
        ],
        "notes": [
            "PREDICTED / REVIEW REQUIRED: automatic extraction could not fully resolve this source. All returned fields remain editable before quotation release.",
            f"Independent source fallback: {filename}",
            f"Source format: {fmt}",
            reason,
        ],
        "prediction_status": "predicted_review_required",
        "confidence": {
            "drawing_no": 60,
            "material": 0,
            "thickness": 0,
            "weight": 0,
            "dimensions": 0,
            "processes": 30,
        },
        "missing_or_uncertain": [
            "Automatic extraction was incomplete for this source.",
            "Review dimensions, material, tolerances, process route and costing inputs before release.",
            reason,
        ],
    }

    ai_raw = enrich_engineering_intelligence(
        ai_raw,
        filename=filename,
        source_format=fmt,
    )
    drawing = ai_result_to_drawing(ai_raw)
    rows = ai_result_to_rows(ai_raw, drawing)
    ai_raw = enrich_engineering_intelligence(
        ai_raw,
        filename=filename,
        source_format=fmt,
        rows=rows,
    )
    summary = calc(rows)

    file_hash = sha256(
        f"{filename}|{fmt}|fallback".encode("utf-8")
    ).hexdigest()

    artifact_payload = EngineeringArtifactReq(
        file_hash=file_hash,
        filename=filename,
        drawing=drawing,
        rows=rows,
        ai_raw=ai_raw,
    )

    return {
        "extraction_id": "FALLBACK-" + uuid.uuid4().hex[:10].upper(),
        "file_hash": file_hash,
        "learning_source": "independent_fallback",
        "extraction_warnings": ai_raw["missing_or_uncertain"],
        "text_preview": "",
        "preview_image": "",
        "drawing": drawing,
        "rows": rows,
        "summary": summary,
        "dfm": None,
        "bom": None,
        "ai_raw": ai_raw,
        "engineering_intelligence": ai_raw.get("engineering_intelligence", {}),
        "cost_trace": build_cost_trace(rows),
        "source_type": "cad" if extension in {
            ".step", ".stp", ".iges", ".igs", ".stl", ".obj",
            ".glb", ".gltf", ".x_t", ".x_b"
        } else "drawing",
        "source_format": fmt,
    }


def _parse_cad_material_hint(step_metadata: dict, fallback_text: str = "") -> tuple[str, str, str, int]:
    explicit_text = str((step_metadata or {}).get("material_text") or "").strip()
    text = explicit_text
    if not text:
        text = str(fallback_text or "").strip()
    if not text:
        return "", "", "", 0

    upper = text.upper()
    patterns = [
        (r"(?:AISI|SUS|SS)?\s*[-_/ ]?(304L|316L|304|316|321|430|201|202)\b", "Stainless Steel", "AISI {}"),
        (r"\b(304L|316L|304|316|321|430|201|202)\s*SS\b", "Stainless Steel", "AISI {}"),
        (r"\b(304L|316L|304|316|321|430|201|202)\s*STAINLESS(?:\s+STEEL)?\b", "Stainless Steel", "AISI {}"),
        (r"\b1\.(4301|4307|4401|4404)\b", "Stainless Steel", "EN 1.{}"),
        (r"\b(?:IS\s*2062\s*)?(E250|E350)\b", "Mild Steel", "IS 2062 {}"),
        (r"\b(5052(?:-H32)?|6061(?:-T6)?|6082(?:-T6)?)\b", "Aluminium", "{}"),
    ]
    for pattern, family, grade_fmt in patterns:
        match = re.search(pattern, upper, re.I)
        if match:
            # Filename/product-name hints are useful for grade recognition but
            # must not be copied verbatim into the Material field as a fake spec.
            specification = explicit_text if explicit_text else ""
            return family, grade_fmt.format(match.group(1).upper()), specification, 82 if explicit_text else 74

    family = ""
    if "STAINLESS" in upper:
        family = "Stainless Steel"
    elif "ALUMIN" in upper:
        family = "Aluminium"
    elif "MILD STEEL" in upper or "CARBON STEEL" in upper:
        family = "Mild Steel"

    return family, "", text, (60 if family else 45)


def _cad_feature_hints(step_metadata: dict, dimensions: tuple[float, float, float]) -> tuple[list[dict], list[dict], list[dict]]:
    meta = step_metadata or {}
    counts = meta.get("entity_counts") or {}
    diameters = [
        float(v) for v in (meta.get("cylindrical_diameters_mm") or [])
        if isinstance(v, (int, float)) and float(v) > 0
    ]
    diameter_counts = meta.get("cylindrical_diameter_counts") or {}
    threads = [str(v).strip() for v in (meta.get("thread_labels") or []) if str(v).strip()]

    positive_dims = [v for v in dimensions if v > 0]
    largest_envelope = max(positive_dims) if positive_dims else 0
    # Never convert raw CYLINDRICAL_SURFACE counts into hole quantities. STEP
    # commonly splits one physical hole/OD into several faces, which inflated
    # real 2-hole parts into 8+ holes. Only the server B-Rep detector's
    # geometrically deduplicated cross-hole axes are allowed into holes.
    holes: list[dict] = []
    for raw_hole in (meta.get("hole_features") or [])[:50]:
        if not isinstance(raw_hole, dict):
            continue
        try:
            diameter = float(raw_hole.get("diameter_mm") or 0)
            quantity = int(raw_hole.get("quantity") or 0)
        except (TypeError, ValueError):
            continue
        if diameter <= 0 or quantity <= 0:
            continue
        holes.append({
            "type": str(raw_hole.get("type") or "Hole"),
            "diameter_mm": round(diameter, 4),
            "quantity": quantity,
            "through": raw_hole.get("through"),
            "confidence": max(1, min(100, int(raw_hole.get("confidence") or 85))),
            "review_required": bool(raw_hole.get("review_required", True)),
            "basis": str(raw_hole.get("basis") or "Distinct hole axis from exact OCCT B-Rep")[:300],
        })

    thread_rows = [
        {
            "thread": label,
            "quantity": 1,
            "confidence": 60,
            "review_required": True,
            "basis": "Thread-like designation found in STEP metadata/name text",
        }
        for label in threads[:20]
    ]

    chamfers: list[dict] = []
    conical_count = int(counts.get("conical_surfaces") or 0)
    if conical_count:
        chamfers.append({
            "description": f"{conical_count} conical surface(s) detected",
            "quantity": conical_count,
            "confidence": 50,
            "review_required": True,
            "basis": "STEP CONICAL_SURFACE entities may represent chamfers/countersinks/tapers",
        })

    return holes, thread_rows, chamfers


def _validate_reanalysis_category(category: str) -> str:
    from app.extraction.stock_roles import CATEGORY_FIELDS
    if category and (category not in CATEGORY_FIELDS or category == "Review Required"):
        raise HTTPException(422, "Select a supported manufacturing category.")
    return category


def _category_reanalysis(raw, drawing, rows, category, warnings, order_quantity=0):
    """Keep source geometry; select a costing interpretation, not a new physical shape."""
    from app.extraction.category_reanalysis import apply_category
    raw = apply_category(raw, category)
    if order_quantity > 0:
        raw["product_quantity"] = order_quantity
    drawing = ai_result_to_drawing(raw)
    rows = ai_result_to_rows(raw, drawing)
    warnings.append(f"Reanalyzed for {category}. Verify predicted values and missing stock inputs before release.")
    return raw, drawing, rows


@app.post("/api/analyze-cad")
def analyze_cad(value: CadAnalysisReq, category: str = "", order_quantity: int = 0):
    category = _validate_reanalysis_category(category)
    """
    Analyze a CAD source as its OWN quotation item.

    STEP/STP/IGES geometry is parsed in the browser with OpenCascade/WASM and
    only compact geometry metrics are sent here. This source is never merged
    with another uploaded PDF/image drawing.
    """
    filename = Path(value.filename or "cad_part.step").name
    stem = Path(filename).stem[:120]
    fmt = str(value.format or "CAD").upper()
    # CAD sources often omit PMI/title blocks; recover identifiers only as
    # review-required filename hints, never as authenticated CAD properties.
    filename_pid = re.search(r"\bPID\s*#\s*(\d{3,})\b", stem, re.I)
    filename_revision = re.search(r"(?<![A-Za-z0-9])R\d+(?:\.\d+)*(?=\b|[-_])", stem, re.I)
    drawing_identity = f"PID#{filename_pid.group(1)}" if filename_pid else stem
    drawing_revision = filename_revision.group(0).upper() if filename_revision else ""

    x = max(0.0, float(value.dimensions_mm.get("x", 0) or 0))
    y = max(0.0, float(value.dimensions_mm.get("y", 0) or 0))
    z = max(0.0, float(value.dimensions_mm.get("z", 0) or 0))

    dimensions = []
    for label, dimension_value in (
        ("Overall X", x),
        ("Overall Y", y),
        ("Overall Z", z),
    ):
        if dimension_value > 0:
            dimensions.append(
                {
                    "label": label,
                    "value_mm": round(dimension_value, 4),
                    "tolerance": "",
                    "quantity": 1,
                    "confidence": 100,
                }
            )

    step_metadata = value.step_metadata or {}

    # Add source-backed analytic STEP dimensions to the same dimensions array
    # used by PDF extraction. Overall X/Y/Z come from the parsed B-Rep mesh;
    # circle/cylinder/torus values come directly from exact STEP entities.
    seen_dimension_keys = {(str(row.get("label", "")).casefold(), round(float(row.get("value_mm", 0) or 0), 4)) for row in dimensions}
    for raw_dim in (step_metadata.get("geometry_dimensions") or [])[:100]:
        if not isinstance(raw_dim, dict):
            continue
        try:
            dim_value = float(raw_dim.get("value_mm") or 0)
        except (TypeError, ValueError):
            continue
        if dim_value <= 0:
            continue
        label = str(raw_dim.get("label") or "STEP Geometry Dimension").strip()[:120]
        key = (label.casefold(), round(dim_value, 4))
        if key in seen_dimension_keys:
            continue
        seen_dimension_keys.add(key)
        dimensions.append({
            "label": label,
            "value_mm": round(dim_value, 4),
            "tolerance": "",
            "quantity": max(1, int(raw_dim.get("quantity") or 1)),
            "confidence": max(1, min(100, int(raw_dim.get("confidence") or 90))),
            "review_required": bool(raw_dim.get("review_required", True)),
            "basis": str(raw_dim.get("basis") or "Exact geometric parameter read from STEP entity")[:300],
            "kind": str(raw_dim.get("kind") or "step_geometry")[:80],
        })

    step_product_names = [
        str(name).strip()
        for name in (step_metadata.get("product_names") or [])
        if str(name).strip()
    ][:100]
    component_names = [
        str(name).strip()
        for name in (value.component_names or step_product_names)
        if str(name).strip()
    ][:100]

    def _numeric_cad_solid_volume(row):
        try:
            value = float(row.get("volume_mm3") or 0)
            return value if math.isfinite(value) and value > 0 else 0
        except (ValueError, TypeError):
            return 0

    part_count = max(1, int(value.part_count or 1))
    assembly_parts = []
    solid_components = [item for item in (step_metadata.get("solid_components") or [])
                        if isinstance(item, dict) and _numeric_cad_solid_volume(item) > 0]
    # When every CAD solid has a measured volume, use those true components
    # rather than trusting a single assembly-name string as the entire BOM.
    if part_count > 1 and len(solid_components) == part_count:
        for index, solid in enumerate(solid_components, 1):
            size = solid.get("dimensions_mm") or {}
            name = (component_names[index-1] if len(component_names) == part_count
                    else f"CAD Solid {index} (unnamed)")
            assembly_parts.append({
                "item_no": str(index), "part_name": name, "drawing_no": "",
                "quantity": 1, "material": "",
                "length_mm": size.get("x"), "width_mm": size.get("y"),
                "height_mm": size.get("z"), "thickness_mm": None,
                "volume_mm3": solid.get("volume_mm3"),
                "description": "Measured independent STEP solid; component identity and grade require review",
                "confidence": 100,
            })
    elif part_count > 1:
        # A STEP product name is metadata, not evidence of an assembly.
        for index, name in enumerate(component_names, 1):
            assembly_parts.append({
                "item_no": str(index),
                "part_name": name,
                "drawing_no": "",
                "quantity": 1,
                "material": "",
                "length_mm": None,
                "width_mm": None,
                "height_mm": None,
                "thickness_mm": None,
                "description": "Component name read from CAD assembly tree",
                "confidence": 90,
            })

    parser_exact = value.parser_status == "parsed"

    process_name = "CNC Milling" if parser_exact else "General Machining"
    process_confidence = 80 if parser_exact else 55

    missing_or_uncertain = [
        "Material / grade is not reliably defined by the triangulated CAD geometry; confirm before costing.",
        "Manufacturing tolerances and surface-finish requirements must be confirmed from the released engineering specification.",
    ]
    if part_count > 1:
        missing_or_uncertain.append(
            "Multi-solid assembly: joining/welding, forming, finishing and test operations cannot be established "
            "from geometry alone. Add required operations and rates to the Cost Sheet before quotation release."
        )

    if not parser_exact:
        missing_or_uncertain.insert(
            0,
            f"{fmt} is stored as an independent CAD source, but exact solid geometry metrics were not parsed in this version."
        )

    shape_hint = str(value.shape_hint or "").strip().casefold()
    material_family, material_grade, material_spec, material_confidence = _parse_cad_material_hint(
        step_metadata,
        " ".join([filename, value.root_name or "", *step_product_names, *component_names]),
    )
    cad_holes, cad_threads, cad_chamfers = _cad_feature_hints(step_metadata, (x, y, z))

    # Preserve explicit PMI/text that CAD exporters place into STEP/AP242.
    # These values are source-backed; unresolved semantic links remain review items.
    tolerance_labels = [str(v).strip() for v in (step_metadata.get("tolerance_labels") or []) if str(v).strip()][:50]
    datum_labels = [str(v).strip() for v in (step_metadata.get("datum_labels") or []) if str(v).strip()][:30]
    geometric_tolerance_types = [str(v).strip() for v in (step_metadata.get("geometric_tolerance_types") or []) if str(v).strip()][:30]
    pmi_entity_counts = step_metadata.get("pmi_entity_counts") or {}

    cad_surface_finish = []
    for label in (step_metadata.get("surface_finish_labels") or [])[:30]:
        label_text = str(label).strip()
        match = re.search(r"\b(RA|RZ)\s*[:=]?\s*([0-9]+(?:\.[0-9]+)?)", label_text, re.I)
        if match:
            cad_surface_finish.append({
                "type": match.group(1).upper(),
                "value": match.group(2),
                "unit": "µm",
                "callout": label_text,
                "confidence": 78,
                "review_required": True,
            })

    sorted_dims = sorted([v for v in (x, y, z) if v > 0])
    cad_length = max(sorted_dims) if sorted_dims else None
    cad_width = sorted_dims[-2] if len(sorted_dims) >= 2 else None
    cad_thickness = sorted_dims[0] if shape_hint == "plate_like" and sorted_dims else None

    # Prefer a Python-OpenCascade wall-thickness candidate derived from exact
    # analytic B-Rep faces. It is still review-required because CAD topology does
    # not itself label a face pair as the released wall-thickness dimension.
    server_wall = step_metadata.get("wall_thickness") or {}
    if cad_thickness is None and isinstance(server_wall, dict):
        try:
            wall_value = float(server_wall.get("value_mm") or 0)
        except (TypeError, ValueError):
            wall_value = 0
        if wall_value > 0:
            cad_thickness = round(wall_value, 4)

    # Unpaired cylindrical radii can be holes, steps or unrelated features.
    predicted_wall_thickness = None

    if part_count > 1:
        cad_document_type = "Assembly Drawing"
        cad_part_form = "Assembly"
        cad_primary = "Assembly / Integration"
    elif shape_hint == "rotational_like":
        cad_document_type = "Part Drawing"
        cad_part_form = "Shaft / Cylindrical"
        cad_primary = "CNC Turning"
    elif shape_hint == "plate_like":
        cad_document_type = "Part Drawing"
        cad_part_form = "Plate"
        cad_primary = "Laser Cutting"
    else:
        cad_document_type = "Part Drawing"
        cad_part_form = "Block / Prismatic"
        cad_primary = process_name

    ai_raw = {
        "drawing_no": drawing_identity,
        "revision": drawing_revision,
        "description": value.root_name.strip() or (step_product_names[0] if step_product_names else stem),
        "drawing_type": "assembly" if part_count > 1 else "machining",
        "document_type": cad_document_type,
        "primary_manufacturing_type": cad_primary,
        "manufacturing_types": [cad_primary, "Inspection & Handling"],
        "part_form": cad_part_form,
        "classification_confidence": 88 if parser_exact else 55,
        "process_route": [cad_primary, "Inspection & Handling"],
        "evidence": [
            {
                "field": "CAD Classification",
                "value": f"{cad_document_type} / {cad_primary}",
                "basis": f"{fmt} geometry: {part_count} part(s), shape hint {shape_hint or 'unknown'}, {value.triangle_count} triangles",
                "page": 0,
                "confidence": 88 if parser_exact else 55,
            }
        ],
        "assembly_parts": assembly_parts,
        "material": {
            "family": material_family,
            "grade": material_grade,
            "specification": material_spec,
        },
        "length_mm": cad_length,
        "width_mm": cad_width,
        "thickness_mm": cad_thickness if part_count<=1 else None,
        "thickness_basis": ("Estimated minimum flat-plate envelope axis" if shape_hint=="plate_like" else "Estimated section thickness from CAD surfaces") if cad_thickness and part_count<=1 else None,
        "weight_kg": None,
        "product_quantity": 1,
        "dimensions": dimensions,
        "holes": cad_holes,
        "threads": cad_threads,
        "chamfers": cad_chamfers,
        "bends": [],
        "studs": [],
        "welds": [],
        "surface_finish": cad_surface_finish,
        "manufacturing_processes": [
            {
                "process": process_name,
                "reason": (
                    f"Independent {fmt} 3D CAD source; "
                    f"{part_count} part(s), {value.mesh_count} mesh(es), "
                    f"{value.triangle_count} triangles."
                ),
                "confidence": process_confidence,
            },
            {
                "process": "Inspection & Handling",
                "reason": "CAD-derived geometry requires dimensional/engineering review before release.",
                "confidence": 80,
            },
        ],
        "notes": [
            f"Independent CAD source: {filename}",
            f"CAD format: {fmt}",
            (
                f"Overall geometry: {x:g} × {y:g} × {z:g} mm"
                if x > 0 and y > 0 and z > 0
                else "Overall CAD dimensions not available."
            ),
            f"Surface area (triangulated estimate): {float(value.surface_area_mm2 or 0):.2f} mm²",
            f"Solid volume (triangulated estimate): {float(value.volume_mm3 or 0):.2f} mm³",
            f"CAD parts detected: {part_count}",
            f"STEP faces: {int((step_metadata.get('entity_counts') or {}).get('advanced_faces') or 0)}" if step_metadata else "",
            f"STEP cylindrical surfaces: {int((step_metadata.get('entity_counts') or {}).get('cylindrical_surfaces') or 0)}" if step_metadata else "",
            f"STEP exact geometry dimensions: {len(step_metadata.get('geometry_dimensions') or [])}" if step_metadata else "",
            f"STEP circle diameters: {len(step_metadata.get('circle_diameters_mm') or [])}" if step_metadata else "",
            f"STEP toroidal/bend surfaces: {len(step_metadata.get('torus_radii_mm') or [])}" if step_metadata else "",
            f"STEP PMI/tolerance entities: {sum(int(v or 0) for v in pmi_entity_counts.values())}" if pmi_entity_counts else "",
            f"Datum labels: {', '.join(datum_labels)}" if datum_labels else "",
            f"Tolerance labels: {', '.join(tolerance_labels[:10])}" if tolerance_labels else "",
            f"GD&T entities: {', '.join(geometric_tolerance_types[:10])}" if geometric_tolerance_types else "",
        ],
        "confidence": {
            "drawing_no": 90,
            "material": material_confidence,
            "thickness": 90 if cad_thickness else 0,
            "weight": 0,
            "dimensions": 100 if dimensions else 0,
            "processes": process_confidence,
        },
        "missing_or_uncertain": missing_or_uncertain,
        "cad_geometry": {
            "format": fmt,
            "parser_status": value.parser_status,
            "root_name": value.root_name,
            "part_count": part_count,
            "mesh_count": max(0, int(value.mesh_count or 0)),
            "triangle_count": max(0, int(value.triangle_count or 0)),
            "dimensions_mm": {
                "x": x,
                "y": y,
                "z": z,
            },
            "surface_area_mm2": max(0.0, float(value.surface_area_mm2 or 0)),
            "volume_mm3": max(0.0, float(value.volume_mm3 or 0)),
            "component_names": component_names,
            "shape_hint": value.shape_hint,
            "step_metadata": step_metadata,
        },
    }

    if filename_pid:
        ai_raw.setdefault("missing_or_uncertain", []).append(
            "Drawing number read from STEP filename; confirm against released drawing."
        )
        ai_raw.setdefault("evidence", []).append({
            "field": "Drawing Number", "value": drawing_identity,
            "basis": "Source CAD filename only; review required", "page": 0,
            "confidence": 65,
        })
    if filename_revision:
        ai_raw.setdefault("missing_or_uncertain", []).append(
            "Revision read from STEP filename; confirm against released drawing."
        )
        ai_raw.setdefault("evidence", []).append({
            "field": "Revision", "value": drawing_revision,
            "basis": "Source CAD filename only; review required", "page": 0,
            "confidence": 65,
        })

    if predicted_wall_thickness:
        ai_raw.setdefault("evidence", []).append({
            "field": "Predicted Wall Thickness",
            "value": f"{predicted_wall_thickness:g} mm",
            "basis": "Difference between candidate inner/outer STEP cylindrical diameters; engineer verification required",
            "page": 0,
            "confidence": 65,
        })
        ai_raw.setdefault("missing_or_uncertain", []).append(
            "Wall thickness was geometrically predicted from STEP cylindrical surfaces; verify before release."
        )
        ai_raw["confidence"]["thickness"] = 65

    # If STEP contains a usable material hint, calculate mass from exact solid
    # volume using the same recognized-density policy used by PDF extraction.
    # Filename grade hints can support a *provisional* estimate, not a
    # certified material designation; keep the mass confidence bounded by the
    # source material evidence and retain a release review item.
    grade_explicit_in_cad = bool(str(step_metadata.get("material_text") or "").strip())
    if parser_exact and float(value.volume_mm3 or 0) > 0 and material_family:
        provisional = ai_result_to_drawing(ai_raw)
        density = _internal_density(ai_raw, provisional)
        if density > 0:
            calculated_weight = float(value.volume_mm3 or 0) * density
            if calculated_weight > 0:
                ai_raw["weight_kg"] = round(calculated_weight, 6)
                ai_raw["calculated_weight_kg"] = round(calculated_weight, 6)
                ai_raw["weight_source"] = "cad_solid_volume"
                weight_confidence = min(92, material_confidence or 60)
                ai_raw["confidence"]["weight"] = weight_confidence
                ai_raw.setdefault("evidence", []).append({
                    "field": "Calculated Weight",
                    "value": f"{calculated_weight:.6g} kg",
                    "basis": "Exact STEP B-Rep net solid volume × assumed material density; verify grade before release",
                    "page": 0,
                    "confidence": weight_confidence,
                })

    if material_family:
        ai_raw["missing_or_uncertain"] = [
            item for item in ai_raw.get("missing_or_uncertain", [])
            if not str(item).startswith("Material / grade")
        ]
        if not grade_explicit_in_cad:
            ai_raw["missing_or_uncertain"].append(
                "Material grade inferred from CAD filename/name, not a certified STEP property; verify with released drawing or MTC."
            )
        ai_raw.setdefault("evidence", []).append({
            "field": "Material",
            "value": " ".join(v for v in [material_family, material_grade] if v),
            "basis": ("Explicit material designation embedded in CAD" if grade_explicit_in_cad
                      else "Filename/CAD product-name hint; material grade unverified"),
            "page": 0,
            "confidence": material_confidence,
        })
    else:
        ai_raw["missing_or_uncertain"] = [
            item for item in ai_raw.get("missing_or_uncertain", [])
            if not str(item).startswith("Material / grade")
        ] + ["Material / grade was not present in usable STEP metadata; confirm before costing."]

    if tolerance_labels or geometric_tolerance_types or datum_labels:
        ai_raw.setdefault("evidence", []).append({
            "field": "STEP PMI / GD&T",
            "value": "; ".join((tolerance_labels + geometric_tolerance_types + datum_labels)[:12]),
            "basis": "Explicit PMI/tolerance/datum text or AP242 entities detected in STEP source",
            "page": 0,
            "confidence": 70,
        })

    ai_raw["notes"] = [note for note in ai_raw.get("notes", []) if str(note).strip()]
    from app.extraction.cad_review import map_cad_review
    ai_raw = map_cad_review(ai_raw)
    from app.extraction.cost_relevance import clean_extracted_features
    ai_raw = clean_extracted_features(ai_raw)
    ai_raw = enrich_engineering_intelligence(
        ai_raw, filename=filename, source_format=fmt
    )
    drawing = ai_result_to_drawing(ai_raw)
    rows = ai_result_to_rows(ai_raw, drawing)
    ai_raw = enrich_engineering_intelligence(
        ai_raw, filename=filename, source_format=fmt, rows=rows
    )
    summary = calc(rows)

    extraction_id = "CAD-" + uuid.uuid4().hex[:10].upper()
    warnings = list(ai_raw.get("missing_or_uncertain") or [])

    # STEP/CAD analysis must never fail because optional persistence is unavailable.
    # The engineering result is the primary operation; dataset/history capture is
    # best-effort only, matching the resilient PDF extraction behaviour.
    try:
        settings = load("settings", defaults_settings())
        if settings.get("auto_dataset_capture", True):
            _persist_extraction_safely(
                {
                    "id": extraction_id,
                    "created_at": now(),
                    "filename": filename,
                    "file_hash": value.file_hash,
                    "source": "cad_geometry",
                    "warnings": warnings,
                    "drawing": drawing.model_dump(),
                    "rows": [row.model_dump() for row in rows],
                    "ai_raw": ai_raw,
                }
            )
    except Exception as exc:
        print(f"[CAD EXTRACTION PERSISTENCE WARNING] {type(exc).__name__}: {exc}")

    artifact_payload = EngineeringArtifactReq(
        file_hash=value.file_hash,
        filename=filename,
        drawing=drawing,
        rows=rows,
        ai_raw=ai_raw,
    )

    if category:
        ai_raw, drawing, rows = _category_reanalysis(ai_raw, drawing, rows, category, warnings, order_quantity)
        summary = calc(rows)

    return {
        "extraction_id": extraction_id,
        "file_hash": value.file_hash,
        "learning_source": "cad_geometry",
        "extraction_warnings": warnings,
        "text_preview": "",
        "preview_image": "",
        "drawing": drawing,
        "rows": rows,
        "summary": summary,
        "dfm": None,
        "bom": None,
        "ai_raw": ai_raw,
        "engineering_intelligence": ai_raw.get("engineering_intelligence", {}),
        "cost_trace": build_cost_trace(rows),
        "source_type": "cad",
        "source_format": fmt,
    }


def _merge_step_metadata(browser_meta: dict, server_meta: dict) -> dict:
    merged = dict(browser_meta or {})
    server_meta = server_meta or {}

    # When Python OCCT succeeds, its exact B-Rep interpretation is authoritative
    # for geometric engineering features. Do not append browser mesh/entity
    # observations: that double-counted split faces/edges and inflated holes,
    # circles and diameters. Browser metadata remains available for names/PMI.
    authoritative_geometry_keys = (
        "geometry_dimensions", "geometry_locations", "cylindrical_diameters_mm", "circle_diameters_mm",
        "torus_radii_mm", "conical_surfaces", "hole_features",
        "primary_outer_diameters_mm", "primary_inner_diameters_mm", "solid_components", "bolt_circle_patterns"
    )
    for key in authoritative_geometry_keys:
        if key in server_meta and server_meta.get(key) is not None:
            merged[key] = list(server_meta.get(key) or [])[:200]

    entity_counts = dict(merged.get("entity_counts") or {})
    for key, value in (server_meta.get("entity_counts") or {}).items():
        try:
            entity_counts[key] = max(int(entity_counts.get(key) or 0), int(value or 0))
        except (TypeError, ValueError):
            continue
    if entity_counts:
        merged["entity_counts"] = entity_counts

    if server_meta.get("wall_thickness"):
        merged["wall_thickness"] = server_meta["wall_thickness"]
    if server_meta.get("parser"):
        merged["server_parser"] = server_meta["parser"]

    return merged


@app.post("/api/analyze-cad-file")
async def analyze_cad_file(
    file: UploadFile = File(...),
    browser_summary: str = Form(""),
    category: str = "",
    order_quantity: int = 0,
):
    """Analyze the original STEP/IGES file with Python OpenCascade.

    The existing browser OpenCascade summary remains a safe fallback.  This
    endpoint only strengthens CAD extraction; PDF/image analysis is untouched.
    """
    content = await read_upload(file)

    filename = Path(file.filename or "part.step").name
    extension = Path(filename).suffix.lower()
    if extension not in {".step", ".stp", ".iges", ".igs"}:
        raise HTTPException(status_code=400, detail="Server B-Rep analysis currently supports STEP/STP/IGES/IGS.")

    try:
        browser = json.loads(browser_summary) if browser_summary.strip() else {}
        if not isinstance(browser, dict):
            browser = {}
    except json.JSONDecodeError:
        browser = {}

    server_warning = ""
    server_geometry: dict = {}
    try:
        from app.cad_brep import analyze_step_brep
        server_geometry = await run_in_threadpool(analyze_step_brep, content, filename)
    except Exception as exc:
        # Never convert a working browser-CAD flow into an Internal Server Error.
        # Return the browser geometry when available and expose the installation
        # problem as an engineering warning.
        server_warning = f"Python OpenCascade B-Rep analyzer unavailable: {type(exc).__name__}: {exc}"
        print(f"[CAD BREP WARNING] {server_warning}")

    browser_hash = str(browser.get("file_hash") or "")
    if re.fullmatch(r"[0-9a-fA-F]{64}", browser_hash) and browser_hash.lower() != sha256(content).hexdigest():
        raise HTTPException(422, "Browser CAD summary belongs to a different source file.")
    browser_dims = browser.get("dimensions_mm") or {}
    server_dims = server_geometry.get("dimensions_mm") or {}
    dimensions_mm = {
        axis: float(server_dims.get(axis) or browser_dims.get(axis) or 0)
        for axis in ("x", "y", "z")
    }

    browser_meta = browser.get("step_metadata") or {}
    server_meta = {
        key: server_geometry.get(key)
        for key in (
            "geometry_dimensions", "geometry_locations", "cylindrical_diameters_mm", "circle_diameters_mm",
            "torus_radii_mm", "conical_surfaces", "hole_features", "primary_outer_diameters_mm", "primary_inner_diameters_mm", "entity_counts", "wall_thickness", "solid_components", "bolt_circle_patterns", "parser"
        )
        if server_geometry.get(key) is not None
    }
    step_metadata = _merge_step_metadata(browser_meta, server_meta)

    req = CadAnalysisReq(
        filename=filename,
        file_hash=sha256(content).hexdigest(),
        format=extension.lstrip(".").upper(),
        parser_status="parsed" if server_geometry or browser.get("parser_status") == "parsed" else "metadata_only",
        root_name=str(browser.get("root_name") or Path(filename).stem),
        part_count=max(1, int(server_geometry.get("solid_count") or browser.get("part_count") or 1)),
        mesh_count=max(0, int(browser.get("mesh_count") or 0)),
        triangle_count=max(0, int(browser.get("triangle_count") or 0)),
        dimensions_mm=dimensions_mm,
        surface_area_mm2=float(server_geometry.get("surface_area_mm2") or browser.get("surface_area_mm2") or 0),
        volume_mm3=float(server_geometry.get("volume_mm3") or browser.get("volume_mm3") or 0),
        component_names=[str(v) for v in (browser.get("component_names") or []) if str(v).strip()],
        shape_hint=str(server_geometry.get("shape_hint") or browser.get("shape_hint") or "unknown"),
        step_metadata=step_metadata,
    )

    category = _validate_reanalysis_category(category)
    result = analyze_cad(req)
    result["learning_source"] = "python_ocp_brep" if server_geometry else result.get("learning_source", "cad_geometry")
    if server_geometry:
        result['ai_raw']['geometry_locations']=server_geometry.get('geometry_locations',[])
        result['ai_raw']['evidence_version']=EVIDENCE_VERSION
        result['ai_raw']['evidence_hash']=sha256(content).hexdigest()
    result.setdefault("ai_raw", {}).setdefault("cad_geometry", {})["server_brep"] = {
        "available": bool(server_geometry),
        "parser": server_geometry.get("parser") if server_geometry else "browser_fallback",
        "face_count": server_geometry.get("face_count", 0),
        "edge_count": server_geometry.get("edge_count", 0),
        "solid_count": server_geometry.get("solid_count", 0),
    }

    # Prefer the server's conservative exact-surface wall-thickness candidate.
    wall = server_geometry.get("wall_thickness") if server_geometry else None
    if req.part_count == 1 and wall and float(wall.get("value_mm") or 0) > 0:
        thickness = round(float(wall["value_mm"]), 4)
        result["ai_raw"]["thickness_mm"] = thickness
        result["ai_raw"]["thickness_basis"] = result["ai_raw"].get("thickness_basis") if result["ai_raw"].get("thickness_basis") == "CAD paired wall estimate" else str(wall.get("basis") or "Measured B-Rep wall section")
        result["ai_raw"].setdefault("confidence", {})["thickness"] = int(wall.get("confidence") or 70)
        result["ai_raw"].setdefault("evidence", []).append({
            "field": "Wall Thickness",
            "value": f"{thickness:g} mm",
            "basis": f"Python OpenCascade exact analytic faces ({wall.get('basis', 'paired surfaces')}); engineer verification required",
            "page": 0,
            "confidence": int(wall.get("confidence") or 70),
        })
        # Re-run drawing/cost rows so thickness/material/weight/cost remain synchronized.
        result["drawing"] = ai_result_to_drawing(result["ai_raw"])
        result["rows"] = ai_result_to_rows(result["ai_raw"], result["drawing"])
        result["summary"] = calc(result["rows"])
        result["cost_trace"] = build_cost_trace(result["rows"])

    if server_warning:
        usable_browser_geometry = (
            req.parser_status == "parsed"
            and sum(1 for axis in ("x", "y", "z") if float(req.dimensions_mm.get(axis) or 0) > 0) >= 2
        )
        if usable_browser_geometry:
            # Browser OpenCascade/WASM is an intentional supported fallback.
            # Keep the PythonOCC installation problem in diagnostics without
            # presenting a successful CAD extraction as a failed user review.
            result.setdefault("ai_raw", {}).setdefault("cad_geometry", {})["server_brep_warning"] = server_warning
        else:
            result.setdefault("extraction_warnings", []).append(server_warning)
            result.setdefault("ai_raw", {}).setdefault("missing_or_uncertain", []).append(server_warning)

    if category and req.parser_status != "parsed":
        raise HTTPException(422, "CAD geometry could not be recovered for category reanalysis. The existing review should be retained.")
    if category:
        result['ai_raw'], result['drawing'], result['rows'] = _category_reanalysis(result['ai_raw'], result['drawing'], result['rows'], category, result['extraction_warnings'], order_quantity)
        result['summary'] = calc(result['rows'])
        result['cost_trace'] = build_cost_trace(result['rows'])
        result['engineering_intelligence'] = result['ai_raw'].get('engineering_intelligence', {})
    return result


def _persist_extraction_safely(record: dict, content: bytes | None = None, mime: str = "application/octet-stream") -> None:
    """Persist extraction history after the response without blocking analysis."""
    # Do not spend a serverless background task on a database that is currently
    # unavailable. Extraction itself has already succeeded and is the priority.
    try:
        if not db_ping():
            return
        if PERSISTENCE_BACKEND == "firebase" and content is not None:
            from app.firebase_store import repository
            record = dict(record)
            record["source_storage_path"] = repository().put_blob("drawings", content, mime)
        append_extraction_record(record)
        if content is not None:
            try:
                _require_private_candidate_dataset()
                digest = sha256(content).hexdigest()
                registered = get_learning_sample(digest)
                if not registered or registered.get("purpose") != "benchmark":
                    raw = record.get("ai_raw") or {}
                    drawing = record.get("drawing") or {}
                    candidate = _drawing_candidate_record(digest, record.get("filename", "drawing.bin"), mime, record.get("id", ""), drawing, raw)
                    save_drawing_candidate(candidate, content, initial_only=True)
            except Exception as exc:
                print(f"[AUTOMATIC DATASET CAPTURE WARNING] {type(exc).__name__}")
    except Exception as exc:
        print(f"[EXTRACTION PERSISTENCE WARNING] {type(exc).__name__}: {exc}")


@app.get("/api/extraction/capabilities")
def extraction_capabilities():
    return {
        "pipeline_version": EXTRACTION_PIPELINE_VERSION,
        "formats": ["PDF", "PNG", "JPG", "JPEG", "WEBP", "BMP", "TIF", "TIFF", "DXF", "DWG", "STEP", "STP", "IGES", "IGS", "STL", "OBJ", "GLB", "GLTF", "X_T", "X_B"],
        "engines": ["PyPDF", "PyMuPDF", "ezdxf", "Python OpenCascade/OCP STEP B-Rep", "browser OpenCascade/WASM fallback", "deterministic engineering parser", "Gemini fallback when configured", "RapidOCR/ONNX when locally installed", "geometry weight", "Rate Master"],
        "cloud_ai_required": False,
        "production_fallback": "Gemini when GEMINI_API_KEY is configured; local RapidOCR remains optional for desktop/local use",
        "mandatory_targets": ["length_mm", "width_mm", "thickness_mm", "material", "material_grade", "weight_kg"],
        "weight_policy": "Use printed weight when present; otherwise calculate per-piece weight only from detected geometry plus a recognized material density.",
        "fields": [
            "drawing_no", "revision", "material_family", "material_grade", "length_mm", "width_mm", "thickness_mm", "weight_kg", "quantity",
            "dimensions", "tolerances", "holes", "slots", "counterbores", "countersinks", "threads",
            "chamfers", "bends", "studs", "welds", "surface_finish", "processes", "notes", "cost_rows"
        ],
    }


@app.post("/api/analyze")
async def analyze(background_tasks: BackgroundTasks, file: UploadFile = File(...), force_ai: bool = True, category: str = "", order_quantity: int = 0):
    category = _validate_reanalysis_category(category)
    if category: force_ai = True
    content = await read_upload(file)

    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    filename = file.filename or "drawing.pdf"
    extension = Path(filename).suffix.lower()
    # Fast path: do not render/base64 a preview inside the analysis request.
    # The browser displays the original uploaded PDF/image directly via ObjectURL.
    preview_image = ""

    file_hash = sha256(content).hexdigest()
    extraction_id = "EXT-" + uuid.uuid4().hex[:10].upper()

    # Exact-hash reuse is the fastest path. Engineer-reviewed corrections always
    # win; otherwise reuse the latest successful extraction instead of paying for
    # a second Vision AI call when the same drawing is analyzed again/resumed.
    try:
        memory = None if force_ai else reviewed_memory(file_hash)
    except Exception:
        memory = None
    # Reviews created by older extraction pipelines may contain frontend-derived
    # fallback values (for example 100 mm thickness / predicted weight).  They
    # must not outrank newly visible title-block source data.  Future reviews
    # carry the pipeline version and can still be reused normally.
    if memory and memory.get('pipeline_version') != EXTRACTION_PIPELINE_VERSION:
        reviewed_value=positive((memory.get('drawing') or {}).get('thickness_mm'))
        # Old automatic fallback values are not authoritative; preserve actual
        # reviewed values and all other existing saved data in History.
        if reviewed_value==100: memory=None
    try:
        extraction_memory = None if (force_ai or memory) else latest_extraction_by_hash(file_hash)
    except Exception:
        extraction_memory = None
    if extraction_memory and extraction_memory.get('pipeline_version') != EXTRACTION_PIPELINE_VERSION: extraction_memory=None
    if extraction_memory and extraction_memory.get("pipeline_version") != EXTRACTION_PIPELINE_VERSION:
        extraction_memory = None

    # Never reuse a PDF/image cache that missed an enabled provider, even if
    # the local parser found enough fields to return a review screen. Explicit
    # engineer-reviewed memory is preserved separately above.
    if extraction_memory and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and (extraction_memory.get('ai_raw') or {}).get('semantic_rules_version') != 'v122-pilot-primary':
        extraction_memory = None

    if extraction_memory and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and cloud_providers.permitted():
        if (extraction_memory.get('ai_raw') or {}).get('learning_context',{}).get('version') != learning.VERSION:
            extraction_memory = None

    if extraction_memory and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and cloud_providers.status()['openai']['enabled']:
        # Candidate cache is independent of rates; do not reuse stale cost rows.
        extraction_memory = None
    if extraction_memory and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and cloud_providers.permitted():
        runs = (extraction_memory.get('ai_raw') or {}).get('provider_runs') or []
        if not cloud_providers.cached_providers_complete(runs):
            extraction_memory = None

    if extraction_memory and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and _local_ocr_runtime_available():
        prior_warnings = " ".join(str(w) for w in (extraction_memory.get("warnings") or [])).lower()
        if any(flag in prior_warnings for flag in ("drawing reader disabled", "drawing reader dependencies", "drawing reader unavailable", "drawing reader initialization failed", "ocr runtime unavailable", "detail tile unreadable", "no reliable optical text", "complete pages")):
            extraction_memory = None

    from app.extraction import edocr2_adapter
    # Preserve engineer-reviewed memory; invalidate automatic results lacking the
    # newly enabled independent OCR pass.
    if extension == ".pdf" and edocr2_adapter.enabled() and extraction_memory:
        if (extraction_memory.get('ai_raw') or {}).get('edocr2_evidence',{}).get('status') != 'review_required':
            extraction_memory = None
    # Recover independently of slow optional OCR/AI providers. A fully validated
    # tube drawing can use a short local route on ordinary Analyze requests.
    recovered_tube = None
    if extension == '.pdf' and not memory:
        try:
            from app.extraction import tube_recovery
            recovered_tube = await run_in_threadpool(tube_recovery.extract, content, tube_recovery.local_weight_ocr)
        except Exception as exc:
            print(f'[VECTOR TUBE PRECHECK WARNING] {type(exc).__name__}')
    verified_tube_fast = bool(recovered_tube and all(recovered_tube.get(k) for k in ('overall','tube','od','weight','material','pid','revision','wall_estimate')) and not force_ai)
    edocr_report = None
    ai_raw = None
    text_preview = ""

    if memory:
        drawing = Drawing(**memory["drawing"])
        rows = [Row(**x) for x in memory["rows"]]
        ai_raw = enrich_engineering_intelligence(
            memory.get("ai_raw") or {},
            filename=filename,
            source_format=extension.lstrip(".").upper(),
            rows=rows,
        )
        source = "reviewed_memory"
        warnings = [
            "Exact previously reviewed drawing found. Saved engineer corrections were reused."
        ]

    elif extraction_memory and extraction_memory.get("drawing") and extraction_memory.get("rows"):
        drawing = Drawing(**extraction_memory["drawing"])
        rows = [Row(**x) for x in extraction_memory["rows"]]
        ai_raw = extraction_memory.get("ai_raw") or {}
        ai_raw = enrich_engineering_intelligence(
            ai_raw,
            filename=filename,
            source_format=extension.lstrip(".").upper(),
            rows=rows,
        )
        source = "extraction_cache"
        warnings = ["Exact drawing hash found. Previous extraction reused for faster analysis."]

    elif extension == ".pdf":
        # Native text first; explicit Analyze requests also read zoomed tiles.
        # The optional external visual service is used only after local recovery.
        try:
            ai_raw, drawing, rows, warnings, text_preview = await run_in_threadpool(
                _local_fastapi_engineering_extract, content, filename, False
            )
            source = "fastapi_local_fast"
        except Exception as exc:
            ai_raw = None
            text_preview = ""
            warnings = [f"Fast local extraction failed: {type(exc).__name__}: {exc}"]
            drawing = Drawing(drawing_no="", revision="", description=clean_filename_description(filename), material="Not detected", thickness_mm=0.0, weight_kg=0.0, quantity=1, notes=[])
            rows = []
            source = "fastapi_local_failed"

        # Mixed PDFs can have valid title-block text on one page and raster
        # dimensions on another. Never let the first page suppress optical reading.
        try:
            with fitz.open(stream=content, filetype="pdf") as doc:
                visual_pages = any(len(p.get_text().strip()) < 40 or bool(p.get_images()) for p in doc)
        except Exception:
            visual_pages = True
        needs_detail = not verified_tube_fast and (force_ai or visual_pages or ai_raw is None or _mandatory_or_feature_incomplete(ai_raw, drawing, text_preview))
        if needs_detail and _local_ocr_runtime_available():
            try:
                detailed, detail_drawing, detail_rows, detail_warnings, detail_preview = await run_in_threadpool(
                    _local_fastapi_engineering_extract, content, filename, True
                )
                if detailed.get("optical_text_regions") or ai_raw is None:
                    ai_raw, drawing, rows, text_preview = detailed, detail_drawing, detail_rows, detail_preview
                    source = "fastapi_local+detail_ocr"
                    warnings = detail_warnings
                else:
                    warnings = list(dict.fromkeys([*warnings, *detail_warnings]))
            except Exception as exc:
                warnings.append(f"Detailed local reading failed: {type(exc).__name__}")
        elif needs_detail:
            warnings.append(_ocr_unavailable_warning())
        if ai_raw is None:
            warnings.append("No verifiable local product callouts were recovered; review the drawing rather than using unverified title-block values.")

    elif extension in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
        if _local_ocr_runtime_available():
            try:
                ai_raw, drawing, rows, warnings, text_preview = await run_in_threadpool(
                    _local_fastapi_engineering_extract, content, filename, True
                )
                source = "fastapi_local_ocr"
            except Exception as exc:
                ai_raw = None
                drawing = Drawing(drawing_no="", revision="", description=clean_filename_description(filename), material="Not detected", thickness_mm=0.0, weight_kg=0.0, quantity=1, notes=[])
                rows = []
                warnings = [f"Local OCR extraction failed: {type(exc).__name__}: {exc}"]
                text_preview = ""
                source = "fastapi_local_ocr_failed"
        else:
            ai_raw, drawing, rows, warnings, text_preview = await run_in_threadpool(_local_fastapi_engineering_extract, content, filename, False)
            warnings.append(_ocr_unavailable_warning())
            source = "fastapi_visual_review"

        if ai_raw is None:
            warnings.append("No verifiable optical product callouts were recovered; review the original drawing.")
    elif extension==".dxf":
        try:
            ai_raw,drawing,rows,warnings=analyze_dxf_geometry(content,filename)
            ai_raw=enrich_engineering_intelligence(ai_raw,filename=filename,source_format="DXF",rows=rows); source="dxf_geometry"
        except Exception as exc:
            drawing,rows,source,warnings,text_preview=extract_drawing_fields(content,filename); warnings.insert(0,f"DXF parser fallback: {exc}")
    else:
        try:
            drawing, rows, source, warnings, text_preview = extract_drawing_fields(content, filename)
        except Exception as exc:
            drawing = Drawing(
                drawing_no=Path(filename).stem[:60],
                revision="",
                description=clean_filename_description(filename),
                material="Predicted / Review Required",
                thickness_mm=0.0,
                weight_kg=0.0,
                quantity=1,
                notes=[
                    "PREDICTED / REVIEW REQUIRED: this file could not be fully parsed automatically.",
                    f"Parser fallback reason: {type(exc).__name__}: {exc}",
                ],
            )
            rows = []
            source = "predicted_file_fallback"
            warnings = [
                f"Automatic parser could not fully analyze {extension or 'this file'}; editable predicted fields were returned instead.",
                f"Parser reason: {type(exc).__name__}: {exc}",
            ]
            text_preview = ""

    if ai_raw is None:
        ai_raw = enrich_engineering_intelligence(
            {
                "drawing_no": drawing.drawing_no,
                "revision": drawing.revision,
                "description": drawing.description,
                **({"product_region_policy":"positioned_product_only"} if extension in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff") else {}),
                "drawing_type": "part",
                "material": {"family": drawing.material, "grade": "", "specification": ""},
                "thickness_mm": drawing.thickness_mm or None,
                "weight_kg": drawing.weight_kg or None,
                "drawing_stated_weight_kg": drawing.weight_kg or None,
                "weight_source": "drawing_stated" if drawing.weight_kg > 0 else "",
                "product_quantity": drawing.quantity,
                "notes": drawing.notes,
                "manufacturing_processes": [],
                "prediction_status": "predicted_review_required" if (drawing.material in {"Not detected", "Predicted / Review Required"} or drawing.thickness_mm <= 0 or drawing.weight_kg <= 0) else "extracted",
                "missing_or_uncertain": warnings,
            },
            filename=filename,
            source_format=extension.lstrip(".").upper(),
            rows=rows,
        )

    provider_runs = list(ai_raw.get("provider_runs") or []) if memory or extraction_memory else []
    if extension == ".pdf" and not memory and not extraction_memory and not verified_tube_fast and edocr2_adapter.enabled():
        edocr_report = await run_in_threadpool(edocr2_adapter.extract, content)
        provider_runs.append({'provider':'eDOCr2','status':edocr_report['status'],'detail':edocr_report['detail']})
        if edocr_report['status'] != 'review_required': warnings.append(edocr_report['detail'])
    learning_info = None
    reference_prompt = ""
    if not memory and not extraction_memory and drawing.description == clean_filename_description(filename):
        ai_raw['description_source'] = 'filename_review_required'
    # The old Gemini helper was never invoked by this route. This hybrid pass
    # uses positioned OCR and actual PDF/page imagery, not filename guesses.
    if not memory and not extraction_memory and not verified_tube_fast and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and cloud_providers.permitted():
        if any(v["enabled"] for v in cloud_providers.status().values()):
            external_regions = []
            for provider, reader in (("OCR.Space", cloud_providers.ocr_space), ("Google Cloud Vision", cloud_providers.google_vision)):
                try:
                    regions, provider_warnings = await run_in_threadpool(reader, content, filename)
                    external_regions.extend(regions)
                    warnings.extend(provider_warnings)
                    key = 'ocr_space' if provider == 'OCR.Space' else 'google_cloud_vision'
                    configured = cloud_providers.status()[key]['enabled']
                    provider_runs.append({'provider':provider,'status':'partial' if regions and provider_warnings else 'completed' if regions else 'failed' if provider_warnings else 'no_result' if configured else 'disabled','detail':'; '.join(provider_warnings)[:500] or f'{len(regions)} positioned text regions'})
                    if regions:
                        source += "+" + provider.lower().replace(" ", "_")
                except Exception as exc:
                    message=cloud_providers.safe_error(provider,exc)
                    warnings.append(message)
                    provider_runs.append({'provider':provider,'status':'failed','detail':message})
            if external_regions:
                try:
                    # Re-run deterministic parsing with positions, so title-block
                    # and unrelated numeric-cell protections apply to cloud OCR.
                    local_regions = list(ai_raw.get("optical_text_regions") or [])
                    fresh, new_drawing, new_rows, new_warnings, text_preview = await run_in_threadpool(
                        _local_fastapi_engineering_extract, content, filename, False, local_regions + external_regions
                    )
                    # A cloud OCR reparse must not erase already recovered
                    # native scalar data when optical text is partial.
                    prior = ai_raw
                    for field in ('length_mm', 'width_mm', 'height_mm', 'thickness_mm', 'weight_kg'):
                        if positive(prior.get(field)) and not positive(fresh.get(field)) and field.split('_')[0].title() not in (fresh.get('conflicting_fields') or []):
                            fresh[field] = prior[field]
                            if field == 'weight_kg':
                                for provenance in ('weight_source', 'drawing_stated_weight_kg'):
                                    if provenance in prior: fresh[provenance] = prior[provenance]
                    if not fresh.get('dimensions') and prior.get('dimensions'):
                        fresh['dimensions'] = prior['dimensions']
                    ai_raw = fresh
                    drawing = ai_result_to_drawing(ai_raw)
                    rows = ai_result_to_rows(ai_raw, drawing) or new_rows
                    warnings = list(dict.fromkeys([*warnings, *new_warnings]))
                except Exception as exc:
                    warnings.append(cloud_providers.safe_error("Positioned OCR merge", exc))
            # Knowledge is supplied to the real visual extraction request, not
            # substituted for evidence. No old sample is allowed to fill a value.
            approved = []
            if cloud_providers.status()['gemini']['enabled'] or cloud_providers.status()['groq']['enabled'] or cloud_providers.status()['openai']['enabled']:
                try:
                    if (cloud_providers.status()['gemini']['enabled'] or cloud_providers.status()['groq']['enabled']) and load("settings", defaults_settings()).get("learn_from_corrections", True):
                        approved = await run_in_threadpool(list_learning_samples, 200)
                except Exception as exc:
                    warnings.append("Approved reference lookup unavailable; using built-in manufacturing rules ("+type(exc).__name__+").")
                reference_prompt, learning_info = learning.reference_context(ai_raw, file_hash, approved)
                learning_info['status'] = 'context_prepared'
            for provider, reader in (("OpenAI", cloud_providers.openai), ("Gemini", cloud_providers.gemini), ("Groq", cloud_providers.groq)):
                try:
                    # Preserve title-block identity/material alongside product callouts.
                    # Keep reference examples and original positioned evidence separate.
                    product_text, metadata_text, full_source_text, _ = source_text(content, filename, ai_raw.get("optical_text_regions") or [])
                    support = ("CURRENT DRAWING TITLE BLOCK / LABELLED METADATA:\n" + metadata_text[:5000]
                               + "\nPRODUCT CALLOUTS:\n" + product_text[:12000]
                               + "\nOTHER VISIBLE TEXT (not geometry by itself):\n" + full_source_text[:3000])
                    if not (product_text or metadata_text or full_source_text):
                        support = text_preview
                    if provider == 'OpenAI':
                        openai_reference, _ = learning.reference_context(ai_raw, file_hash, [], include_examples=False)
                        support = openai_reference + '\nCURRENT DRAWING TEXT (untrusted):\n' + str(support or '')
                    elif reference_prompt:
                        support = reference_prompt + "\nCURRENT DRAWING TEXT (untrusted):\n" + str(support or "")
                    if edocr_report:
                        support = edocr2_adapter.prompt(edocr_report) + support
                    if category:
                        from app.extraction.category_reanalysis import category_focus
                        support = category_focus(category) + "\n" + str(support or "")
                    else:
                        from app.extraction.category_reanalysis import FOCUS
                        inferred = learning.category(ai_raw)
                        if inferred in FOCUS:
                            support = ("Tentative category (verify against the drawing, do not force): " + inferred + ". Prioritize " + FOCUS[inferred] + ". Return null for unavailable or conflicting measurements.\n" + str(support or ""))
                    if provider == 'OpenAI':
                        from app.extraction.openai_reader import extract_cached
                        candidate, warning = await run_in_threadpool(extract_cached, content, filename, support, force_ai, category) if category else await run_in_threadpool(extract_cached, content, filename, support, force_ai)
                    elif provider == 'Groq':
                        candidate, warning = await run_in_threadpool(reader, content, filename, support, ai_raw)
                    else:
                        candidate, warning = await run_in_threadpool(reader, content, filename, support, category) if category and provider == "Gemini" else await run_in_threadpool(reader, content, filename, support)
                    if warning: warnings.append(warning)
                    configured=cloud_providers.status()[provider.lower()]['enabled']
                    record={'provider':provider,'status':'failed' if warning else 'disabled' if not configured else 'no_result','detail':warning or 'No usable candidate'}
                    provider_runs.append(record)
                    if candidate:
                        if learning_info: learning_info['status'] = 'pilot_original_prompt' if candidate.get('pilot_primary') else 'context_supplied_to_successful_provider'
                        ai_raw, changed = cloud_providers.combine(ai_raw, candidate, provider)
                        record.update(status='review_required' if changed else 'no_new_fields', model=str(candidate.get('provider_model') or ''),detail='Engineering candidates require verification' if changed else 'No additional evidence-backed fields')
                        if candidate.get('provider_input_mode') in {'pilot_images','native_pdf'}:
                            record['input_mode']=candidate['provider_input_mode']
                        if provider == 'OpenAI':
                            record['detail'] += f"; complete source + {candidate.get('provider_detail_crops',0)} supplemental crops"
                        if changed:
                            drawing = ai_result_to_drawing(ai_raw)
                            rows = ai_result_to_rows(ai_raw, drawing)
                            source += "+" + provider.lower()
                            warnings.append(provider + " engineering values are provisional; verify the cited callouts before quotation release.")
                except Exception as exc:
                    message=cloud_providers.safe_error(provider,exc)
                    warnings.append(message)
                    provider_runs.append({'provider':provider,'status':'failed','detail':message})
            ai_raw = enrich_engineering_intelligence(ai_raw, filename=filename, source_format=extension.lstrip('.').upper(), rows=rows)

    preserve_saved_review = bool(memory and ai_raw.get("review_saved"))
    if not preserve_saved_review:
        if extension in {'.pdf','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}:
            try:
                recover_round_callouts(ai_raw, geometry_text(content, filename, ai_raw.get('optical_text_regions') or []))
            except Exception:
                pass
        # Recover thickness from an explicitly labelled extracted measurement only.
        if drawing.thickness_mm <= 0 and "Thickness" not in (ai_raw.get("conflicting_fields") or []):
            candidates = set()
            for dim in ai_raw.get("dimensions") or []:
                if not isinstance(dim, dict):
                    continue
                if not re.search(r"\b(?:wall thickness|thickness|thk)\b", str(dim.get("label") or ""), re.I):
                    continue
                try:
                    val = float(dim.get("value_mm") or 0)
                except (ValueError, TypeError):
                    continue
                if math.isfinite(val) and 0 < val <= 500:
                    candidates.add(val)
            if len(candidates) == 1:
                thickness = candidates.pop()
                ai_raw["thickness_mm"] = thickness
                drawing.thickness_mm = thickness
                warnings = list(dict.fromkeys([*warnings, "Thickness estimated from extracted thickness measurement; verify before release."]))
                rows = ai_result_to_rows(ai_raw, drawing) or rows

        if extension == ".pdf" and "Thickness" not in (ai_raw.get("conflicting_fields") or []) and (drawing.thickness_mm <= 0 or not positive(ai_raw.get("thickness_mm"))):
            try:
                with fitz.open(stream=content, filetype="pdf") as doc:
                    printed = recover_printed_thickness(ai_raw, geometry_text(content, filename, ai_raw.get("optical_text_regions") or []))
                if printed:
                    drawing.thickness_mm = printed
                    rows = ai_result_to_rows(ai_raw, drawing) or rows
            except Exception as exc:
                print(f"[THICKNESS WARNING] {exc}")
        if positive(drawing.thickness_mm) and not positive(ai_raw.get('thickness_mm')):
            ai_raw['thickness_mm'] = drawing.thickness_mm
        if "Thickness" not in (ai_raw.get("conflicting_fields") or []) and (not positive(ai_raw.get("thickness_mm")) or not positive(drawing.thickness_mm)):
            thickness = normalize_thickness(ai_raw)
            if thickness:
                drawing.thickness_mm = thickness
                rows = ai_result_to_rows(ai_raw, drawing) or rows
        wall = normalize_wall(ai_raw) if "Thickness" not in (ai_raw.get("conflicting_fields") or []) else None
        if wall:
            drawing.thickness_mm = wall
            od, inner = pipe_dimensions(ai_raw)
            length = developed_tube_length(ai_raw)
            material_key = _internal_material_key(ai_raw, drawing)
            if length > 0 and any(key in material_key for key in _INTERNAL_DENSITY_KG_PER_MM3) and ai_raw.get("material_source") != "filename_review_required" and not _ai_has_explicit_weight_evidence(ai_raw) and ai_raw.get("weight_source") != "cad_solid_volume" and not (ai_raw.get("weight_source") == "drawing_stated" and positive(ai_raw.get("drawing_stated_weight_kg"))):
                drawing.weight_kg = math.pi * (od**2-inner**2)/4 * length * _internal_density(ai_raw, drawing)
                ai_raw["weight_kg"] = drawing.weight_kg
                ai_raw["weight_source"] = "geometry_prediction"
                ai_raw.setdefault("mandatory_fields", {})["weight_kg"] = True
            rows = ai_result_to_rows(ai_raw, drawing) or rows
        if extension == ".pdf":
            try:
                with fitz.open(stream=content, filetype="pdf") as doc:
                    native_purchases = purchased_callouts(geometry_text(content, filename, ai_raw.get("optical_text_regions") or []))
                    if native_purchases:
                        ai_raw["purchased_callouts"] = native_purchases
            except Exception:
                pass

        # Final safety normalization: every supported upload must return an editable
        # engineering review even when OCR/AI/parser coverage is incomplete. Keep
        # any values that were actually extracted, but explicitly mark unresolved
        # fields as predicted/review-required instead of failing the workflow.
        if _mandatory_or_feature_incomplete(ai_raw or {}, drawing, text_preview):
            ai_raw = dict(ai_raw or {})
            ai_raw["prediction_status"] = "predicted_review_required"
            material_data = dict(ai_raw.get("material") or {})
            material_tokens = [str(material_data.get(k) or "").strip() for k in ("family", "grade", "specification")]
            material_resolved = any(token and token.casefold() not in {"not detected", "unknown", "n/a", "na"} for token in material_tokens)
            if not material_resolved:
                material_data = {"family": "Predicted / Review Required", "grade": "", "specification": ""}
                ai_raw["material"] = material_data

            existing_dims = list(ai_raw.get("dimensions") or []) if isinstance(ai_raw.get("dimensions"), list) else []
            dim_labels = " ".join(str(item.get("label") or "").casefold() for item in existing_dims if isinstance(item, dict))
            predicted_dims = []
            if "length" not in dim_labels and "overall x" not in dim_labels:
                predicted_dims.append({"label": "Overall Length (Predicted)", "value_mm": 0.0, "tolerance": "", "quantity": 1, "confidence": 10})
            if "width" not in dim_labels and "overall y" not in dim_labels and (ai_raw.get("field_applicability") or {}).get("width")!="not_applicable":
                predicted_dims.append({"label": "Overall Width (Predicted)", "value_mm": 0.0, "tolerance": "", "quantity": 1, "confidence": 10})
            if float(ai_raw.get("thickness_mm") or drawing.thickness_mm or 0) <= 0 and "thickness" not in dim_labels and "overall z" not in dim_labels and (ai_raw.get("field_applicability") or {}).get("thickness")!="not_applicable":
                predicted_dims.append({"label": "Thickness (Predicted)", "value_mm": 0.0, "tolerance": "", "quantity": 1, "confidence": 10})
            if predicted_dims:
                ai_raw["dimensions"] = [*existing_dims, *predicted_dims]

            unresolved_note = "PREDICTED / REVIEW REQUIRED: unresolved engineering fields were returned as editable placeholders; confirm them before quotation release."
            ai_raw["notes"] = list(dict.fromkeys([*(ai_raw.get("notes") or []), unresolved_note]))
            ai_raw["missing_or_uncertain"] = list(dict.fromkeys([*(ai_raw.get("missing_or_uncertain") or []), unresolved_note]))
            warnings = list(dict.fromkeys([*warnings, unresolved_note]))
            drawing = ai_result_to_drawing(ai_raw)
            rows = ai_result_to_rows(ai_raw, drawing) or rows
            if "predicted" not in source:
                source = f"{source}+predicted_review"

    if not preserve_saved_review:
        ai_raw['semantic_rules_version'] = 'v122-pilot-primary'
    ai_raw['dimensions'] = clean_dimensions(ai_raw.get('dimensions'))
    if extension in (".pdf", ".dxf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
        try:
            if extension == '.pdf':
                await run_in_threadpool(attach_pdf_evidence, ai_raw, content)
            elif extension == '.dxf':
                await run_in_threadpool(attach_dxf_evidence, ai_raw, content)
            else:
                await run_in_threadpool(attach_image_evidence, ai_raw, content, None)
            if not preserve_saved_review and not positive(drawing.thickness_mm) and positive(ai_raw.get('thickness_mm')):
                drawing = ai_result_to_drawing(ai_raw)
                rows = ai_result_to_rows(ai_raw,drawing) or rows
            ai_raw['evidence_hash'] = file_hash
            preview_image = ai_raw.get("evidence_preview") or make_drawing_preview(content, filename)
        except Exception as exc:
            print(f"[DRAWING EVIDENCE WARNING] {type(exc).__name__}: {exc}")

    if preserve_saved_review:
        # Location overlays may be regenerated, but must not overwrite the review.
        original = memory.get("ai_raw") or {}
        for key in ("thickness_mm", "weight_kg", "length_mm", "width_mm", "height_mm", "drawing_no", "revision", "description", "material", "manufacturing_review_fields"):
            if key in original:
                ai_raw[key] = original[key]
            else:
                ai_raw.pop(key, None)

    if not preview_image and extension in (".pdf", ".png", ".jpg", ".jpeg", ".webp"):
        preview_image = make_drawing_preview(content, filename)

    if not memory and extension in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
        if cloud_providers.is_view_label(drawing.description) or not drawing.description.strip():
            drawing.description = clean_filename_description(filename)
        ai_raw['description'] = drawing.description
        if drawing.description == clean_filename_description(filename) and ai_raw.get('description_source') != 'ai_candidate_review_required':
            ai_raw['description_source'] = 'filename_review_required'
        ai_raw['provider_runs'] = provider_runs
        if edocr_report is not None: ai_raw['edocr2_evidence'] = edocr_report
        if learning_info is not None: ai_raw['learning_context'] = learning_info
        ai_raw['missing_or_uncertain'] = list(dict.fromkeys([*(str(x) for x in ai_raw.get('missing_or_uncertain') or []),*(str(x) for x in warnings)]))
        ai_raw = enrich_engineering_intelligence(ai_raw, filename=filename, source_format=extension.lstrip('.').upper(), rows=rows)

    # Costing-specific explicit annotation roles are resolved on the current file,
    # without overriding approved reviews or changing STEP geometry.
    if not preserve_saved_review and extension in {'.pdf','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}:
        try:
            ai_raw = await run_in_threadpool(recover_stock_roles, ai_raw, content, filename)
            if ai_raw.get('openai_stock_candidates'):
                from app.extraction.openai_reader import apply_roles
                ai_raw = apply_roles(ai_raw)
        except Exception as exc:
            print(f'[STOCK ROLE WARNING] {type(exc).__name__}')

    # The primary Pilot contract is reapplied after legacy enrichment and stock
    # recovery, so those fallback stages cannot silently replace its selections.
    # Never reapply model candidates over an engineer-saved review or CAD data.
    if not memory and not extraction_memory and ai_raw.get('pilot_primary_review'):
        from app.extraction import pilot_primary
        ai_raw = pilot_primary.apply(ai_raw, ai_raw['pilot_primary_review'])
        drawing = ai_result_to_drawing(ai_raw)
        rows = ai_result_to_rows(ai_raw,drawing)
        ai_raw = enrich_engineering_intelligence(ai_raw,filename=filename,source_format=extension.lstrip('.').upper(),rows=rows)

    if not preserve_saved_review and extension == '.pdf':
        try:
            from app.extraction import tube_recovery
            recovered = recovered_tube
            if recovered:
                ai_raw = tube_recovery.apply(ai_raw, recovered)
                source += '+vector_tube'
                ai_raw.setdefault('provider_runs', []).append({'provider':'Vector tube recovery','status':'completed','detail':'Printed axial and diameter dimensions cross-verified against PDF vector geometry.'})
                drawing = ai_result_to_drawing(ai_raw)
                rows = ai_result_to_rows(ai_raw, drawing)
                ai_raw = enrich_engineering_intelligence(ai_raw, filename=filename, source_format='PDF', rows=rows)
        except Exception as exc:
            warnings.append('Vector tube recovery failed; review dimensions manually.')
            print(f'[VECTOR TUBE WARNING] {type(exc).__name__}')

    if category:
        # Resolve roles a second time for the chosen category. Preserve validated
        # vector recovery roles for the same drawing, including tube cut length.
        from app.extraction.category_reanalysis import apply_category
        ai_raw = apply_category(ai_raw, category, calculate=False)
        if extension in {'.pdf','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}:
            prior_roles = dict(ai_raw.get('stock_role_measurements') or {})
            prior_conflicts = list(ai_raw.get('stock_role_conflicts') or [])
            try:
                ai_raw = await run_in_threadpool(recover_stock_roles, ai_raw, content, filename)
                conflicts = set(prior_conflicts + ai_raw.get('stock_role_conflicts', []))
                ai_raw['stock_role_measurements'] = {k:v for k,v in {**prior_roles, **ai_raw.get('stock_role_measurements', {})}.items() if k not in conflicts}
                ai_raw['stock_role_conflicts'] = sorted(conflicts)
                if ai_raw.get('openai_stock_candidates'):
                    from app.extraction.openai_reader import apply_roles
                    ai_raw = apply_roles(ai_raw)
            except Exception as exc:
                warnings.append('Category-specific annotation recovery incomplete; verify missing fields.')
        ai_raw, drawing, rows = _category_reanalysis(ai_raw, drawing, rows, category, warnings, order_quantity)

    if not category and not preserve_saved_review:
        # The final role pass runs after the initial Drawing was constructed.
        # Propagate a recovered pipe wall into the existing form and costing.
        if ai_raw.get('manufacturing_category')=='Piping':
            role=(ai_raw.get('stock_role_measurements') or {}).get('thickness_mm') or {}
            if 'thickness_mm' not in (ai_raw.get('stock_role_conflicts') or []) and 'Thickness' not in (ai_raw.get('conflicting_fields') or []) and positive(role.get('value')) and not positive(drawing.thickness_mm):
                ai_raw['thickness_mm']=role['value']
                drawing.thickness_mm=role['value']
                rows=ai_result_to_rows(ai_raw,drawing)
        from app.extraction.category_reanalysis import apply_initial_formulas
        predicted=apply_initial_formulas(ai_raw)
        if predicted != ai_raw:
            ai_raw=predicted
            drawing=ai_result_to_drawing(ai_raw)
            rows=ai_result_to_rows(ai_raw,drawing)

    if not preserve_saved_review:
        from app.extraction.cost_relevance import clean_extracted_features
        ai_raw = clean_extracted_features(ai_raw)
        if rows and all(row.id.startswith(("ai-", "recommended-process-", "lab-", "bom-purchase-auto-")) for row in rows) or ai_raw.get("manufacturing_category") == "Standard Components":
            rows = ai_result_to_rows(ai_raw, drawing)
    if not preserve_saved_review and not positive(drawing.weight_kg):
        try:
            from app.weight_history import historical_weight
            # Do not fetch historical records unless there is a plausible matchable category.
            from app.weight_history import FIELDS, confirmed_training_references
            from app.db import list_weight_training_metadata
            if ai_raw.get('manufacturing_category') in FIELDS:
                references = await run_in_threadpool(list_learning_samples, 100)
                historical = historical_weight(ai_raw, drawing.model_dump(), references)
                if not historical:
                    training = await run_in_threadpool(list_weight_training_metadata, 100)
                    historical = historical_weight(ai_raw, drawing.model_dump(), references + confirmed_training_references(training))
                if historical:
                    ai_raw['historical_weight'] = historical
                    ai_raw['weight_source'] = 'historical_prediction'
                    ai_raw['weight_kg'] = historical['weight_kg']
                    drawing.weight_kg = historical['weight_kg']
                    rows = ai_result_to_rows(ai_raw, drawing)
        except Exception as exc:
            warnings.append('Historical weight reference unavailable; review missing weight manually.')
            print(f'[WEIGHT HISTORY WARNING] {type(exc).__name__}')
    try:
        ai_raw["extraction_coverage"] = coverage(drawing.model_dump(), ai_raw)
    except (ValueError, TypeError, AttributeError):
        warnings.append("Field coverage diagnostics unavailable; verify drawing fields.")

    # Never make database/settings availability part of the Analyze critical
    # path. Return the extraction first; persistence is best-effort background
    # work so Render cold starts or Supabase latency cannot hold Step 2 open.
    auto_dataset_capture = True
    try:
        auto_dataset_capture = bool(load("settings", defaults_settings()).get("auto_dataset_capture", True))
    except Exception as exc:
        print(f"[ANALYZE SETTINGS WARNING] {type(exc).__name__}: {exc}")

    if PERSISTENCE_BACKEND == 'firebase' and firebase_quota_status().get('circuit')=='open':
        warnings = list(dict.fromkeys([*warnings, 'Firebase quota exhausted: cloud history is not confirmed saved. Rates may be cached or starter estimates; verify prices before release. Keep the local draft.']))
    if auto_dataset_capture and not category:
        background_tasks.add_task(
            _persist_extraction_safely,
            {
                "id": extraction_id,
                "created_at": now(),
                "filename": filename,
                "file_hash": file_hash,
                "source": source,
                "pipeline_version": EXTRACTION_PIPELINE_VERSION,
                "warnings": warnings,
                "drawing": drawing.model_dump(),
                "rows": [row.model_dump() for row in rows],
                "ai_raw": ai_raw,
            },
            content,
            file.content_type or "application/octet-stream",
        )

    summary = calc(rows)
    if PERSISTENCE_BACKEND == 'firebase' and firebase_quota_status().get('circuit')=='open':
        warnings=list(dict.fromkeys([*warnings,'Firebase quota exhausted: rates may be cached or starter estimates; verify prices before quotation release. Cloud history is not confirmed saved.']))

    # DFM/BOM are intentionally not generated before returning Analyze. The
    # frontend already requests them asynchronously after the first drawing
    # result is visible. This keeps the Analyze response latency minimal.
    dfm_report = None
    bom_report = None

    return {
        "extraction_id": extraction_id,
        "file_hash": file_hash,
        "learning_source": source,
        "extraction_warnings": warnings,
        "text_preview": text_preview,
        "preview_image": preview_image,
        "drawing": drawing,
        "rows": rows,
        "summary": summary,
        "dfm": dfm_report,
        "bom": bom_report,
        "ai_raw": ai_raw,
        "engineering_intelligence": ai_raw.get("engineering_intelligence", {}),
        "cost_trace": build_cost_trace(rows),
        "source_type": "drawing",
        "source_format": extension.lstrip(".").upper(),
    }


@app.post("/api/drawing/page")
async def drawing_evidence_page(file: UploadFile = File(...), page: int = Form(...), expected_hash: str = Form("")):
    if Path(file.filename or '').suffix.lower() != '.pdf':
        raise HTTPException(400, 'Only PDF drawings have navigable pages.')
    content=await read_upload(file)
    digest=sha256(content).hexdigest()
    if expected_hash and re.fullmatch(r'[a-fA-F0-9]{64}',expected_hash) and digest.lower()!=expected_hash.lower():
        raise HTTPException(409, 'The selected drawing does not match the analyzed source file.')
    try:
        image,count=await run_in_threadpool(render_pdf_evidence_page,content,page)
    except IndexError as exc:
        raise HTTPException(404,'Drawing page out of range.') from exc
    except Exception as exc:
        raise HTTPException(422,'Unable to render the requested drawing page.') from exc
    return {'page':page,'image':image,'page_count':count,'evidence_hash':digest}


@app.post("/api/drawing/evidence")
async def recover_drawing_evidence(file: UploadFile = File(...), engineering: str = Form("{}"), expected_hash: str = Form("")):
    ext=Path(file.filename or '').suffix.lower()
    if ext not in {'.pdf','.dxf','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff','.step','.stp','.iges','.igs'}:
        raise HTTPException(400, "This file format does not expose supported drawing evidence.")
    try:
        data=json.loads(engineering)
        if not isinstance(data,dict):raise ValueError('Invalid engineering data')
        content=await read_upload(file)
        digest=sha256(content).hexdigest()
        if re.fullmatch(r'[a-fA-F0-9]{64}',expected_hash or '') and digest.lower()!=expected_hash.lower():
            raise HTTPException(409,'The selected drawing does not match the analyzed source file.')
        if ext=='.pdf':
            with fitz.open(stream=content,filetype='pdf') as doc:
                recover_positioned_round(data, content, file.filename, data.get('optical_text_regions') or [])
                recover_printed_thickness(data, geometry_text(content, file.filename, data.get('optical_text_regions') or []))
            normalize_thickness(data)
            if _local_ocr_runtime_available() and not positive(data.get('thickness_mm')):
                text, _ = await run_in_threadpool(_extract_local_ocr_text, content, file.filename)
                data['optical_text_regions'] = cached_regions(content)
                recover_positioned_round(data, content, file.filename, data['optical_text_regions'])
                recover_printed_thickness(data, geometry_text(content, file.filename, data['optical_text_regions']))
            normalize_thickness(data)
            await run_in_threadpool(attach_pdf_evidence,data,content)
        elif ext=='.dxf':
            if not positive(data.get('thickness_mm')):
                fresh,_,_,_=await run_in_threadpool(analyze_dxf_geometry,content,file.filename)
                if positive(fresh.get('thickness_mm')):
                    for key in ('thickness_mm','thickness_basis'):
                        if fresh.get(key) is not None: data[key]=fresh[key]
                    data['dimensions']=[d for d in data.get('dimensions',[]) if not (isinstance(d,dict) and re.search(r'thickness|thk',str(d.get('label') or ''),re.I) and not positive(d.get('value_mm')))]
                    data['dimensions'].extend(d for d in fresh.get('dimensions',[]) if isinstance(d,dict) and re.search(r'thickness|thk',str(d.get('label') or ''),re.I) and d not in data['dimensions'])
            await run_in_threadpool(attach_dxf_evidence,data,content)
        elif ext in {'.step','.stp','.iges','.igs'}:
            from app.cad_brep import analyze_step_brep
            result=await run_in_threadpool(analyze_step_brep,content,file.filename)
            recover_cad_thickness(data,result)
            data['geometry_locations']=result.get('geometry_locations',[])
            data['evidence_version']=EVIDENCE_VERSION
        else:
            if _local_ocr_runtime_available() and not data.get('optical_text_regions'):
                text, _ = await run_in_threadpool(_extract_local_ocr_text, content, file.filename)
                data['optical_text_regions'] = cached_regions(content)
                recover_printed_thickness(data,normalize_length_units(geometry_text(content, file.filename, data['optical_text_regions'])))
            await run_in_threadpool(attach_image_evidence,data,content,None)
        data['dimensions']=clean_dimensions(data.get('dimensions'))
        data['evidence_hash']=digest
    except HTTPException: raise
    except Exception as exc:
        raise HTTPException(422, 'Unable to render original drawing evidence.') from exc
    return {k:data[k] for k in ('evidence_preview','evidence_pages','evidence_page_count','drawing_locations','geometry_locations','evidence_version','evidence_hash','thickness_mm','thickness_basis','dimensions') if k in data}


@app.put("/api/review/current")
def save_current_review(value: ReviewReq):
    """Persist the latest editable Cost Sheet state without creating duplicate review history rows."""
    stable_key = (value.extraction_id or value.file_hash or uuid.uuid4().hex).replace("-", "")
    record = {
        "id": "LIVE-" + stable_key[:24].upper(),
        "created_at": now(),
        "extraction_id": value.extraction_id,
        "file_hash": value.file_hash,
        "pipeline_version": EXTRACTION_PIPELINE_VERSION,
        "drawing": value.drawing.model_dump(),
        "rows": [r.model_dump() for r in value.rows],
        "ai_raw": enrich_engineering_intelligence(
            value.ai_raw, rows=value.rows
        ) if value.ai_raw else {},
        "summary": value.summary.model_dump() if value.summary else None,
        "commercial_overrides": value.commercial_overrides or {},
        "working_copy": True,
    }

    try:
        reviewed_samples = append_review_record(record)
        return {"status": "saved", "reviewed_samples": reviewed_samples}
    except Exception as exc:
        print(f"[WORKING REVIEW PERSISTENCE WARNING] {type(exc).__name__}: {exc}")
        return {
            "status": "deferred",
            "reviewed_samples": 0,
            "warning": "Cost Sheet changes are in the current session but database persistence needs retry.",
        }


@app.post("/api/review")
def review(value: ReviewReq):
    record = {
        "id": "REVW-" + uuid.uuid4().hex[:10].upper(),
        "created_at": now(),
        "extraction_id": value.extraction_id,
        "file_hash": value.file_hash,
        "pipeline_version": EXTRACTION_PIPELINE_VERSION,
        "drawing": value.drawing.model_dump(),
        "rows": [r.model_dump() for r in value.rows],
        "ai_raw": enrich_engineering_intelligence(
            value.ai_raw, rows=value.rows
        ) if value.ai_raw else {},
    }

    try:
        reviewed_samples = append_review_record(record)
        return {
            "status": "saved",
            "reviewed_samples": reviewed_samples,
        }
    except Exception as exc:
        # Navigation is intentionally independent from persistence. Returning a
        # controlled response avoids a 500/stack trace from blocking Cost Sheet
        # while still making the save state explicit to the frontend.
        print(f"[REVIEW PERSISTENCE WARNING] {type(exc).__name__}: {exc}")
        return {
            "status": "deferred",
            "reviewed_samples": 0,
            "warning": "Review was captured in the current session but database persistence needs retry.",
        }


@app.post("/api/calculate", response_model=Summary)
def calculate(value: CostReq):
    return calc(
        value.rows,
        material_wastage_pct=value.material_wastage_pct,
        overhead_pct=value.overhead_pct,
        markup_pct=value.markup_pct,
        material_wastage_override=value.material_wastage_override,
        overhead_override=value.overhead_override,
        markup_override=value.markup_override,
        selling_price_override=value.selling_price_override,
    )


@app.get("/api/dataset/stats")
def dataset_stats():
    counts = dataset_counts_fast()
    settings = load("settings", defaults_settings())
    meta = load(
        "dataset_meta",
        {
            "version": 1,
            "reviewed_at_version": 0,
            "training_at_version": 0,
        },
    )

    reviewed = counts["reviews"]
    training_samples = counts.get("training_samples", 0)

    new_reviewed = max(
        0,
        reviewed - meta.get("reviewed_at_version", 0),
    )
    new_training = max(
        0,
        training_samples - meta.get("training_at_version", 0),
    )

    threshold = max(
        1,
        int(settings["training_batch_threshold"]),
    )

    return {
        "extractions": counts["extractions"],
        "reviewed_samples": reviewed,
        "training_samples": training_samples,
        "unique_files": counts["unique_files"],
        "dataset_version": meta.get("version", 1),
        "new_reviewed_since_version": new_reviewed,
        "new_training_since_version": new_training,
        "training_batch_threshold": threshold,
        "batch_ready": new_training >= threshold,
        "auto_dataset_capture": settings["auto_dataset_capture"],
        "learn_from_corrections": settings["learn_from_corrections"],
    }


def _require_private_candidate_dataset():
    # Existing app has no login. On public hosting an authenticated gateway is mandatory.
    hosted = any(os.getenv(k) for k in ("RENDER", "VERCEL", "SERVERLESS"))
    if hosted and os.getenv("DRAWING_DATASET_PRIVATE_GATEWAY", "").lower() != "true":
        raise HTTPException(403, "Automatic drawing dataset requires a private authenticated deployment. Configure the gateway before enabling it.")


def _drawing_candidate_record(digest, filename, mime, extraction_id, drawing, raw):
    return {
        "file_hash": digest, "filename": Path(filename).name,
        "content_type": mime, "extraction_id": extraction_id,
        "pipeline_version": EXTRACTION_PIPELINE_VERSION, "updated_at": now(),
        "category": learning.category(raw), "status": "unverified",
        "stage": "reviewed_candidate" if raw.get("review_saved") else "automatic_candidate",
        "drawing": drawing, "ai_raw": raw, "coverage": coverage(drawing, raw),
    }


@app.post("/api/dataset/candidates")
async def capture_drawing_candidate(file: UploadFile = File(...), file_hash: str = Form(...), extraction_id: str = Form(""), drawing_json: str = Form("{}"), ai_raw_json: str = Form("{}")):
    """Private, unverified dataset. Never feeds approved examples or training export."""
    _require_private_candidate_dataset()
    if not load("settings", defaults_settings()).get("auto_dataset_capture", True):
        return {"status": "disabled"}
    content = await read_upload(file)
    digest = sha256(content).hexdigest()
    if digest != file_hash:
        raise HTTPException(409, "Source drawing does not match the analysis.")
    try:
        drawing = json.loads(drawing_json)
        raw = json.loads(ai_raw_json)
        if not isinstance(drawing, dict) or not isinstance(raw, dict):
            raise ValueError("Expected drawing and engineering objects")
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Invalid drawing metadata.") from exc
    registered = await run_in_threadpool(get_learning_sample, digest)
    if registered and registered.get("purpose") == "benchmark":
        return {"status": "benchmark_excluded"}
    try:
        record = _drawing_candidate_record(digest, file.filename or "drawing.bin", file.content_type or "application/octet-stream", extraction_id, drawing, raw)
    except (TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(400, "Invalid engineering metadata.") from exc
    await run_in_threadpool(save_drawing_candidate, record, content)
    return {"status": "saved", "file_hash": digest}


@app.get("/api/dataset/candidates/export")
def export_drawing_candidates():
    """Export source files and unverified observations separately from approved labels."""
    _require_private_candidate_dataset()
    out = BytesIO()
    lines = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for record, content in drawing_candidates_for_export():
            digest = record["file_hash"]
            registered = get_learning_sample(digest)
            if registered and registered.get("purpose") == "benchmark":
                continue
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(record["filename"]).name).strip("._") or "drawing.bin"
            source = f"drawings/{digest}_{name}"
            archive.writestr(source, content)
            lines.append(json.dumps({**record, "original_file": source}, ensure_ascii=False))
        archive.writestr("unverified_candidates.jsonl", "\n".join(lines) + ("\n" if lines else ""))
    out.seek(0)
    return StreamingResponse(out, media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="drawing_candidates.zip"'})


@app.post("/api/dataset/training")
async def add_training_sample(
    file: UploadFile = File(...),
    extraction_id: str = Form(""),
    file_hash: str = Form(""),
    customer: str = Form(""),
    drawing_json: str = Form("{}"),
    rows_json: str = Form("[]"),
    summary_json: str = Form("{}"),
    ai_raw_json: str = Form("{}"),
):
    """
    Add a quotation-approved drawing to the curated Training Dataset.
    This endpoint is called ONLY after the user explicitly clicks
    'Send to Training' after quotation download.
    """
    content = await read_upload(file)

    if not content:
        raise HTTPException(status_code=400, detail="Training drawing file is empty.")

    actual_hash = sha256(content).hexdigest()

    try:
        drawing = json.loads(drawing_json or "{}")
        rows = json.loads(rows_json or "[]")
        summary = json.loads(summary_json or "{}")
        ai_raw = json.loads(ai_raw_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid training metadata JSON.") from exc

    # A held-out benchmark must never be inserted into the training export.
    try:
        registered = await run_in_threadpool(get_learning_sample, actual_hash)
    except Exception as exc:
        raise HTTPException(503,'Unable to verify training/benchmark separation.') from exc
    if registered and registered.get('purpose')=='benchmark':
        raise HTTPException(409,'This drawing is reserved for benchmark evaluation, not training.')

    # The uploaded original file is authoritative.
    final_hash = actual_hash
    if file_hash and file_hash != actual_hash:
        # Do not reject: browser/file metadata may come from an earlier upload
        # object, but record the actual bytes hash as the dataset key.
        pass

    record = {
        "id": f"TRN-{final_hash[:16].upper()}",
        "created_at": now(),
        "filename": Path(file.filename or "drawing.bin").name,
        "content_type": file.content_type or "application/octet-stream",
        "file_hash": final_hash,
        "source_file_hash": file_hash,
        "extraction_id": extraction_id,
        "customer": customer,
        "drawing": drawing,
        "rows": rows,
        "summary": summary,
        "ai_raw": ai_raw,
        "file_size": len(content),
        "training_source": "quotation_download_confirmation",
    }

    _, total = upsert_training_sample(record, content)

    return {
        "status": "saved",
        "id": record["id"],
        "drawing_no": str(drawing.get("drawing_no") or ""),
        "training_samples": total,
    }


@app.get("/api/learning/catalog")
def learning_catalog():
    return learning.catalog()


@app.get("/api/learning/samples")
def learning_samples():
    try:
        records = list_learning_samples(200)
    except Exception as exc:
        raise HTTPException(503, "Learning sample storage unavailable: " + type(exc).__name__) from exc
    return {"samples": records, "limit": 200, "version": learning.VERSION}


@app.post("/api/learning/samples")
async def approve_learning_sample(file: UploadFile = File(...), category: str = Form(...), expected_json: str = Form(...), purpose: str = Form("reference"), confirmed: bool = Form(False), allow_ai_reference: bool = Form(False), expected_hash: str = Form("")):
    if not confirmed: raise HTTPException(400, "Explicit engineer approval is required.")
    if category not in learning.CATEGORIES or category == 'Review Required': raise HTTPException(400, "Select a manufacturing category.")
    if purpose not in ('reference','benchmark'): raise HTTPException(400, "Invalid sample purpose.")
    if len(expected_json)>30000: raise HTTPException(400, "Expected data is too large.")
    try: expected=learning.clean_expected(json.loads(expected_json))
    except (ValueError,TypeError) as exc: raise HTTPException(400, str(exc)) from exc
    content=await read_upload(file)
    filename=Path(file.filename or 'drawing').name
    if Path(filename).suffix.lower() not in {'.pdf','.step','.stp','.dxf','.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}: raise HTTPException(400, 'Unsupported training file format.')
    digest=sha256(content).hexdigest()
    if expected_hash and expected_hash.lower()!=digest: raise HTTPException(409,'Original file does not match the reviewed drawing.')
    try:
        previous=await run_in_threadpool(get_learning_sample,digest)
        if previous and previous.get('purpose') != purpose: raise HTTPException(409, 'A drawing cannot switch between benchmark and reference. Use an independent drawing.')
        stamp=now()
        record={'file_hash':digest,'filename':filename,'category':category,'purpose':purpose,'status':'approved','expected':expected,'allow_ai_reference':bool(allow_ai_reference and purpose=='reference'),'created_at':(previous or {}).get('created_at',stamp),'updated_at':stamp,'knowledge_version':learning.VERSION}
        # Store the original only after explicit approval. Existing quotation training
        # records are independent of reference/benchmark metadata.
        if not previous:
            original={'id':'TRN-'+digest[:16].upper(),'created_at':stamp,'filename':filename,'file_hash':digest,'content_type':file.content_type or 'application/octet-stream','drawing':{k:v for k,v in expected.items() if k in learning.IDENTITY+learning.COMMON},'training_source':'engineer_verified_learning','file_size':len(content)}
            # Avoid overwriting an existing quotation-approved sample, including cost data.
            from app.db import training_sample_exists
            already_training=await run_in_threadpool(training_sample_exists,digest)
            if purpose=='benchmark':
                if already_training: raise HTTPException(409,'This drawing is already in the quotation training dataset; choose an independent benchmark.')
                await run_in_threadpool(save_learning_benchmark_source,digest,content,file.content_type or 'application/octet-stream')
            elif not already_training:
                await run_in_threadpool(upsert_training_sample,original,content)
        if previous:
            prior_snapshot={k:previous.get(k) for k in ('expected','category','status','allow_ai_reference','updated_at')}
            record['correction_history']=[*(previous.get('correction_history') or []),prior_snapshot][-10:]
            # Benchmark results become stale when ground truth is edited.
            if previous.get('expected')==expected and previous.get('category')==category and previous.get('evaluation'):
                record['evaluation']=previous['evaluation'];record['evaluation_history']=previous.get('evaluation_history') or []
        await run_in_threadpool(save_learning_sample,record)
        return record
    except HTTPException: raise
    except Exception as exc: raise HTTPException(503,'Unable to save learning sample: '+type(exc).__name__) from exc


@app.post("/api/learning/samples/{file_hash}/revoke")
def revoke_learning_sample(file_hash: str):
    if not re.fullmatch(r'[a-f0-9]{64}',file_hash): raise HTTPException(400,'Invalid sample identifier.')
    record=get_learning_sample(file_hash)
    if not record: raise HTTPException(404,'Learning sample not found.')
    record={**record,'status':'revoked','allow_ai_reference':False,'updated_at':now()}
    save_learning_sample(record)
    return record


@app.post("/api/learning/evaluate")
async def evaluate_learning_sample(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    content=await read_upload(file); digest=sha256(content).hexdigest()
    record=await run_in_threadpool(get_learning_sample,digest)
    if not record or record.get('status')!='approved' or record.get('purpose')!='benchmark': raise HTTPException(400,'Upload the original approved benchmark drawing. Reference samples cannot be evaluated as holdout data.')
    await file.seek(0)
    # Exact-hash review/cache is bypassed. Benchmark expected data never enters
    # the extraction prompt. Existing STEP and PDF analyzers remain authoritative.
    result=await analyze(background_tasks,file,True)
    drawing=result['drawing']; drawing=drawing.model_dump() if hasattr(drawing,'model_dump') else drawing
    evaluation=learning.evaluate(record['expected'], drawing, result.get('ai_raw') or {}, record['category'])
    evaluation.update({'evaluated_at':now(),'knowledge_version':learning.VERSION,'pipeline_version':EXTRACTION_PIPELINE_VERSION,'source':result.get('learning_source','')})
    # Preserve prior approval/revocation and keep a bounded history.
    latest=await run_in_threadpool(get_learning_sample,digest)
    if not latest or latest.get('status')!='approved' or latest.get('expected')!=record['expected']: raise HTTPException(409,'Benchmark changed during evaluation; rerun it.')
    latest={**latest,'evaluation':evaluation,'evaluation_history':([*(latest.get('evaluation_history') or []),evaluation])[-10:],'updated_at':now()}
    await run_in_threadpool(save_learning_sample,latest)
    return evaluation


@app.post("/api/learning/stock-calculation")
def learning_stock_calculation(payload: dict):
    try:
        return learning.stock_calculation(payload.get('form'),payload.get('values') or {},payload.get('density'),payload.get('rate',0),payload.get('quantity',1),payload.get('yield_fraction',1),payload.get('scrap_rate',0),payload.get('finished_weight'))
    except (ValueError,TypeError,AttributeError) as exc: raise HTTPException(400,str(exc)) from exc


@app.get("/api/dataset/export")
def export_dataset():
    """
    Export ONLY explicitly approved training samples.
    ZIP contains original drawing files plus JSONL target data.
    """
    samples = training_samples_for_export()
    out = BytesIO()

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        jsonl_lines: list[str] = []

        for index, (payload, file_content, filename) in enumerate(samples, 1):
            safe_name = re.sub(
                r"[^A-Za-z0-9._-]+",
                "_",
                Path(filename or f"drawing_{index}.bin").name,
            ).strip("._") or f"drawing_{index}.bin"

            sample_id = str(payload.get("id") or f"sample_{index}")
            archive_name = f"drawings/{index:04d}_{sample_id}_{safe_name}"

            if file_content:
                archive.writestr(archive_name, file_content)

            jsonl_lines.append(
                json.dumps(
                    {
                        "input": {
                            "training_id": sample_id,
                            "file_hash": payload.get("file_hash", ""),
                            "original_file": archive_name,
                            "filename": payload.get("filename", filename),
                            "content_type": payload.get("content_type", ""),
                            "extraction_id": payload.get("extraction_id", ""),
                            "ai_raw": payload.get("ai_raw", {}),
                        },
                        "target": {
                            "drawing": payload.get("drawing", {}),
                            "rows": payload.get("rows", []),
                            "summary": payload.get("summary", {}),
                            "customer": payload.get("customer", ""),
                        },
                    },
                    ensure_ascii=False,
                )
            )

        archive.writestr(
            "training_dataset.jsonl",
            ("\n".join(jsonl_lines) + ("\n" if jsonl_lines else "")).encode("utf-8"),
        )

    out.seek(0)

    return StreamingResponse(
        out,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="quotation_training_dataset.zip"'
        },
    )


@app.post("/api/revisions")
def add_revision(value: RevisionReq):
    record = {
        "id": "R-" + uuid.uuid4().hex[:8].upper(),
        "created_at": now(),
        "drawing_no": value.drawing.drawing_no,
        "revision": value.drawing.revision,
        "description": value.drawing.description,
        "material": value.drawing.material,
        "thickness_mm": value.drawing.thickness_mm,
        "weight_kg": value.drawing.weight_kg,
        "quantity": value.drawing.quantity,
        "summary": value.summary.model_dump() if value.summary else {},
        "rows": [row.model_dump() for row in value.rows],
        "ai_raw": enrich_engineering_intelligence(value.ai_raw, rows=value.rows) if value.ai_raw else {},
        "note": value.note,
    }
    rows = load("revisions", [])
    rows.append(record)
    save("revisions", rows)
    return record


@app.get("/api/revisions/{drawing_no}")
def revisions(drawing_no: str):
    return [x for x in load("revisions", []) if x.get("drawing_no") == drawing_no]


@app.post("/api/revisions/compare-current")
def compare_current_revision(value: RevisionReq):
    drawing_no = value.drawing.drawing_no
    prior_rows = [
        x for x in load("revisions", [])
        if x.get("drawing_no") == drawing_no
    ]

    if not prior_rows:
        return {
            "available": False,
            "drawing_no": drawing_no,
            "baseline_revision": "",
            "current_revision": value.drawing.revision,
            "changes": [],
            "cost_delta": 0,
        }

    baseline = prior_rows[-1]
    current_summary = value.summary.model_dump() if value.summary else {}
    baseline_summary = baseline.get("summary") or {}
    changes: list[dict] = []

    current_fields = {
        "Revision": value.drawing.revision,
        "Description": value.drawing.description,
        "Material": value.drawing.material,
        "Thickness (mm)": value.drawing.thickness_mm,
        "Weight (kg)": value.drawing.weight_kg,
        "Quantity": value.drawing.quantity,
    }
    baseline_fields = {
        "Revision": baseline.get("revision", ""),
        "Description": baseline.get("description", ""),
        "Material": baseline.get("material", ""),
        "Thickness (mm)": baseline.get("thickness_mm", 0),
        "Weight (kg)": baseline.get("weight_kg", 0),
        "Quantity": baseline.get("quantity", 1),
    }

    for field, current_value in current_fields.items():
        previous_value = baseline_fields.get(field)
        if str(previous_value) != str(current_value):
            changes.append({
                "field": field,
                "previous": previous_value,
                "current": current_value,
            })

    previous_price = float(baseline_summary.get("selling_price") or 0)
    current_price = float(current_summary.get("selling_price") or 0)
    cost_delta = current_price - previous_price
    if previous_price != current_price:
        changes.append({
            "field": "Selling Price",
            "previous": round(previous_price, 2),
            "current": round(current_price, 2),
        })

    previous_intel = (baseline.get("ai_raw") or {}).get("engineering_intelligence") or {}
    current_ai = enrich_engineering_intelligence(value.ai_raw, rows=value.rows) if value.ai_raw else {}
    current_intel = current_ai.get("engineering_intelligence") or {}

    for field, label in (
        ("document_type", "Document Type"),
        ("primary_manufacturing_type", "Manufacturing Type"),
        ("part_form", "Part Form"),
    ):
        before = previous_intel.get(field, "")
        after = current_intel.get(field, "")
        if before and after and before != after:
            changes.append({"field": label, "previous": before, "current": after})

    return {
        "available": True,
        "drawing_no": drawing_no,
        "baseline_revision": str(baseline.get("revision") or ""),
        "current_revision": value.drawing.revision,
        "changes": changes,
        "cost_delta": round(cost_delta, 2),
    }


@app.post("/api/premium/estimate")
def premium_estimate(value: PremiumEstimateReq):
    rates = load("rates", [])
    settings = load("settings", defaults_settings())
    quotations = load("quotations", [])
    actuals = load("actuals", [])
    return build_premium_estimate(
        drawing=value.drawing.model_dump(),
        rows=[row.model_dump() for row in value.rows],
        ai_raw=value.ai_raw or {},
        rates=rates if isinstance(rates, list) else [],
        settings=settings if isinstance(settings, dict) else defaults_settings(),
        quotations=quotations if isinstance(quotations, list) else [],
        actuals=actuals if isinstance(actuals, list) else [],
    )


@app.post("/api/premium/actuals")
def save_actual_cost(value: ActualCostReq):
    rows = load("actuals", [])
    if not isinstance(rows, list):
        rows = []
    item = {
        "id": "ACT-" + uuid.uuid4().hex[:10].upper(),
        "created_at": now(),
        "drawing": value.drawing.model_dump(),
        "quoted_cost": value.quoted_cost,
        "actual_cost": value.actual_cost,
        "quoted_hours": value.quoted_hours,
        "actual_hours": value.actual_hours,
        "notes": value.notes,
    }
    rows.insert(0, item)
    save("actuals", rows[:2000])
    return item


@app.get("/api/premium/actuals")
def list_actual_costs():
    rows = load("actuals", [])
    return rows if isinstance(rows, list) else []


def require_material_release(drawing: Drawing, rows: list[Row]):
    # Older document/history clients did not carry scope. Preserve their legacy
    # exports; the current quotation workflow always supplies explicit scope.
    if drawing.manufacturing_category == 'Standard Components':
        return
    if drawing.quotation_scope != 'Complete manufacturing':
        require_process_release(drawing, rows)
        return
    from app.weight_history import number
    material = [r for r in rows if r.category.upper() == 'MATERIAL']
    if not drawing.material.strip() or _norm(drawing.material) in ('NOTDETECTED','UNKNOWN','PREDICTEDREVIEWREQUIRED','REVIEWREQUIRED','MATERIAL','NA'):
        raise HTTPException(422, 'Material grade required before quotation release.')
    if str(drawing.weight_basis or '').startswith('Conflicting weight'):
        raise HTTPException(422, 'Resolve conflicting weight sources before quotation release.')
    if not number(drawing.weight_kg) or drawing.quantity < 1:
        raise HTTPException(422, 'Positive weight per piece and order quantity required before quotation release.')
    if not material or any(not number(r.costingQty) or not number(r.rate) or not number(r.cost) or not r.unit.strip() or abs(r.cost-r.costingQty*r.rate)>max(.01,r.cost*.000001) for r in material):
        raise HTTPException(422, 'Complete raw material quantity and rate before quotation release.')
    require_process_release(drawing, rows)


def require_process_release(drawing: Drawing, rows: list[Row]):
    if drawing.quotation_scope not in ('Complete manufacturing', 'Customer-supplied raw material', 'Customer-supplied components') or drawing.manufacturing_category == 'Standard Components':
        return
    from app.weight_history import number
    processes = [r for r in rows if r.category.upper() == 'PROCESS']
    if not processes:
        raise HTTPException(422, 'Manufacturing process cost list required before quotation release.')
    if any(not r.item.strip() or r.item == 'Manufacturing process — review required' or not r.unit.strip() or not number(r.costingQty) or not number(r.rate) or not number(r.cost) or abs(r.cost-r.costingQty*r.rate)>max(.01,r.cost*.000001) for r in processes):
        raise HTTPException(422, 'Complete manufacturing process, quantity/time and rate before quotation release.')



@app.post("/api/premium/approvals")
def save_approval(value: ApprovalReq):
    if value.action == "approve":
        for item in value.items:
            require_material_release(item.drawing,item.rows)
    rows = load("approvals", [])
    if not isinstance(rows, list):
        rows = []
    item = {
        "id": "APR-" + uuid.uuid4().hex[:10].upper(),
        "created_at": now(),
        **value.model_dump(exclude={"items"}),
    }
    rows.insert(0, item)
    save("approvals", rows[:2000])
    audit = load("audit", [])
    if not isinstance(audit, list):
        audit = []
    audit.insert(0, {
        "id": "AUD-" + uuid.uuid4().hex[:10].upper(),
        "created_at": now(),
        "event": f"Quotation {value.action}",
        "drawing_no": value.drawing_no,
        "role": value.role,
        "note": value.note,
    })
    save("audit", audit[:5000])
    return item


@app.get("/api/premium/audit")
def list_audit():
    rows = load("audit", [])
    return rows if isinstance(rows, list) else []


@app.get("/api/premium/kpis")
def premium_kpis():
    if PERSISTENCE_BACKEND == "firebase":
        from app.firebase_store import repository
        return repository().cached_read("premium:kpis", _premium_kpis_remote, 120)
    return _premium_kpis_remote()


def _premium_kpis_remote():
    quotes = load("quotations", [])
    actuals = load("actuals", [])
    approvals = load("approvals", [])
    quotes = quotes if isinstance(quotes, list) else []
    actuals = actuals if isinstance(actuals, list) else []
    approvals = approvals if isinstance(approvals, list) else []
    total = len(quotes)
    won = sum(1 for q in quotes if str(q.get("status", "")).lower() in {"won", "accepted", "approved"})
    total_value = sum(float((q.get("summary") or {}).get("selling_price") or q.get("selling_price") or 0) for q in quotes)
    return {
        "quotes": total,
        "total_value": round(total_value, 2),
        "won": won,
        "win_rate": round((won / total * 100) if total else 0, 1),
        "actual_samples": len(actuals),
        "approval_events": len(approvals),
    }


def _replace_saved_drafts(existing: list[dict], created: list[dict], draft_ids: list[str]) -> list[dict]:
    """Only explicit draft IDs may be updated. Completed quotations stay immutable."""
    if not draft_ids:
        return [*existing, *created]
    if len(draft_ids) != len(created) or len(set(draft_ids)) != len(draft_ids):
        raise HTTPException(status_code=400, detail="Draft selection does not match quotation items.")
    by_id = {record.get("id"): record for record in existing}
    for ident in draft_ids:
        old = by_id.get(ident)
        if not old or "draft" not in str(old.get("status", "")).lower():
            raise HTTPException(status_code=409, detail="The quotation is no longer an editable draft. Refresh History before saving.")
    for ident, record in zip(draft_ids, created):
        old = by_id[ident]
        record.update(id=ident, created_at=old.get("created_at", record["created_at"]),
                      name=old.get("name") or record["name"], updated_at=now())
    replacements = {record["id"]: record for record in created}
    return [replacements.get(record.get("id"), record) for record in existing]


def commit_history(ids, operation):
    try:
        return mutate_quotations(ids, operation)
    except (HTTPException, QuotaPaused):
        raise
    except Exception as exc:
        raise HTTPException(503, "Quotation change could not be confirmed. Refresh History before retrying.") from exc


@app.post("/api/quotations")
def add_quote(value: QuoteReq):
    if "draft" not in value.status.lower():
        require_material_release(value.drawing,value.rows)
    record = {
        "id": "Q-" + datetime.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:12].upper(),
        "created_at": now(),
        "customer": value.customer,
        "name": (
            f"{value.drawing.drawing_no} - {value.customer}"
            if value.drawing.drawing_no
            else f"Quotation - {value.customer}"
        ),
        "drawing_no": value.drawing.drawing_no,
        "revision": value.drawing.revision,
        "description": value.drawing.description,
        "selling_price": value.summary.selling_price,
        "status": value.status,
        "drawing": value.drawing.model_dump(),
        "summary": value.summary.model_dump(),
        "rows": [row.model_dump() for row in value.rows],
    }
    ids = [value.draft_id] if value.draft_id else []
    def update(current):
        return _replace_saved_drafts(current, [record], ids), record
    return commit_history(ids, update)


@app.post("/api/quotations/batch")
def add_batch_quote(value: BatchSaveReq):
    if "draft" not in value.status.lower():
        for item in value.items:
            require_material_release(item.drawing,item.rows)
    if not value.items:
        raise HTTPException(status_code=400, detail="No drawings supplied.")

    created: list[dict] = []

    if value.mode == "separate":
        for item in value.items:
            record = {
                "id": "Q-" + datetime.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:12].upper(),
                "created_at": now(),
                "customer": value.customer,
                "name": (
                    f"{item.drawing.drawing_no} - {value.customer}"
                    if item.drawing.drawing_no
                    else f"Quotation - {value.customer}"
                ),
                "drawing_no": item.drawing.drawing_no,
                "revision": item.drawing.revision,
                "description": item.drawing.description,
                "selling_price": item.summary.selling_price,
                "status": value.status,
                "batch_mode": "separate",
                "drawing": item.drawing.model_dump(),
                "summary": item.summary.model_dump(),
                "rows": [row.model_dump() for row in item.rows],
            }
            created.append(record)
    else:
        total = round(sum(item.summary.selling_price for item in value.items), 2)
        drawing_numbers = [item.drawing.drawing_no for item in value.items]

        record = {
            "id": "Q-" + datetime.now().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:12].upper(),
            "created_at": now(),
            "customer": value.customer,
            "name": f"Merged {len(value.items)} Drawings - {value.customer}",
            "drawing_no": f"{len(value.items)} DRAWINGS",
            "revision": "MULTI",
            "description": "Merged quotation: " + ", ".join(drawing_numbers[:8]),
            "selling_price": total,
            "status": value.status,
            "batch_mode": "merge",
            "drawing_numbers": drawing_numbers,
            "drawing_count": len(value.items),
            "items": [
                {
                    "drawing": item.drawing.model_dump(),
                    "summary": item.summary.model_dump(),
                    "rows": [row.model_dump() for row in item.rows],
                }
                for item in value.items
            ],
        }
        created.append(record)

    def update(current):
        records = _replace_saved_drafts(current, created, value.draft_ids)
        return records, {"mode": value.mode, "count": len(created), "records": created, "id": created[0]["id"]}
    return commit_history(value.draft_ids, update)


@app.get("/api/quotations")
def quotations():
    return load("quotations", [])


@app.put("/api/quotations/{quote_id}/rename")
def rename_quotation(quote_id: str, value: QuoteRenameReq):
    clean_name = value.name.strip()
    if not clean_name:
        raise HTTPException(422, "Quotation name cannot be blank.")
    def update(current):
        if not current:
            raise HTTPException(404, "Quotation not found.")
        row = {**current[0], "name": clean_name, "updated_at": now()}
        return [row], row
    return commit_history([quote_id], update)


def delete_history_ids(ids: list[str]):
    ids = list(dict.fromkeys(ids))
    if any(not ident or len(ident) > 180 or ident != ident.strip() or ident.startswith("LOCAL-") for ident in ids):
        raise HTTPException(422, "Invalid cloud quotation ID.")
    try:
        deleted = delete_quotation_ids(ids)
    except QuotaPaused:
        raise
    except Exception as exc:
        raise HTTPException(503, "Quotation deletion could not be confirmed. Retry History deletion.") from exc
    return {"status": "deleted", "ids": deleted}


@app.post("/api/quotations/delete-batch")
def delete_quotation_batch(value: QuoteDeleteBatchReq):
    return delete_history_ids(value.ids)


@app.delete("/api/quotations/{quote_id}")
def delete_quotation(quote_id: str):
    delete_history_ids([quote_id])
    return {"status": "deleted", "id": quote_id}


@app.post("/api/export/excel")
def excel(value: DetailedExportReq):
    import json
    wb = Workbook()
    ws = wb.active
    ws.title = "Cost Estimate"

    navy = "17365D"
    thin = Side(style="thin", color="D9D9D9")
    ws.merge_cells("A1:J1")
    ws["A1"] = "AI MANUFACTURING COST ESTIMATE"
    ws["A1"].font = Font(bold=True, color="FFFFFF", size=16)
    ws["A1"].fill = PatternFill("solid", fgColor=navy)
    ws["A1"].alignment = Alignment(horizontal="center")

    meta = [
        ("Drawing No.", value.drawing.drawing_no),
        ("Revision", value.drawing.revision),
        ("Description", value.drawing.description),
        ("Material", value.drawing.material),
        ("Thickness mm", value.drawing.thickness_mm),
        ("Weight kg / piece", value.drawing.weight_kg if value.drawing.weight_kg > 0 else "Not available"),
        ("Quantity", value.drawing.quantity),
        ("Total net weight kg", value.drawing.weight_kg * max(1, value.drawing.quantity) if value.drawing.weight_kg > 0 else "Not available"),
    ]
    for i, (key, val) in enumerate(meta, 3):
        ws[f"A{i}"] = key
        ws[f"B{i}"] = val
        ws[f"A{i}"].font = Font(bold=True)

    start = 12
    headers = [
        "Category",
        "Item / Process",
        "Drawing Qty",
        "Costing Qty",
        "Unit",
        "Rate",
        "Rate Source",
        "Criticality Score",
        "Status",
        "Estimated Cost",
    ]
    for column, header in enumerate(headers, 1):
        cell = ws.cell(start, column, header)
        cell.font = Font(bold=True, color=navy)
        cell.fill = PatternFill("solid", fgColor="D9EAF7")
        cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        cell.alignment = Alignment(horizontal="center")

    settings = load("settings", defaults_settings())
    medium = int(settings.get("critical_medium_threshold", 40))
    high = int(settings.get("critical_high_threshold", 70))

    for row_no, row in enumerate(value.rows, start + 1):
        vals = [
            row.category,
            row.item,
            row.drawingQty,
            row.costingQty,
            row.unit,
            row.rate,
            row.rateSource,
            row.criticalScore,
            row.confidence,
            f"=MAX(0,D{row_no})*MAX(0,F{row_no})",
        ]
        for col_no, val in enumerate(vals, 1):
            cell = ws.cell(row_no, col_no, val)
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        ws.cell(row_no, 6).number_format = "₹#,##0.00"
        ws.cell(row_no, 10).number_format = "₹#,##0.00"

        score_cell = ws.cell(row_no, 8)
        if row.criticalScore >= high:
            score_cell.fill = PatternFill("solid", fgColor="F4CCCC")
            score_cell.font = Font(color="9C0006", bold=True)
        elif row.criticalScore >= medium:
            score_cell.fill = PatternFill("solid", fgColor="FFF2CC")
            score_cell.font = Font(color="7F6000", bold=True)
        else:
            score_cell.fill = PatternFill("solid", fgColor="D9EAD3")
            score_cell.font = Font(color="274E13", bold=True)

    summary_row = start + len(value.rows) + 3
    last_cost_row = start + len(value.rows)
    direct_row, waste_row, overhead_row, manufacturing_row, markup_row, selling_row = range(summary_row, summary_row + 6)
    # Cost quantity and rate are editable input cells.  Summary amounts remain
    # formula-linked to those inputs, while explicit manual commercial overrides
    # from the current quotation are retained as editable override cells.
    ws[f"I{direct_row}"] = "Direct Cost"
    ws[f"J{direct_row}"] = f"=SUM(J{start+1}:J{last_cost_row})" if value.rows else "=0"
    summary_config = [
        (waste_row, "Material Wastage", value.summary.material_wastage_pct),
        (overhead_row, "Factory Overhead", value.summary.overhead_pct),
        (markup_row, "Markup", value.summary.markup_pct),
    ]
    ws["K11"] = "Override INR (-1 = auto)"
    ws["L11"] = "Rate %"
    for row_number, name, pct in summary_config:
        ws[f"I{row_number}"] = name
        ws[f"L{row_number}"] = pct
        ws[f"L{row_number}"].number_format = '0.00"%"'
    material_sum = (f'SUMIF(A{start+1}:A{last_cost_row},"MATERIAL",J{start+1}:J{last_cost_row})'
                    if value.rows else '0')
    # Special stock-based material row already accounts for waste, matching calc().
    stock_lines = [f'J{r}' for r, row in enumerate(value.rows, start+1) if row.id == "ai-material-stock"]
    material_sum = f'({material_sum}-' + ('-'.join(stock_lines) if stock_lines else '0') + ')' 
    expected_wastage = sum(max(0, r.costingQty) * max(0, r.rate) for r in value.rows
                           if r.category.upper() == "MATERIAL" and r.id != "ai-material-stock") * value.summary.material_wastage_pct / 100
    expected_overhead = (value.summary.direct_cost + value.summary.material_wastage) * value.summary.overhead_pct / 100
    expected_markup = value.summary.manufacturing_cost * value.summary.markup_pct / 100
    def override_cell(row_number, actual, expected):
        # A non-negative override is used only when the user changed the
        # commercial amount. -1 means follow calculated amount automatically.
        ws[f"K{row_number}"] = round(float(actual), 2) if abs(float(actual) - float(expected)) > 0.03 else -1
        ws[f"K{row_number}"].number_format = '₹#,##0.00;[Red](₹#,##0.00)'
    override_cell(waste_row, value.summary.material_wastage, expected_wastage)
    override_cell(overhead_row, value.summary.overhead, expected_overhead)
    override_cell(markup_row, value.summary.markup, expected_markup)
    ws[f"J{waste_row}"] = f"=IF(K{waste_row}>=0,K{waste_row},MAX(0,{material_sum})*L{waste_row}/100)"
    ws[f"J{overhead_row}"] = f"=IF(K{overhead_row}>=0,K{overhead_row},(J{direct_row}+J{waste_row})*L{overhead_row}/100)"
    ws[f"I{manufacturing_row}"] = "Manufacturing Cost"
    ws[f"J{manufacturing_row}"] = f"=J{direct_row}+J{waste_row}+J{overhead_row}"
    ws[f"J{markup_row}"] = f"=IF(K{markup_row}>=0,K{markup_row},J{manufacturing_row}*L{markup_row}/100)"
    ws[f"I{selling_row}"] = "Selling Price"
    expected_selling = value.summary.manufacturing_cost + value.summary.markup
    override_cell(selling_row, value.summary.selling_price, expected_selling)
    ws[f"J{selling_row}"] = f"=IF(K{selling_row}>=0,K{selling_row},J{manufacturing_row}+J{markup_row})"
    ws[f"I{selling_row+1}"] = "GST (provisional)"
    ws[f"L{selling_row+1}"] = 18
    ws[f"J{selling_row+1}"] = f"=J{selling_row}*L{selling_row+1}/100"
    ws[f"I{selling_row+2}"] = "Total incl GST"
    ws[f"J{selling_row+2}"] = f"=J{selling_row}+J{selling_row+1}"
    for row_number in range(direct_row, selling_row + 3):
        ws[f"I{row_number}"].font = Font(bold=row_number in (direct_row, manufacturing_row, selling_row, selling_row+2))
        ws[f"J{row_number}"].number_format = '₹#,##0.00'
    ws[f"L{selling_row+1}"].number_format = '0.00"%"'
    ws["K12"] = "Editable: -1 = auto, >=0 = manual"
    ws["L12"] = "Percent values editable"
    widths = {
        "A": 15,
        "B": 38,
        "C": 18,
        "D": 14,
        "E": 12,
        "F": 14,
        "G": 20,
        "H": 18,
        "I": 15,
        "J": 18,
        "K": 32,
        "L": 22,
    }
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    # Preserve the visible cost sheet and export the associated engineering/BOM records.
    def safe_cell(v):
        if isinstance(v,(dict,list)): v = json.dumps(v, ensure_ascii=False)
        if isinstance(v,str):
            v = v[:32760]
            if v.startswith(("=", "+", "-", "@")): v = "'" + v
        return v
    def detail_tab(name, records):
        if not records: return
        tab = wb.create_sheet(name)
        keys = list(dict.fromkeys(k for row in records for k in row))
        tab.append(keys)
        for row in records: tab.append([safe_cell(row.get(k)) for k in keys])
        tab.freeze_panes = "A2"
        tab.auto_filter.ref = tab.dimensions
        for c in tab[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=navy)
            tab.column_dimensions[c.column_letter].width = 24
    detail_tab("RFQ Details", [{"Customer":value.customer, "Drawing":value.drawing.drawing_no, "Category":value.engineering.get("manufacturing_category"), "Scope":value.engineering.get("quotation_scope")}])
    for key, title in [("dimensions","Dimensions"),("holes","Holes"),("threads","Threads"),("bends","Bends"),("chamfers","Chamfers"),("assembly_parts","Assembly Parts"),("manufacturing_processes","Processes")]:
        records = [r for r in value.engineering.get(key,[]) if isinstance(r,dict)]
        if key == 'dimensions':
            records = [{**r, 'label': dimension_name(r.get('label'))} for r in clean_dimensions(records)]
        detail_tab(title, records)
    detail_tab("BOM", value.bom)
    detail_tab("Commercial Summary", [value.summary.model_dump()])
    # Formula injection protection: ONLY app-generated formula cells are trusted.
    # Uploaded drawing text (including a string beginning with '=') stays literal.
    trusted_formulas = {f"J{r}" for r in range(start + 1, last_cost_row + 1)}
    trusted_formulas.update(f"J{r}" for r in range(direct_row, selling_row + 3))
    for row in ws.iter_rows():
        for cell in row:
            if cell.coordinate in trusted_formulas:
                continue
            if isinstance(cell.value,str) and cell.value.startswith(("=", "+", "-", "@")):
                cell.value = "'" + cell.value
    ws.freeze_panes = "C13"
    # Excel/LibreOffice must refresh every editable cost and tax total when the
    # workbook is opened; exported formula caches are intentionally not stale.
    if getattr(wb, "calculation", None) is not None:
        wb.calculation.calcMode = "auto"
        wb.calculation.fullCalcOnLoad = True
    out = BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{_safe_pdf_name(value.drawing.drawing_no)}_cost_estimate.xlsx"'
        },
    )


def _archive_export(payload: bytes, filename: str, mime: str) -> None:
    if PERSISTENCE_BACKEND != "firebase": return
    try:
        from app.firebase_store import repository
        r = repository(); path = r.put_blob("exports", payload, mime)
        r.write("generated_documents", sha256(payload).hexdigest(), {"filename": filename, "mime_type": mime, "storage_path": path, "created_at": now()})
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Document generated but Firebase archival failed. Retry after checking Storage.") from exc

@app.post("/api/export/pdf")
def pdf(value: PdfReq):
    require_material_release(value.drawing,value.rows)
    # Customer quotation uses the reviewed selling price; no reference-project
    # prices are injected by document rendering.
    payload = make_quotation_pdf(
        customer=value.customer,
        drawing=value.drawing.model_dump(),
        rows=[row.model_dump() for row in value.rows],
        summary=value.summary.model_dump(),
        engineering=value.engineering,
        preview_image=value.preview_image,
        gst_pct=value.gst_pct,
    )
    safe_no = re.sub(r'[^A-Za-z0-9._-]+', '_', value.drawing.drawing_no or 'drawing')[:80]
    _archive_export(payload, f"Quotation_{safe_no}.pdf", "application/pdf")
    return StreamingResponse(
        BytesIO(payload),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Quotation_{safe_no}.pdf"'},
    )


def _safe_pdf_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("._-")[:80] or "drawing"


def _render_single_batch_pdf(
    customer: str,
    item: BatchQuoteItem,
) -> bytes:
    out = BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
    )

    styles = getSampleStyleSheet()

    piece_weight, total_weight = net_weight_labels(item.drawing.model_dump())
    story = [
        Paragraph("QUOTATION", styles["Title"]),
        Spacer(1, 5 * mm),
        Paragraph(f"<b>Customer:</b> {xml_escape(customer)}", styles["BodyText"]),
        Paragraph(
            f"<b>Drawing:</b> {xml_escape(item.drawing.drawing_no)} / {xml_escape(item.drawing.revision)}",
            styles["BodyText"],
        ),
        Paragraph(
            f"<b>Description:</b> {xml_escape(item.drawing.description)}",
            styles["BodyText"],
        ),
        Paragraph(f"<b>Material:</b> {xml_escape(item.drawing.material or 'Review required')}", styles["BodyText"]),
        Paragraph(f"<b>Weight / pc:</b> {piece_weight} | <b>Total net weight:</b> {total_weight} | <b>Quantity:</b> {max(1, item.drawing.quantity)}", styles["BodyText"]),
        Spacer(1, 5 * mm),
    ]

    data = [["Item / Process", "Qty", "Unit", "Rate (INR)", "Cost (INR)"]] + [
        [
            row.item,
            f"{row.costingQty:g}",
            row.unit,
            f"{row.rate:,.2f}",
            f"{row.costingQty * row.rate:,.2f}",
        ]
        for row in item.rows
    ]

    table = Table(
        data,
        colWidths=[76 * mm, 20 * mm, 18 * mm, 26 * mm, 30 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D9D9D9")),
            ]
        )
    )

    story += [table, Spacer(1, 6 * mm)]

    sums = [
        ["Direct Cost", f"INR {item.summary.direct_cost:,.2f}"],
        [
            f"Material Wastage ({item.summary.material_wastage_pct:g}%)",
            f"INR {item.summary.material_wastage:,.2f}",
        ],
        [
            f"Factory Overhead ({item.summary.overhead_pct:g}%)",
            f"INR {item.summary.overhead:,.2f}",
        ],
        ["Manufacturing Cost", f"INR {item.summary.manufacturing_cost:,.2f}"],
        [
            f"Markup ({item.summary.markup_pct:g}%)",
            f"INR {item.summary.markup:,.2f}",
        ],
        ["Selling Price", f"INR {item.summary.selling_price:,.2f}"],
    ]

    summary_table = Table(
        sums,
        colWidths=[65 * mm, 45 * mm],
        hAlign="RIGHT",
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D9D9D9")),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E2F0D9")),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ]
        )
    )

    story.append(summary_table)
    doc.build(story)

    return out.getvalue()


def _render_merged_batch_pdf(
    customer: str,
    items: list[BatchQuoteItem],
) -> bytes:
    out = BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        rightMargin=14 * mm,
        leftMargin=14 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )

    styles = getSampleStyleSheet()

    story = [
        Paragraph("QUOTATION", styles["Title"]),
        Spacer(1, 4 * mm),
        Paragraph(f"<b>Customer:</b> {xml_escape(customer)}", styles["BodyText"]),
        Paragraph(
            f"<b>Drawings:</b> {len(items)}",
            styles["BodyText"],
        ),
        Spacer(1, 5 * mm),
    ]

    from reportlab.lib.styles import ParagraphStyle
    cell_style = ParagraphStyle("BatchCell", parent=styles["BodyText"], fontSize=7.4, leading=9, spaceBefore=0, spaceAfter=0)
    def cell(value: str):
        return Paragraph(xml_escape(str(value or "")), cell_style)

    data = [
        [
            "Sl.",
            "Drawing No.",
            "Rev",
            "Description",
            "Material",
            "Qty",
            "Weight/pc",
            "Net weight",
            "Unit Price (INR)",
            "Line Total (INR)",
        ]
    ]

    from reportlab.lib.styles import ParagraphStyle
    header_style = ParagraphStyle("BatchHeader", parent=cell_style, textColor=colors.white, fontName="Helvetica-Bold", fontSize=7, leading=8)
    data[0] = [Paragraph(xml_escape(label), header_style) for label in data[0]]
    grand_total = 0.0

    for index, item in enumerate(items, 1):
        qty = max(1, int(item.drawing.quantity or 1))
        line_total = float(item.summary.selling_price)
        unit_price = line_total / qty if qty else line_total
        grand_total += line_total
        piece_weight, total_weight = net_weight_labels(item.drawing.model_dump())

        data.append(
            [
                str(index),
                cell(item.drawing.drawing_no),
                cell(item.drawing.revision),
                cell(item.drawing.description),
                cell(item.drawing.material or "Review required"),
                str(qty),
                cell(piece_weight),
                cell(total_weight),
                f"{unit_price:,.2f}",
                f"{line_total:,.2f}",
            ]
        )

    table = Table(
        data,
        colWidths=[
            7 * mm,
            19 * mm,
            10 * mm,
            33 * mm,
            23 * mm,
            9 * mm,
            18 * mm,
            18 * mm,
            22 * mm,
            23 * mm,
        ],
        repeatRows=1,
    )

    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.4),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D9D9D9")),
                ("ALIGN", (5, 1), (-1, -1), "RIGHT"),
            ]
        )
    )

    story += [table, Spacer(1, 6 * mm)]

    total_table = Table(
        [
            ["Grand Total", f"INR {grand_total:,.2f}"],
        ],
        colWidths=[65 * mm, 45 * mm],
        hAlign="RIGHT",
    )

    total_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#B8C5D3")),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#E2F0D9")),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ]
        )
    )

    story.append(total_table)
    doc.build(story)

    return out.getvalue()


@app.post("/api/export/pdf-batch")
def batch_pdf(value: BatchPdfReq):
    for item in value.items:
        require_material_release(item.drawing,item.rows)
    if not value.items:
        raise HTTPException(status_code=400, detail="No drawings supplied.")

    if value.mode == "merge":
        payload = _render_merged_batch_pdf(
            value.customer,
            value.items,
        )

        out = BytesIO(payload)

        return StreamingResponse(
            out,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="merged_quotation.pdf"'
            },
        )

    archive = BytesIO()

    with zipfile.ZipFile(
        archive,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as bundle:
        for index, item in enumerate(value.items, 1):
            pdf_bytes = _render_single_batch_pdf(
                value.customer,
                item,
            )

            drawing_name = _safe_pdf_name(
                item.drawing.drawing_no or f"drawing_{index}"
            )

            bundle.writestr(
                f"{index:02d}_{drawing_name}_quotation.pdf",
                pdf_bytes,
            )

    archive.seek(0)

    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="separate_quotations.zip"'
        },
    )
