from __future__ import annotations

import json
from contextlib import nullcontext
import os
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import (
    Boolean,
    Float,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    create_engine,
    delete,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
PERSISTENCE_BACKEND = os.getenv("PERSISTENCE_BACKEND", "firebase" if (os.getenv("FIREBASE_PROJECT_ID") or os.getenv("RENDER") or os.getenv("VERCEL")) else "local").strip().lower()
if PERSISTENCE_BACKEND not in {"firebase", "local"}:
    raise RuntimeError("PERSISTENCE_BACKEND must be firebase or local")
if PERSISTENCE_BACKEND == "local" and (os.getenv("RENDER") or os.getenv("VERCEL")):
    raise RuntimeError("Local persistence is not permitted in hosted deployments")

RAW_DATABASE_URL = ""  # Remote PostgreSQL is no longer an active backend.
DATABASE_CONFIGURED = bool(RAW_DATABASE_URL)
DATABASE_ENGINE_FALLBACK = False
LOCAL_DATABASE = not DATABASE_CONFIGURED and not (os.getenv("VERCEL") or os.getenv("RENDER") or os.getenv("SERVERLESS") == "1")

# Keep extraction/analyze available even before a production database is
# configured. Persistence calls will fail safely and the API layer falls back
# to in-process defaults; once DATABASE_URL is supplied, normal PostgreSQL
# persistence is used without any code change.
if not RAW_DATABASE_URL:
    if LOCAL_DATABASE:
        db_path = Path(os.getenv("LOCAL_DATABASE_PATH") or (Path(__file__).resolve().parents[1] / "data" / "rfq-local.sqlite3")).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        RAW_DATABASE_URL = "sqlite+pysqlite:///" + db_path.as_posix()
    else:
        RAW_DATABASE_URL = "sqlite+pysqlite:///:memory:"

if RAW_DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = RAW_DATABASE_URL.replace(
        "postgresql://",
        "postgresql+psycopg://",
        1,
    )
elif RAW_DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = RAW_DATABASE_URL.replace(
        "postgres://",
        "postgresql+psycopg://",
        1,
    )
else:
    DATABASE_URL = RAW_DATABASE_URL


class Base(DeclarativeBase):
    pass


# Use native JSONB on PostgreSQL and portable JSON on the local in-memory
# fallback. This keeps FastAPI upload/analyze usable without a configured DB.
JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class SettingsRecord(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class RateRecord(Base):
    __tablename__ = "rates"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    grade: Mapped[str] = mapped_column(String(180), default="")
    unit: Mapped[str] = mapped_column(String(30), default="job")
    price: Mapped[float] = mapped_column(Float, default=0)
    critical_score: Mapped[int] = mapped_column(Integer, default=50)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(String(64), default="")


class DrawingRecord(Base):
    __tablename__ = "drawings"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    file_hash: Mapped[str] = mapped_column(String(128), default="", index=True)
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    revision: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    material: Mapped[str] = mapped_column(Text, default="")
    thickness_mm: Mapped[float] = mapped_column(Float, default=0)
    weight_kg: Mapped[float] = mapped_column(Float, default=0)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[str] = mapped_column(String(64), default="")
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class ExtractionRecord(Base):
    __tablename__ = "extractions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    filename: Mapped[str] = mapped_column(Text, default="")
    file_hash: Mapped[str] = mapped_column(String(128), default="", index=True)
    source: Mapped[str] = mapped_column(String(60), default="")
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class ReviewRecord(Base):
    __tablename__ = "reviews"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    extraction_id: Mapped[str] = mapped_column(String(80), default="", index=True)
    file_hash: Mapped[str] = mapped_column(String(128), default="", index=True)
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class RevisionRecord(Base):
    __tablename__ = "revisions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    revision: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    material: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class QuotationRecord(Base):
    __tablename__ = "quotations"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    customer: Mapped[str] = mapped_column(Text, default="", index=True)
    drawing_no: Mapped[str] = mapped_column(String(160), default="", index=True)
    revision: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    selling_price: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(60), default="Draft", index=True)
    batch_mode: Mapped[str] = mapped_column(String(30), default="")
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class QuotationItemRecord(Base):
    __tablename__ = "quotation_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quotation_id: Mapped[str] = mapped_column(String(80), index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    revision: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    selling_price: Mapped[float] = mapped_column(Float, default=0)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class CostRowRecord(Base):
    __tablename__ = "cost_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_type: Mapped[str] = mapped_column(String(30), index=True)
    owner_id: Mapped[str] = mapped_column(String(80), index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    category: Mapped[str] = mapped_column(String(40), default="", index=True)
    item: Mapped[str] = mapped_column(Text, default="")
    quantity: Mapped[float] = mapped_column(Float, default=0)
    unit: Mapped[str] = mapped_column(String(30), default="")
    rate: Mapped[float] = mapped_column(Float, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class WorkspaceSessionRecord(Base):
    __tablename__ = "workspace_sessions"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    name: Mapped[str] = mapped_column(String(240), default="Quotation Dataset")
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    updated_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class WorkspaceFileRecord(Base):
    __tablename__ = "workspace_files"

    id: Mapped[str] = mapped_column(String(160), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), default="", index=True)
    filename: Mapped[str] = mapped_column(Text, default="")
    mime_type: Mapped[str] = mapped_column(String(160), default="application/octet-stream")
    role: Mapped[str] = mapped_column(String(40), default="drawing")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    file_hash: Mapped[str] = mapped_column(String(128), default="", index=True)
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class TrainingSampleRecord(Base):
    __tablename__ = "training_samples"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    created_at: Mapped[str] = mapped_column(String(64), default="", index=True)
    filename: Mapped[str] = mapped_column(Text, default="")
    content_type: Mapped[str] = mapped_column(String(120), default="")
    file_hash: Mapped[str] = mapped_column(String(128), default="", unique=True, index=True)
    extraction_id: Mapped[str] = mapped_column(String(80), default="", index=True)
    drawing_no: Mapped[str] = mapped_column(String(120), default="", index=True)
    customer: Mapped[str] = mapped_column(Text, default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    file_content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class DrawingCandidateRecord(Base):
    __tablename__ = "drawing_learning_candidates"
    file_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class LearningSampleRecord(Base):
    __tablename__ = "manufacturing_learning_samples"
    file_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class LearningBenchmarkSourceRecord(Base):
    __tablename__ = "manufacturing_learning_benchmark_sources"
    file_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), default="")


class DatasetMetaRecord(Base):
    __tablename__ = "dataset_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


class SystemStateRecord(Base):
    __tablename__ = "system_state"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON_TYPE, nullable=False)


