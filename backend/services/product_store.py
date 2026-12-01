"""Transactional, append-only product history for the fixed local pilot scope.

This service intentionally does not reuse the legacy autocommit PgClient.
The fixed scope is not an authentication or multi-user authorization system.
"""

import hashlib
import json
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg2
from psycopg2.extensions import make_dsn, parse_dsn
from psycopg2.extras import Json, RealDictCursor
from pydantic import ValidationError

from ..domain.trade.models import ProductCostProfile

WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
SHOP_KEY = "default-shop"


class StoreValidationError(ValueError):
    pass


class StoreNotFound(LookupError):
    pass


class StoreConflict(RuntimeError):
    def __init__(self, message, current_version=None):
        self.current_version = current_version
        self.current_product_version_id = (
            current_version["product_version_id"] if current_version else None
        )
        super().__init__(f"{message}; current_product_version_id={self.current_product_version_id}")


def _jsonable(value):
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise StoreValidationError("non-finite decimal")
        return format(value.normalize(), "f") if value else "0"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def normalize_profile(profile):
    """Validate all calculation fields and canonicalize decimal and SKU spelling."""
    if not isinstance(profile, dict):
        raise StoreValidationError("profile must be an object")
    unknown = set(profile) - set(ProductCostProfile.model_fields)
    if unknown:
        raise StoreValidationError(f"unknown profile fields: {', '.join(sorted(unknown))}")
    try:
        normalized = _jsonable(ProductCostProfile.model_validate(profile).model_dump(mode="python"))
    except (ValidationError, ValueError, TypeError) as exc:
        raise StoreValidationError(str(exc)) from exc
    normalized["sku"] = unicodedata.normalize("NFC", normalized["sku"].strip())
    return normalized


def _destination(profile):
    return "US" if profile["market"] == "US" else f"EU:{profile['eu_member_state']}"


def _hash(profile):
    return hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise StoreValidationError("invalid UUID") from exc


def _page(limit, offset):
    if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 1000 or offset < 0:
        raise StoreValidationError("limit must be 1..1000 and offset nonnegative")


def _version_id(value, optional=False):
    if optional and value is None:
        return value
    if type(value) is not int or value < 1:
        raise StoreValidationError("product_version_id must be a positive integer")
    return value


def _record(row):
    if row is None:
        return None
    value = _jsonable(dict(row))
    if "version" in value:
        value["product_version_id"] = value.pop("version")
    if "id" in value:
        value["snapshot_id"] = value.pop("id")
    return value