if DATABASE_CONFIGURED:
    try:
        # Vercel/Supabase transaction-pooler deployments should not maintain a
        # second long-lived SQLAlchemy pool inside an ephemeral function instance.
        # NullPool gives each request a short connection and avoids stale/cold pool
        # failures. Traditional/local deployments retain the configurable pool.
        if os.getenv("VERCEL") or os.getenv("SERVERLESS") == "1":
            engine = create_engine(
                DATABASE_URL,
                pool_pre_ping=True,
                poolclass=NullPool,
                connect_args={"connect_timeout": 5},
            )
        else:
            engine = create_engine(
                DATABASE_URL,
                pool_pre_ping=True,
                pool_size=int(os.getenv("DB_POOL_SIZE", "3")),
                max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "2")),
                pool_timeout=10,
                pool_recycle=300,
            )
    except Exception as exc:
        DATABASE_ENGINE_FALLBACK = True
        # Missing/invalid DB driver or malformed production configuration must not
        # make the extraction API unimportable. Fall back to a shared in-memory
        # store; health will still report the configured remote DB as unavailable.
        print(f"[DB ENGINE WARNING] {type(exc).__name__}: {exc}")
        engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
else:
    # A single shared in-memory SQLite connection keeps optional local
    # persistence available across FastAPI worker threads when DATABASE_URL is
    # not configured. Without StaticPool, each connection gets a different
    # empty in-memory database and background saves report "no such table".
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 15},
        **({} if LOCAL_DATABASE else {"poolclass": StaticPool}),
    )

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


def _rate_to_dict(row: RateRecord) -> dict:
    return {
        "id": row.id,
        "category": row.category,
        "name": row.name,
        "grade": row.grade,
        "unit": row.unit,
        "price": row.price,
        "critical_score": row.critical_score,
        "active": row.active,
        "notes": row.notes,
        "updated_at": row.updated_at,
    }


def _drawing_primary_key(stable_source_id: str, id_type: str) -> str:
    """Return a stable key compatible with the deployed drawings.id type."""
    if "UUID" in str(id_type or "").upper():
        return str(uuid.uuid5(uuid.NAMESPACE_URL, stable_source_id))
    return stable_source_id


def _upsert_drawing(
    session,
    drawing: dict | None,
    file_hash: str = "",
    updated_at: str = "",
) -> None:
    """Upsert drawing data without assuming the database is on the newest schema.

    Some deployed databases were created with an older ``drawings`` table (for
    example one containing ``file_name`` but not ``file_hash``). Loading that row
    through the ORM makes SQLAlchemy SELECT every mapped column and raises
    ``UndefinedColumn`` before an update can happen.  This compatibility upsert
    intentionally uses only columns that actually exist in the connected table.

    ``init_database`` still performs additive migrations when the DB user has DDL
    permission.  This function is the safety net for existing installations where
    DDL is delayed/restricted, so analysis/review never fails just because one
    optional drawing-cache column is absent.
    """
    if not isinstance(drawing, dict):
        return

    drawing_no = str(drawing.get("drawing_no") or "")
    revision = str(drawing.get("revision") or "")
    stable_source_id = file_hash or (f"{drawing_no}::{revision}" if (drawing_no or revision) else "unknown")

    # Inspect the live schema before choosing the primary-key representation.
    # Older Supabase deployments used UUID for drawings.id while newer/local
    # schemas use VARCHAR. A SHA-256 hash is valid for VARCHAR but PostgreSQL
    # rejects it for UUID. Use a deterministic UUID5 only when the connected
    # column is actually UUID so the same drawing still upserts to the same row.
    connection = session.connection()
    column_info = inspect(connection).get_columns("drawings")
    existing_columns = {column["name"] for column in column_info}
    # The repository contains TWO distinct workflows. The authenticated ERP
    # owns public.drawings (tenant_id/rfq_id/storage_path), whereas the legacy
    # no-login quotation tool uses drawings as an optional denormalized cache.
    # Never insert into or change the ERP-owned table without a tenant/RFQ and
    # its authenticated upload flow. Review/extraction JSON is durably stored
    # in its own tables and must not be rolled back by this optional cache.
    if {"tenant_id", "rfq_id", "storage_path"} & existing_columns:
        return

    # An older third-party drawing table may have additional required fields.
    # Skip the optional mirror rather than failing the entire review transaction.
    for column in column_info:
        if (column["name"] not in {"id", "file_hash", "drawing_no", "revision",
                                   "description", "material", "thickness_mm",
                                   "weight_kg", "quantity", "updated_at", "payload"}
            and not column.get("nullable", True)
            and column.get("default") is None
            and column.get("identity") is None
            and column.get("computed") is None):
            return
    id_column = next((column for column in column_info if column["name"] == "id"), None)
    id_type = str((id_column or {}).get("type") or "").upper()
    drawing_id = _drawing_primary_key(stable_source_id, id_type)

    values: dict[str, Any] = {
        "id": drawing_id,
        "file_hash": file_hash,
        "drawing_no": drawing_no,
        "revision": revision,
        "description": str(drawing.get("description") or ""),
        "material": str(drawing.get("material") or ""),
        "thickness_mm": float(drawing.get("thickness_mm") or 0),
        "weight_kg": float(drawing.get("weight_kg") or 0),
        "quantity": max(1, int(drawing.get("quantity") or 1)),
        "updated_at": updated_at,
        "payload": drawing,
    }

    # Never reference a column that is not physically present in the current
    # database. ``column_info`` above came from this same transaction connection.
    usable = {key: value for key, value in values.items() if key in existing_columns}

    if "id" not in usable:
        # A malformed legacy table should not be allowed to break the primary
        # analysis flow. Other extraction/review tables still retain the payload.
        return

    insert_columns = list(usable.keys())
    quoted_columns = ", ".join(f'"{name}"' for name in insert_columns)
    bind_names = ", ".join(f':{name}' for name in insert_columns)
    update_columns = [name for name in insert_columns if name != "id"]

    if update_columns:
        update_sql = ", ".join(
            f'"{name}" = EXCLUDED."{name}"' for name in update_columns
        )
        conflict_sql = f" ON CONFLICT (id) DO UPDATE SET {update_sql}"
    else:
        conflict_sql = " ON CONFLICT (id) DO NOTHING"

    # JSONB needs an explicit cast when using a textual statement.
    if "payload" in usable:
        bind_names = ", ".join(
            "CAST(:payload AS JSONB)" if name == "payload" and connection.dialect.name == "postgresql" else f':{name}'
            for name in insert_columns
        )
        usable["payload"] = json.dumps(drawing)

    session.execute(
        text(
            f'INSERT INTO drawings ({quoted_columns}) VALUES ({bind_names})'
            f'{conflict_sql}'
        ),
        usable,
    )


def _replace_cost_rows(
    session,
    owner_type: str,
    owner_id: str,
    rows: list[dict],
) -> None:
    session.execute(
        delete(CostRowRecord).where(
            CostRowRecord.owner_type == owner_type,
            CostRowRecord.owner_id == owner_id,
        )
    )

    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            continue

        session.add(
            CostRowRecord(
                owner_type=owner_type,
                owner_id=owner_id,
                line_no=index,
                category=str(row.get("category") or ""),
                item=str(row.get("item") or ""),
                quantity=float(row.get("costingQty") or 0),
                unit=str(row.get("unit") or ""),
                rate=float(row.get("rate") or 0),
                cost=float(row.get("cost") or 0),
                payload=row,
            )
        )


SYSTEM_STATE_STORES = {"actuals", "approvals", "audit", "workbook_rate_import_v76"}


def load_store(name: str, default: Any):
    with SessionLocal() as session:
        if name in SYSTEM_STATE_STORES:
            row = session.get(SystemStateRecord, name)
            return row.payload if row is not None else default

        if name == "settings":
            row = session.get(SettingsRecord, 1)
            return row.payload if row else default

        if name == "dataset_meta":
            row = session.get(DatasetMetaRecord, 1)
            return row.payload if row else default

        if name == "rates":
            rows = session.scalars(
                select(RateRecord).order_by(
                    RateRecord.category,
                    RateRecord.name,
                    RateRecord.grade,
                )
            ).all()
            sheet_meta = session.get(SystemStateRecord, "sheet_rate_metadata_v153")
            metadata = sheet_meta.payload if sheet_meta else {}
            return [{**_rate_to_dict(row), **metadata.get(row.id, {})} for row in rows] if rows else default

        if name == "extractions":
            rows = session.scalars(
                select(ExtractionRecord).order_by(
                    ExtractionRecord.created_at,
                    ExtractionRecord.id,
                )
            ).all()
            return [row.payload for row in rows] if rows else default

        if name == "reviews":
            rows = session.scalars(
                select(ReviewRecord).order_by(
                    ReviewRecord.created_at,
                    ReviewRecord.id,
                )
            ).all()
            return [row.payload for row in rows] if rows else default

        if name == "revisions":
            rows = session.scalars(
                select(RevisionRecord).order_by(
                    RevisionRecord.created_at,
                    RevisionRecord.id,
                )
            ).all()
            return [row.payload for row in rows] if rows else default

        if name == "quotations":
            rows = session.scalars(
                select(QuotationRecord).order_by(
                    QuotationRecord.created_at,
                    QuotationRecord.id,
                )
            ).all()
            return [row.payload for row in rows] if rows else default

    return default