class ProductStore:
    def __init__(self, dsn: str):
        settings = parse_dsn(dsn)
        settings.setdefault('connect_timeout', '5')
        self.dsn = make_dsn(**settings)

    @contextmanager
    def _transaction(self, write=False):
        connection = psycopg2.connect(self.dsn)
        try:
            with connection:
                with connection.cursor(cursor_factory=RealDictCursor) as cursor:
                    if write:
                        # Scope-wide serialization keeps first-create, batch replay and
                        # edits in one lock order. Hash collisions only serialize extra work.
                        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                                       (f"haven-products:{WORKSPACE_ID}:{SHOP_KEY}",))
                    yield cursor
        finally:
            connection.close()

    def _version(self, cursor, product_id, version_id):
        cursor.execute("""SELECT product_id, version, business_version_no, destination_key,
            profile, created_at FROM public.trade_products
            WHERE workspace_id=%s AND shop_key=%s AND product_id=%s AND version=%s""",
                       (WORKSPACE_ID, SHOP_KEY, product_id, version_id))
        record = _record(cursor.fetchone())
        if record is None:
            raise StoreNotFound("product version not found")
        return record

    def _save(self, cursor, profile, expected=None, *, batch_id=None, source_row=None,
              product_id=None, destination_key=None, create_only=False):
        sku, destination = profile["sku"], _destination(profile)
        if product_id is not None:
            cursor.execute("""SELECT id, sku_key FROM public.trade_product_identities
                WHERE workspace_id=%s AND shop_key=%s AND id=%s""",
                           (WORKSPACE_ID, SHOP_KEY, product_id))
            identity = cursor.fetchone()
            if identity is None:
                raise StoreNotFound("product not found")
            if identity["sku_key"] != sku or destination != destination_key:
                raise StoreValidationError("ordinary edits cannot change SKU or destination")
        else:
            cursor.execute("""INSERT INTO public.trade_product_identities
                (id, workspace_id, shop_key, seller_sku, sku_key) VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (workspace_id,shop_key,sku_key) DO NOTHING""",
                           (str(uuid4()), WORKSPACE_ID, SHOP_KEY, sku, sku))
            cursor.execute("""SELECT id FROM public.trade_product_identities
                WHERE workspace_id=%s AND shop_key=%s AND sku_key=%s""",
                           (WORKSPACE_ID, SHOP_KEY, sku))
            product_id = str(cursor.fetchone()["id"])
        cursor.execute("""SELECT product_id, version, business_version_no, destination_key,
            profile, created_at FROM public.trade_products WHERE workspace_id=%s
            AND shop_key=%s AND product_id=%s AND destination_key=%s
            ORDER BY business_version_no DESC LIMIT 1 FOR UPDATE""",
                       (WORKSPACE_ID, SHOP_KEY, product_id, destination))
        current = _record(cursor.fetchone())
        if expected is not None:
            try:
                previous = self._version(cursor, product_id, expected)
            except StoreNotFound as exc:
                raise StoreConflict("expected version belongs to another identity or does not exist", current) from exc
            if previous["destination_key"] != destination:
                raise StoreConflict("expected version belongs to another destination", current)
        if current and current["profile"] == profile:
            return {**current, "disposition": "UNCHANGED"}
        if current and (create_only or expected != current["product_version_id"]):
            if create_only:
                return {**current, "disposition": "CONFLICT"}
            raise StoreConflict("product changed; reload its current version", current)
        if current is None and expected is not None:
            raise StoreConflict("destination has no current version", None)
        cursor.execute("""INSERT INTO public.trade_products
            (sku,market,profile,workspace_id,shop_key,product_id,destination_key,
             business_version_no,profile_sha256,import_batch_id,source_row)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING product_id,version,business_version_no,destination_key,profile,created_at""",
                       (sku, profile["market"], Json(profile), WORKSPACE_ID, SHOP_KEY, product_id,
                        destination, current["business_version_no"] + 1 if current else 1,
                        _hash(profile), batch_id, source_row))
        return {**_record(cursor.fetchone()), "disposition": "UPDATED" if current else "CREATED"}

    def save_product(self, profile: dict, expected_product_version_id: int | None = None) -> dict:
        profile = normalize_profile(profile)
        _version_id(expected_product_version_id, optional=True)
        with self._transaction(write=True) as cursor:
            return self._save(cursor, profile, expected_product_version_id)

    def update_product(self, product_id, destination_key, profile, expected_product_version_id):
        profile = normalize_profile(profile)
        _version_id(expected_product_version_id)
        with self._transaction(write=True) as cursor:
            return self._save(cursor, profile, expected_product_version_id,
                              product_id=_uuid(product_id), destination_key=destination_key)

    def list_products(self, limit=100, offset=0) -> list[dict]:
        _page(limit, offset)
        with self._transaction() as cursor:
            cursor.execute("""SELECT * FROM (SELECT DISTINCT ON (product_id,destination_key)
                product_id,version,business_version_no,destination_key,profile,created_at
                FROM public.trade_products WHERE workspace_id=%s AND shop_key=%s
                ORDER BY product_id,destination_key,business_version_no DESC) latest
                ORDER BY created_at DESC,version DESC LIMIT %s OFFSET %s""",
                           (WORKSPACE_ID, SHOP_KEY, limit, offset))
            return [_record(row) for row in cursor.fetchall()]

    def get_product_version(self, product_id, version_id) -> dict:
        _version_id(version_id)
        with self._transaction() as cursor:
            return self._version(cursor, _uuid(product_id), version_id)

    def get_current_version(self, product_id, destination_key) -> dict:
        with self._transaction() as cursor:
            cursor.execute('''SELECT product_id, version, business_version_no, destination_key,
                profile, created_at FROM public.trade_products
                WHERE workspace_id=%s AND product_id=%s AND destination_key=%s
                ORDER BY business_version_no DESC LIMIT 1''',
                (WORKSPACE_ID, _uuid(product_id), destination_key))
            result = _record(cursor.fetchone())
            if result is None:
                raise StoreNotFound('product variant not found')
            return result

    def import_batch(self, file_bytes: bytes, rows: list[dict], idempotency_key=None) -> dict:
        if not isinstance(file_bytes, bytes):
            raise StoreValidationError("file_bytes must be bytes")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key.strip()):
            raise StoreValidationError("idempotency_key must be nonblank")
        prepared = []
        for row in rows:
            if type(row.get("row")) is not int or row["row"] < 1:
                raise StoreValidationError("row must be a positive integer")
            prepared.append((row["row"], normalize_profile(row["profile"])))
        digest = hashlib.sha256(file_bytes).hexdigest()
        with self._transaction(write=True) as cursor:
            if idempotency_key is not None:
                cursor.execute("""SELECT b.file_sha256 FROM public.trade_import_batch_keys k
                    JOIN public.trade_import_batches b ON b.id=k.batch_id
                    WHERE k.workspace_id=%s AND k.shop_key=%s AND k.idempotency_key=%s""",
                               (WORKSPACE_ID, SHOP_KEY, idempotency_key))
                existing_key = cursor.fetchone()
                if existing_key and existing_key["file_sha256"] != digest:
                    raise StoreConflict("idempotency key was used for a different file")
            cursor.execute("""SELECT id,row_results FROM public.trade_import_batches
                WHERE workspace_id=%s AND shop_key=%s AND file_sha256=%s""",
                           (WORKSPACE_ID, SHOP_KEY, digest))
            existing = cursor.fetchone()
            if existing:
                if idempotency_key is not None:
                    self._reserve_key(cursor, idempotency_key, str(existing["id"]))
                return {"batch_id": str(existing["id"]), "replayed": True, "rows": existing["row_results"]}
            batch_id = str(uuid4())
            cursor.execute("""INSERT INTO public.trade_import_batches
                (id,workspace_id,shop_key,file_sha256,idempotency_key) VALUES (%s,%s,%s,%s,%s)""",
                           (batch_id, WORKSPACE_ID, SHOP_KEY, digest, idempotency_key))
            if idempotency_key is not None:
                self._reserve_key(cursor, idempotency_key, batch_id)
            seen, results = set(), []
            for row_number, profile in prepared:
                key = (profile["sku"], _destination(profile))
                if key in seen:
                    results.append({"row": row_number, "disposition": "DUPLICATE_IN_BATCH"})
                    continue
                seen.add(key)
                record = self._save(cursor, profile, batch_id=batch_id,
                                    source_row=row_number, create_only=True)
                results.append({"row": row_number, **record})
            cursor.execute("UPDATE public.trade_import_batches SET row_results=%s WHERE id=%s",
                           (Json(results), batch_id))
            return {"batch_id": batch_id, "replayed": False, "rows": results}

    def _reserve_key(self, cursor, key, batch_id):
        cursor.execute("""INSERT INTO public.trade_import_batch_keys
            (workspace_id,shop_key,idempotency_key,batch_id) VALUES (%s,%s,%s,%s)
            ON CONFLICT (workspace_id,shop_key,idempotency_key) DO NOTHING""",
                       (WORKSPACE_ID, SHOP_KEY, key, batch_id))

    def save_snapshot(self, snapshot_id: str, product_id: str, product_version_id: int,
                      result: dict, inputs: dict, policies: list, as_of: str,
                      source_snapshot_id=None, source_relation=None, snapshot_guard=None) -> None:
        snapshot_id, product_id = _uuid(snapshot_id), _uuid(product_id)
        _version_id(product_version_id)
        if (source_snapshot_id is None) != (source_relation is None):
            raise StoreValidationError("source snapshot and relation must be supplied together")
        if source_snapshot_id is not None:
            source_snapshot_id = _uuid(source_snapshot_id)
            if not isinstance(source_relation, str) or not source_relation.strip() or source_snapshot_id == snapshot_id:
                raise StoreValidationError("invalid source relation")
        try:
            as_of = date.fromisoformat(str(as_of))
        except ValueError as exc:
            raise StoreValidationError("as_of must be an ISO date") from exc
        if not isinstance(result, dict) or not isinstance(inputs, dict) or not isinstance(policies, list):
            raise StoreValidationError("result/inputs must be objects and policies a list")
        with self._transaction(write=True) as cursor:
            if snapshot_guard is not None:
                snapshot_guard(cursor)
            version = self._version(cursor, product_id, product_version_id)
            # Re-validating money rounds Decimal spelling ("20" -> "20.00").
            # Compare canonical complete profiles, then freeze the stored spelling.
            if normalize_profile(inputs.get("product")) != version["profile"]:
                raise StoreValidationError("snapshot inputs.product must equal the exact stored version profile")
            inputs = {**inputs, "product": version["profile"]}
            if source_snapshot_id:
                cursor.execute("SELECT id FROM public.calculation_snapshots WHERE workspace_id=%s AND id=%s",
                               (WORKSPACE_ID, source_snapshot_id))
                if cursor.fetchone() is None:
                    raise StoreNotFound("source snapshot not found in workspace")
            cursor.execute("SELECT id FROM public.calculation_snapshots WHERE id=%s", (snapshot_id,))
            if cursor.fetchone():
                raise StoreConflict("snapshot already exists and is immutable")
            cursor.execute("""INSERT INTO public.calculation_snapshots
                (id,as_of,inputs,policy_versions,result,workspace_id,product_id,product_version_id,
                 source_snapshot_id,source_relation) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                           (snapshot_id, as_of, Json(inputs), Json(policies), Json(result), WORKSPACE_ID,
                            product_id, product_version_id, source_snapshot_id, source_relation))

    def get_snapshot(self, snapshot_id) -> dict:
        with self._transaction() as cursor:
            cursor.execute("""SELECT * FROM public.calculation_snapshots
                WHERE workspace_id=%s AND product_id IS NOT NULL AND id=%s""",
                           (WORKSPACE_ID, _uuid(snapshot_id)))
            snapshot = _record(cursor.fetchone())
            if snapshot is None:
                raise StoreNotFound("snapshot not found")
            return snapshot

    def list_snapshots(self, product_id=None, limit=100, offset=0) -> list[dict]:
        _page(limit, offset)
        product_id = _uuid(product_id) if product_id is not None else None
        with self._transaction() as cursor:
            cursor.execute("""SELECT * FROM public.calculation_snapshots
                WHERE workspace_id=%s AND product_id IS NOT NULL
                AND (%s::uuid IS NULL OR product_id=%s::uuid)
                ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s""",
                           (WORKSPACE_ID, product_id, product_id, limit, offset))
            return [_record(row) for row in cursor.fetchall()]