def save_store(name: str, data: Any, *, _session=None, _removed_ids=None) -> None:
    with (SessionLocal.begin() if _session is None else nullcontext(_session)) as session:
        if name in SYSTEM_STATE_STORES:
            row = session.get(SystemStateRecord, name)
            if row is None:
                session.add(SystemStateRecord(key=name, payload=data))
            else:
                row.payload = data
            return

        if name == "settings":
            row = session.get(SettingsRecord, 1)
            payload = dict(data or {})
            if row is None:
                session.add(SettingsRecord(id=1, payload=payload))
            else:
                row.payload = payload
            return

        if name == "dataset_meta":
            row = session.get(DatasetMetaRecord, 1)
            payload = dict(data or {})
            if row is None:
                session.add(DatasetMetaRecord(id=1, payload=payload))
            else:
                row.payload = payload
            return

        if name == "rates":
            incoming = {
                str(item.get("id")): item
                for item in (data or [])
                if isinstance(item, dict) and item.get("id")
            }

            sheet_keys = ('length_mm','width_mm','thickness_mm','density_kg_m3','sheet_size','sheet_weight_kg','sheet_reference','user_edited')
            metadata = {rid: {key: item[key] for key in sheet_keys if item.get(key) is not None}
                        for rid, item in incoming.items() if item.get('unit') == 'sheet' or item.get('user_edited')}
            state = session.get(SystemStateRecord, 'sheet_rate_metadata_v153')
            if state is None:
                session.add(SystemStateRecord(key='sheet_rate_metadata_v153', payload=metadata))
            else:
                state.payload = metadata
            existing_ids = set(
                session.scalars(select(RateRecord.id)).all()
            )

            for removed_id in existing_ids - set(incoming):
                session.execute(
                    delete(RateRecord).where(RateRecord.id == removed_id)
                )

            for rate_id, item in incoming.items():
                row = session.get(RateRecord, rate_id)

                values = {
                    "id": rate_id,
                    "category": str(item.get("category") or "OTHER"),
                    "name": str(item.get("name") or ""),
                    "grade": str(item.get("grade") or ""),
                    "unit": str(item.get("unit") or "job"),
                    "price": float(item.get("price") or 0),
                    "critical_score": int(item.get("critical_score") or 0),
                    "active": bool(item.get("active", True)),
                    "notes": str(item.get("notes") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                }

                if row is None:
                    session.add(RateRecord(**values))
                else:
                    for key, value in values.items():
                        setattr(row, key, value)
            return

        if name == "extractions":
            incoming_ids = set()

            for item in data or []:
                if not isinstance(item, dict):
                    continue

                item_id = str(item.get("id") or "")
                if not item_id:
                    continue

                incoming_ids.add(item_id)
                row = session.get(ExtractionRecord, item_id)
                drawing = item.get("drawing") or {}

                values = {
                    "id": item_id,
                    "created_at": str(item.get("created_at") or ""),
                    "filename": str(item.get("filename") or ""),
                    "file_hash": str(item.get("file_hash") or ""),
                    "source": str(item.get("source") or ""),
                    "drawing_no": str(drawing.get("drawing_no") or ""),
                    "payload": item,
                }

                if row is None:
                    session.add(ExtractionRecord(**values))
                else:
                    for key, value in values.items():
                        setattr(row, key, value)

                _upsert_drawing(
                    session,
                    drawing,
                    str(item.get("file_hash") or ""),
                    str(item.get("created_at") or ""),
                )

            existing_ids = set(
                session.scalars(select(ExtractionRecord.id)).all()
            )

            for removed_id in existing_ids - incoming_ids:
                session.execute(
                    delete(ExtractionRecord).where(
                        ExtractionRecord.id == removed_id
                    )
                )
            return

        if name == "reviews":
            incoming_ids = set()

            for item in data or []:
                if not isinstance(item, dict):
                    continue

                item_id = str(item.get("id") or "")
                if not item_id:
                    continue

                incoming_ids.add(item_id)
                row = session.get(ReviewRecord, item_id)
                drawing = item.get("drawing") or {}

                values = {
                    "id": item_id,
                    "created_at": str(item.get("created_at") or ""),
                    "extraction_id": str(item.get("extraction_id") or ""),
                    "file_hash": str(item.get("file_hash") or ""),
                    "drawing_no": str(drawing.get("drawing_no") or ""),
                    "payload": item,
                }

                if row is None:
                    session.add(ReviewRecord(**values))
                else:
                    for key, value in values.items():
                        setattr(row, key, value)

                _upsert_drawing(
                    session,
                    drawing,
                    str(item.get("file_hash") or ""),
                    str(item.get("created_at") or ""),
                )

                _replace_cost_rows(
                    session,
                    "review",
                    item_id,
                    item.get("rows") or [],
                )

            existing_ids = set(
                session.scalars(select(ReviewRecord.id)).all()
            )

            for removed_id in existing_ids - incoming_ids:
                session.execute(
                    delete(ReviewRecord).where(
                        ReviewRecord.id == removed_id
                    )
                )
                session.execute(
                    delete(CostRowRecord).where(
                        CostRowRecord.owner_type == "review",
                        CostRowRecord.owner_id == removed_id,
                    )
                )
            return

        if name == "revisions":
            incoming_ids = set()

            for item in data or []:
                if not isinstance(item, dict):
                    continue

                item_id = str(item.get("id") or "")
                if not item_id:
                    continue

                incoming_ids.add(item_id)
                row = session.get(RevisionRecord, item_id)

                values = {
                    "id": item_id,
                    "created_at": str(item.get("created_at") or ""),
                    "drawing_no": str(item.get("drawing_no") or ""),
                    "revision": str(item.get("revision") or ""),
                    "description": str(item.get("description") or ""),
                    "material": str(item.get("material") or ""),
                    "note": str(item.get("note") or ""),
                    "payload": item,
                }

                if row is None:
                    session.add(RevisionRecord(**values))
                else:
                    for key, value in values.items():
                        setattr(row, key, value)

            existing_ids = set(
                session.scalars(select(RevisionRecord.id)).all()
            )

            for removed_id in existing_ids - incoming_ids:
                session.execute(
                    delete(RevisionRecord).where(
                        RevisionRecord.id == removed_id
                    )
                )
            return

        if name == "quotations":
            incoming_ids = set()

            for item in data or []:
                if not isinstance(item, dict):
                    continue

                item_id = str(item.get("id") or "")
                if not item_id:
                    continue

                incoming_ids.add(item_id)
                row = session.get(QuotationRecord, item_id)

                values = {
                    "id": item_id,
                    "created_at": str(item.get("created_at") or ""),
                    "customer": str(item.get("customer") or ""),
                    "drawing_no": str(item.get("drawing_no") or ""),
                    "revision": str(item.get("revision") or ""),
                    "description": str(item.get("description") or ""),
                    "selling_price": float(item.get("selling_price") or 0),
                    "status": str(item.get("status") or "Draft"),
                    "batch_mode": str(item.get("batch_mode") or ""),
                    "payload": item,
                }

                if row is None:
                    session.add(QuotationRecord(**values))
                else:
                    for key, value in values.items():
                        setattr(row, key, value)

                session.execute(
                    delete(QuotationItemRecord).where(
                        QuotationItemRecord.quotation_id == item_id
                    )
                )
                session.execute(
                    delete(CostRowRecord).where(
                        CostRowRecord.owner_type == "quotation",
                        CostRowRecord.owner_id == item_id,
                    )
                )

                session.execute(delete(CostRowRecord).where(
                    CostRowRecord.owner_type == "quotation_item",
                    CostRowRecord.owner_id.startswith(f"{item_id}:"),
                ))

                if isinstance(item.get("items"), list):
                    for line_no, quote_item in enumerate(item["items"], 1):
                        drawing = quote_item.get("drawing") or {}
                        summary = quote_item.get("summary") or {}
                        rows = quote_item.get("rows") or []

                        session.add(
                            QuotationItemRecord(
                                quotation_id=item_id,
                                line_no=line_no,
                                drawing_no=str(
                                    drawing.get("drawing_no") or ""
                                ),
                                revision=str(
                                    drawing.get("revision") or ""
                                ),
                                description=str(
                                    drawing.get("description") or ""
                                ),
                                quantity=max(
                                    1,
                                    int(drawing.get("quantity") or 1),
                                ),
                                selling_price=float(
                                    summary.get("selling_price") or 0
                                ),
                                payload=quote_item,
                            )
                        )

                        _replace_cost_rows(
                            session,
                            "quotation_item",
                            f"{item_id}:{line_no}",
                            rows,
                        )
                else:
                    drawing = item.get("drawing") or {}
                    summary = item.get("summary") or {}
                    rows = item.get("rows") or []

                    session.add(
                        QuotationItemRecord(
                            quotation_id=item_id,
                            line_no=1,
                            drawing_no=str(
                                drawing.get("drawing_no")
                                or item.get("drawing_no")
                                or ""
                            ),
                            revision=str(
                                drawing.get("revision")
                                or item.get("revision")
                                or ""
                            ),
                            description=str(
                                drawing.get("description")
                                or item.get("description")
                                or ""
                            ),
                            quantity=max(
                                1,
                                int(drawing.get("quantity") or 1),
                            ),
                            selling_price=float(
                                summary.get("selling_price")
                                or item.get("selling_price")
                                or 0
                            ),
                            payload={
                                "drawing": drawing,
                                "summary": summary,
                                "rows": rows,
                            },
                        )
                    )

                    _replace_cost_rows(
                        session,
                        "quotation",
                        item_id,
                        rows,
                    )

            existing_ids = (set(session.scalars(select(QuotationRecord.id)).all())
                            if _removed_ids is None else set(_removed_ids))

            for removed_id in existing_ids - incoming_ids:
                session.execute(
                    delete(QuotationRecord).where(
                        QuotationRecord.id == removed_id
                    )
                )
                session.execute(
                    delete(QuotationItemRecord).where(
                        QuotationItemRecord.quotation_id == removed_id
                    )
                )
                session.execute(
                    delete(CostRowRecord).where(
                        CostRowRecord.owner_type.in_(
                            ["quotation", "quotation_item"]
                        ),
                        ((CostRowRecord.owner_type == "quotation") & (CostRowRecord.owner_id == removed_id)) |
                        ((CostRowRecord.owner_type == "quotation_item") & CostRowRecord.owner_id.startswith(f"{removed_id}:")),
                    )
                )
            return

        raise ValueError(f"Unsupported database store: {name}")



def append_extraction_record(item: dict) -> None:
    """Insert one extraction without loading/re-writing the full extraction table."""
    if not isinstance(item, dict):
        return

    item_id = str(item.get("id") or "")
    if not item_id:
        return

    drawing = item.get("drawing") or {}

    with SessionLocal.begin() as session:
        row = session.get(ExtractionRecord, item_id)

        values = {
            "id": item_id,
            "created_at": str(item.get("created_at") or ""),
            "filename": str(item.get("filename") or ""),
            "file_hash": str(item.get("file_hash") or ""),
            "source": str(item.get("source") or ""),
            "drawing_no": str(drawing.get("drawing_no") or ""),
            "payload": item,
        }

        if row is None:
            session.add(ExtractionRecord(**values))
        else:
            for key, value in values.items():
                setattr(row, key, value)

        _upsert_drawing(
            session,
            drawing,
            str(item.get("file_hash") or ""),
            str(item.get("created_at") or ""),
        )


def append_review_record(item: dict) -> int:
    """Insert one engineer review and its costing rows."""
    if not isinstance(item, dict):
        return 0

    item_id = str(item.get("id") or "")
    if not item_id:
        return 0

    drawing = item.get("drawing") or {}

    with SessionLocal.begin() as session:
        row = session.get(ReviewRecord, item_id)

        values = {
            "id": item_id,
            "created_at": str(item.get("created_at") or ""),
            "extraction_id": str(item.get("extraction_id") or ""),
            "file_hash": str(item.get("file_hash") or ""),
            "drawing_no": str(drawing.get("drawing_no") or ""),
            "payload": item,
        }

        if row is None:
            session.add(ReviewRecord(**values))
        else:
            for key, value in values.items():
                setattr(row, key, value)

        _upsert_drawing(
            session,
            drawing,
            str(item.get("file_hash") or ""),
            str(item.get("created_at") or ""),
        )

        _replace_cost_rows(
            session,
            "review",
            item_id,
            item.get("rows") or [],
        )

    with SessionLocal() as session:
        return int(
            session.scalar(
                select(func.count()).select_from(ReviewRecord)
            ) or 0
        )




def latest_extraction_by_hash(file_hash: str) -> dict | None:
    """Return the newest successful extraction for one exact drawing hash."""
    if not file_hash:
        return None

    with SessionLocal() as session:
        row = session.scalars(
            select(ExtractionRecord)
            .where(ExtractionRecord.file_hash == file_hash)
            .order_by(ExtractionRecord.created_at.desc())
            .limit(1)
        ).first()
        return row.payload if row else None

def latest_review_by_hash(file_hash: str) -> dict | None:
    """Return the newest reviewed correction for one exact drawing hash."""
    if not file_hash:
        return None

    with SessionLocal() as session:
        row = session.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.file_hash == file_hash)
            .order_by(ReviewRecord.created_at.desc())
            .limit(1)
        ).first()

        return row.payload if row else None


def upsert_training_sample(item: dict, file_content: bytes) -> tuple[dict, int]:
    """
    Curated training store. One source drawing hash maps to one current approved
    training sample, so repeatedly sending the same drawing updates it instead
    of overweighting the dataset with duplicates.
    """
    if not isinstance(item, dict):
        raise ValueError("Training sample payload is invalid.")

    file_hash = str(item.get("file_hash") or "")
    if not file_hash:
        raise ValueError("Training sample file_hash is required.")

    sample_id = str(item.get("id") or f"TRN-{file_hash[:16].upper()}")
    drawing = item.get("drawing") or {}

    with SessionLocal.begin() as session:
        row = session.scalars(
            select(TrainingSampleRecord)
            .where(TrainingSampleRecord.file_hash == file_hash)
            .limit(1)
        ).first()

        values = {
            "id": sample_id,
            "created_at": str(item.get("created_at") or ""),
            "filename": str(item.get("filename") or ""),
            "content_type": str(item.get("content_type") or ""),
            "file_hash": file_hash,
            "extraction_id": str(item.get("extraction_id") or ""),
            "drawing_no": str(drawing.get("drawing_no") or ""),
            "customer": str(item.get("customer") or ""),
            "file_size": len(file_content or b""),
            "file_content": file_content,
            "payload": item,
        }

        if row is None:
            row = TrainingSampleRecord(**values)
            session.add(row)
        else:
            # Preserve the original stable DB id while replacing the approved target.
            values["id"] = row.id
            for key, value in values.items():
                setattr(row, key, value)

        _upsert_drawing(
            session,
            drawing,
            file_hash,
            str(item.get("created_at") or ""),
        )

    with SessionLocal() as session:
        count = int(
            session.scalar(
                select(func.count()).select_from(TrainingSampleRecord)
            ) or 0
        )

    return item, count


def training_samples_for_export() -> list[tuple[dict, bytes, str]]:
    with SessionLocal() as session:
        rows = session.scalars(
            select(TrainingSampleRecord).order_by(
                TrainingSampleRecord.created_at,
                TrainingSampleRecord.id,
            )
        ).all()

        return [
            (row.payload, bytes(row.file_content or b""), row.filename)
            for row in rows
        ]


def dataset_counts_fast() -> dict:
    """Small aggregate queries used by the dashboard instead of loading all JSON payloads."""
    with SessionLocal() as session:
        return {
            "extractions": int(
                session.scalar(
                    select(func.count()).select_from(ExtractionRecord)
                ) or 0
            ),
            "reviews": int(
                session.scalar(
                    select(func.count()).select_from(ReviewRecord)
                ) or 0
            ),
            "training_samples": int(
                session.scalar(
                    select(func.count()).select_from(TrainingSampleRecord)
                ) or 0
            ),
            "unique_files": int(
                session.scalar(
                    select(
                        func.count(
                            func.distinct(ExtractionRecord.file_hash)
                        )
                    )
                ) or 0
            ),
        }

def database_stats() -> dict:
    with SessionLocal() as session:
        return {
            "drawings": session.scalar(
                select(func.count()).select_from(DrawingRecord)
            ) or 0,
            "rates": session.scalar(
                select(func.count()).select_from(RateRecord)
            ) or 0,
            "extractions": session.scalar(
                select(func.count()).select_from(ExtractionRecord)
            ) or 0,
            "reviews": session.scalar(
                select(func.count()).select_from(ReviewRecord)
            ) or 0,
            "training_samples": session.scalar(
                select(func.count()).select_from(TrainingSampleRecord)
            ) or 0,
            "revisions": session.scalar(
                select(func.count()).select_from(RevisionRecord)
            ) or 0,
            "quotations": session.scalar(
                select(func.count()).select_from(QuotationRecord)
            ) or 0,
            "quotation_items": session.scalar(
                select(func.count()).select_from(QuotationItemRecord)
            ) or 0,
            "cost_rows": session.scalar(
                select(func.count()).select_from(CostRowRecord)
            ) or 0,
        }


def db_ping() -> bool:
    if (not DATABASE_CONFIGURED and not LOCAL_DATABASE) or DATABASE_ENGINE_FALLBACK:
        return False
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def _table_has_data(name: str) -> bool:
    with SessionLocal() as session:
        model = {
            "settings": SettingsRecord,
            "rates": RateRecord,
            "extractions": ExtractionRecord,
            "reviews": ReviewRecord,
            "quotations": QuotationRecord,
            "revisions": RevisionRecord,
            "dataset_meta": DatasetMetaRecord,
        }[name]

        count = session.scalar(
            select(func.count()).select_from(model)
        ) or 0

        return count > 0


def migrate_legacy_json(data_dir: Path) -> dict:
    state_key = "legacy_json_v1"

    with SessionLocal() as session:
        existing = session.get(SystemStateRecord, state_key)
        if existing:
            return existing.payload

    migrated: list[str] = []
    skipped: list[str] = []

    for name in [
        "settings",
        "rates",
        "extractions",
        "reviews",
        "quotations",
        "revisions",
        "dataset_meta",
    ]:
        path = data_dir / f"{name}.json"

        if not path.exists():
            continue

        if _table_has_data(name):
            skipped.append(name)
            continue

        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            save_store(name, value)
            migrated.append(name)
        except Exception:
            skipped.append(name)

    result = {
        "migrated": migrated,
        "skipped": skipped,
    }

    with SessionLocal.begin() as session:
        session.add(
            SystemStateRecord(
                key=state_key,
                payload=result,
            )
        )

    return result


def save_workspace_session_db(
    session_id: str,
    name: str,
    payload: dict,
    stamp: str,
) -> dict:
    with SessionLocal.begin() as session:
        row = session.get(WorkspaceSessionRecord, session_id)
        if row is None:
            row = WorkspaceSessionRecord(
                id=session_id,
                name=name or "Quotation Dataset",
                created_at=stamp,
                updated_at=stamp,
                payload=payload or {},
            )
            session.add(row)
        else:
            row.name = name or row.name
            row.updated_at = stamp
            row.payload = payload or {}
    return {"status": "saved", "id": session_id, "updated_at": stamp}


def save_workspace_file_db(
    session_id: str,
    file_id: str,
    filename: str,
    mime_type: str,
    role: str,
    size_bytes: int,
    file_hash: str,
    content: bytes,
    stamp: str,
) -> dict:
    with SessionLocal.begin() as session:
        row = session.get(WorkspaceFileRecord, file_id)
        if row is None:
            session.add(
                WorkspaceFileRecord(
                    id=file_id,
                    session_id=session_id,
                    filename=filename,
                    mime_type=mime_type,
                    role=role,
                    size_bytes=size_bytes,
                    file_hash=file_hash,
                    created_at=stamp,
                    content=content,
                )
            )
    return {
        "status": "uploaded",
        "id": file_id,
        "filename": filename,
        "role": role,
        "size_bytes": size_bytes,
        "file_hash": file_hash,
    }


def get_workspace_session_db(session_id: str) -> dict | None:
    with SessionLocal() as session:
        row = session.get(WorkspaceSessionRecord, session_id)
        if row is None:
            return None

        files = session.execute(
            select(WorkspaceFileRecord).where(
                WorkspaceFileRecord.session_id == session_id
            )
        ).scalars().all()

        return {
            "id": row.id,
            "name": row.name,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "payload": row.payload,
            "files": [
                {
                    "id": item.id,
                    "filename": item.filename,
                    "mime_type": item.mime_type,
                    "role": item.role,
                    "size_bytes": item.size_bytes,
                    "file_hash": item.file_hash,
                }
                for item in files
            ],
        }


def list_workspace_sessions_db() -> list[dict]:
    with SessionLocal() as session:
        rows = session.execute(
            select(WorkspaceSessionRecord)
            .order_by(WorkspaceSessionRecord.updated_at.desc())
            .limit(100)
        ).scalars().all()

        return [
            {
                "id": row.id,
                "name": row.name,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "payload": row.payload,
            }
            for row in rows
        ]


def get_workspace_file_db(session_id: str, file_id: str) -> dict | None:
    with SessionLocal() as session:
        row = session.get(WorkspaceFileRecord, file_id)
        if row is None or row.session_id != session_id:
            return None
        return {
            "filename": row.filename,
            "mime_type": row.mime_type,
            "content": bytes(row.content),
        }


def delete_workspace_session_db(session_id: str) -> None:
    with SessionLocal.begin() as session:
        session.query(WorkspaceFileRecord).filter(
            WorkspaceFileRecord.session_id == session_id
        ).delete()
        row = session.get(WorkspaceSessionRecord, session_id)
        if row is not None:
            session.delete(row)


def _ensure_schema_compatibility() -> dict:
    """Apply additive, non-destructive compatibility migrations.

    Each DDL statement runs in its own transaction. This is important for hosted
    PostgreSQL: if one optional ALTER/INDEX operation is not permitted, PostgreSQL
    marks that transaction aborted. Running operations independently lets the app
    continue and the runtime compatibility upsert still supports the legacy table.
    """
    applied: list[str] = []
    warnings: list[str] = []

    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
    except Exception as exc:
        return {
            "applied": applied,
            "warnings": [f"Schema inspection unavailable: {type(exc).__name__}"],
        }

    if "drawings" not in tables:
        return {"applied": applied, "warnings": warnings}

    existing = {column["name"] for column in inspector.get_columns("drawings")}
    if {"tenant_id", "rfq_id", "storage_path"} & existing:
        # The tenant-based ERP owns this table. Its schema must never be
        # extended by the unrelated legacy quotation-cache migration.
        return {"applied": applied, "warnings": warnings}
    required_columns = {
        "file_hash": "VARCHAR(128) DEFAULT ''",
        "drawing_no": "VARCHAR(120) DEFAULT ''",
        "revision": "VARCHAR(80) DEFAULT ''",
        "description": "TEXT DEFAULT ''",
        "material": "TEXT DEFAULT ''",
        "thickness_mm": "DOUBLE PRECISION DEFAULT 0",
        "weight_kg": "DOUBLE PRECISION DEFAULT 0",
        "quantity": "INTEGER DEFAULT 1",
        "updated_at": "VARCHAR(64) DEFAULT ''",
        "payload": "JSONB DEFAULT '{}'::jsonb",
    }

    for name, sql_type in required_columns.items():
        if name in existing:
            continue
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(f'ALTER TABLE drawings ADD COLUMN IF NOT EXISTS "{name}" {sql_type}')
                )
            applied.append(f"drawings.{name}")
            existing.add(name)
        except Exception as exc:
            warnings.append(
                f"Could not add drawings.{name}: {type(exc).__name__}; legacy-compatible mode remains active."
            )

    for index_name, column_name in (
        ("ix_drawings_file_hash", "file_hash"),
        ("ix_drawings_drawing_no", "drawing_no"),
    ):
        if column_name not in existing:
            continue
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        f'CREATE INDEX IF NOT EXISTS "{index_name}" '
                        f'ON drawings ("{column_name}")'
                    )
                )
        except Exception as exc:
            warnings.append(
                f"Could not create {index_name}: {type(exc).__name__}."
            )

    return {"applied": applied, "warnings": warnings}

def init_database(legacy_data_dir: Path | None = None) -> dict:
    Base.metadata.create_all(engine)
    schema_migration = _ensure_schema_compatibility()

    migration = {
        "migrated": [],
        "skipped": [],
    }

    if legacy_data_dir is not None:
        migration = migrate_legacy_json(legacy_data_dir)

    return {
        "database": "connected",
        "schema_migration": schema_migration,
        "legacy_migration": migration,
    }


def training_sample_exists(file_hash):
    with SessionLocal() as session:
        return session.scalar(select(TrainingSampleRecord.id).where(TrainingSampleRecord.file_hash==file_hash).limit(1)) is not None


def save_learning_benchmark_source(file_hash, content, mime_type):
    with SessionLocal.begin() as session:
        session.merge(LearningBenchmarkSourceRecord(file_hash=file_hash, content=content, content_type=mime_type))


def save_learning_sample(record):
    with SessionLocal.begin() as session:
        session.merge(LearningSampleRecord(file_hash=record["file_hash"], updated_at=record["updated_at"], payload=record))


def get_learning_sample(file_hash):
    with SessionLocal() as session:
        row = session.get(LearningSampleRecord, file_hash)
        return row.payload if row else None


def list_weight_training_metadata(limit=100):
    # Read only metadata, never the original drawings or attachments.
    with SessionLocal() as session:
        return list(session.scalars(select(TrainingSampleRecord.payload).order_by(TrainingSampleRecord.created_at.desc()).limit(limit)))


def list_learning_samples(limit=200):
    with SessionLocal() as session:
        return list(session.scalars(select(LearningSampleRecord.payload).order_by(LearningSampleRecord.updated_at.desc()).limit(limit)))


def save_drawing_candidate(record, content, initial_only=False):
    with SessionLocal.begin() as session:
        if initial_only:
            from sqlalchemy.dialects.sqlite import insert
            session.execute(insert(DrawingCandidateRecord).values(file_hash=record["file_hash"], payload=record, content=content).on_conflict_do_nothing(index_elements=["file_hash"]))
        else:
            session.merge(DrawingCandidateRecord(file_hash=record["file_hash"], payload=record, content=content))


def drawing_candidates_for_export():
    with SessionLocal() as session:
        return [(row.payload, bytes(row.content)) for row in session.scalars(select(DrawingCandidateRecord).order_by(DrawingCandidateRecord.file_hash))]


def mutate_rate_db(rate_id, transform, setting_field=None, defaults=None, write_setting=True):
    """Persist only the selected rate and its commercial setting, atomically."""
    with SessionLocal.begin() as session:
        row = session.get(RateRecord, rate_id)
        state = session.get(SystemStateRecord, 'sheet_rate_metadata_v153')
        metadata = dict(state.payload or {}) if state else {}
        previous = {**_rate_to_dict(row), **metadata.get(rate_id, {})} if row else None
        item = transform(previous)
        if setting_field:
            settings = session.get(SettingsRecord, 1)
            payload = {**(defaults or {}), **(settings.payload if settings else {})}
            if not write_setting:
                item['price'] = payload[setting_field]
        if row is None:
            row = RateRecord(id=rate_id)
            session.add(row)
        for key in ('category','name','grade','unit','price','critical_score','active','notes','updated_at'):
            setattr(row, key, item[key])
        extra = {key: item[key] for key in ('length_mm','width_mm','thickness_mm','density_kg_m3','sheet_size','sheet_weight_kg','sheet_reference','user_edited') if item.get(key) is not None}
        metadata[rate_id] = extra
        if state is None:
            session.add(SystemStateRecord(key='sheet_rate_metadata_v153', payload=metadata))
        else:
            state.payload = metadata
        if setting_field and write_setting:
            payload[setting_field] = item['price']
            if settings is None:
                session.add(SettingsRecord(id=1, payload=payload))
            else:
                settings.payload = payload
        return item


# Production persistence uses Firebase; retain local SQLite for offline development
# and the existing regression suite. Never fall back to SQLite on Firebase failure.
if PERSISTENCE_BACKEND == "firebase":
    from app.firebase_store import repository, PersistenceError
    DATABASE_CONFIGURED = bool(os.getenv("FIREBASE_PROJECT_ID", "").strip())
    LOCAL_DATABASE = False
    DATABASE_ENGINE_FALLBACK = False
    def load_store(name, default): return repository().load(name, default)
    def save_store(name, data): return repository().save(name, data)
    def mutate_rate_db(rate_id, transform, setting_field=None, defaults=None, write_setting=True): return repository().mutate_rate(rate_id, transform, setting_field, defaults, write_setting)
    def append_extraction_record(item): return repository().append("extractions", item)
    def append_review_record(item):
        repository().append("reviews", item)
        return len(repository().entries("reviews"))
    def latest_extraction_by_hash(file_hash): return repository().latest("extractions", file_hash)
    def latest_review_by_hash(file_hash): return repository().latest("reviews", file_hash)
    def upsert_training_sample(item, file_content): return repository().training(item, file_content)
    def training_samples_for_export(): return repository().export_training()
    def dataset_counts_fast(): return repository().counts()
    def database_stats(): return repository().stats()
    def db_ping():
        try: return repository().ping()
        except Exception: return False
    def init_database(legacy_data_dir=None): return repository().init(legacy_data_dir)
    def save_workspace_session_db(session_id,name,payload,stamp): return repository().session(session_id,name,payload,stamp)
    def save_workspace_file_db(session_id,file_id,filename,mime_type,role,size_bytes,file_hash,content,stamp): return repository().file(session_id,file_id,filename,mime_type,role,size_bytes,file_hash,content,stamp)
    def get_workspace_session_db(session_id): return repository().get_session(session_id)
    def list_workspace_sessions_db():
        r=repository(); return sorted([r.unpack(x) for x in r.entries("workspace_sessions")], key=lambda x:x["updated_at"], reverse=True)[:100]
    def get_workspace_file_db(session_id,file_id): return repository().get_file(session_id,file_id)
    def delete_workspace_session_db(session_id): return repository().delete_session(session_id)

    def save_learning_sample(record):
        repository().write("learning_samples", record["file_hash"], record, updated_at=record["updated_at"])
    def get_learning_sample(file_hash):
        r=repository(); item=r.get("learning_samples",file_hash); return r.unpack(item) if item else None
    def list_weight_training_metadata(limit=100):
        r=repository()
        def read():
            records = r.col("training_samples").order_by("created_at", direction="DESCENDING").limit(limit).stream(timeout=12,retry=None)
            result=[]
            for snap in records:
                packed=snap.to_dict()
                # Legacy large records may reference ephemeral local files. Skip
                # these rather than downloading any blobs for a weight estimate.
                if 'blob' in packed: continue
                item=r.unpack(packed).get('sample')
                if isinstance(item,dict): result.append(item)
            return result
        return r.cached_read('weight-training:100', lambda:r.guard.run(read)) if limit == 100 else r.guard.run(read)

    def list_learning_samples(limit=200):
        r=repository()
        read = lambda:r.guard.run(lambda:[r.unpack(s.to_dict()) for s in r.col("learning_samples").order_by("updated_at",direction="DESCENDING").limit(limit).stream(timeout=12,retry=None)])
        return r.cached_read(f"learning:{limit}",read) if limit == 100 else read()
    def training_sample_exists(file_hash): return repository().get("training_samples",file_hash) is not None
    def save_learning_benchmark_source(file_hash, content, mime_type):
        r=repository()
        path=r.put_blob("learning_benchmarks",content,mime_type)
        r.write("learning_benchmark_sources",file_hash,{"content_path":path,"content_type":mime_type})

    def save_drawing_candidate(record, content, initial_only=False):
        r=repository()
        path=r.put_blob("drawings",content,record["content_type"])
        payload={"sample":record,"path":path}
        if initial_only:
            from google.api_core.exceptions import AlreadyExists
            data={"id":record["file_hash"],**r.pack(payload)}
            try:
                r.guard.run(lambda:r.ref("drawing_learning_candidates",record["file_hash"]).create(data,timeout=15,retry=None))
            except AlreadyExists:
                pass  # Never replace a newer browser review with initial extraction.
        else:
            r.write("drawing_learning_candidates",record["file_hash"],payload)
    def drawing_candidates_for_export():
        r=repository()
        result=[]
        for item in r.entries("drawing_learning_candidates"):
            data=r.unpack(item)
            result.append((data["sample"],r.get_blob(data["path"])))
        return result


def mutate_quotations(ids, operation):
    """Atomic targeted mutation. Callback returns (replacement records, result)."""
    ids = list(dict.fromkeys(ids))
    if PERSISTENCE_BACKEND == "firebase":
        from app.firebase_store import repository
        return repository().mutate_quotations(ids, operation)
    with SessionLocal.begin() as session:
        # Acquire SQLite's writer lock BEFORE reading, including across workers.
        session.execute(text("BEGIN IMMEDIATE"))
        current = [row.payload for row in session.scalars(select(QuotationRecord).where(QuotationRecord.id.in_(ids))).all()] if ids else []
        records, result = operation(current)
        save_store("quotations", records, _session=session, _removed_ids=ids)
    return result


def delete_quotation_ids(ids):
    """Idempotent targeted deletion; never deserialize historical drawing payloads."""
    ids = list(dict.fromkeys(ids))
    if PERSISTENCE_BACKEND == "firebase":
        from app.firebase_store import repository
        return repository().delete_quotation_ids(ids)
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        session.execute(delete(QuotationItemRecord).where(QuotationItemRecord.quotation_id.in_(ids)))
        session.execute(delete(CostRowRecord).where(CostRowRecord.owner_type == "quotation", CostRowRecord.owner_id.in_(ids)))
        for ident in ids:
            session.execute(delete(CostRowRecord).where(CostRowRecord.owner_type == "quotation_item", CostRowRecord.owner_id.startswith(ident + ":", autoescape=True)))
        session.execute(delete(QuotationRecord).where(QuotationRecord.id.in_(ids)))
    return ids
