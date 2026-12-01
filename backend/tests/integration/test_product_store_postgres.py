"""Verify storage against a dedicated owner database with 006 + 007 applied.

Set HAVEN_TEST_DSN. Tests append randomly named pilot data; linked history is
intentionally not deleted. Never point this suite at a shared/production database.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg2
import pytest

from backend.services.product_store import (
    ProductStore, StoreConflict, StoreNotFound, StoreValidationError, WORKSPACE_ID,
)
from backend.tests.unit.test_product_store import profile


@pytest.fixture
def store():
    dsn = os.getenv("HAVEN_TEST_DSN")
    if not dsn:
        pytest.skip("HAVEN_TEST_DSN not configured")
    return ProductStore(dsn)


def fresh():
    return profile(f"store-test-{uuid4()}")


def test_version_sequences_identity_and_conflicts(store):
    source = fresh()
    first = store.save_product(source)
    assert first["disposition"] == "CREATED"
    assert first["business_version_no"] == 1
    assert store.save_product({**source, "purchase_cost": "20.00"})["disposition"] == "UNCHANGED"
    with pytest.raises(StoreConflict) as conflict:
        store.save_product({**source, "purchase_cost": "21"})
    assert conflict.value.current_version["product_version_id"] == first["product_version_id"]
    changed = store.update_product(first["product_id"], "US", {**source, "purchase_cost": "21"},
                                   first["product_version_id"])
    assert changed["business_version_no"] == 2
    assert changed["disposition"] == "UPDATED"
    with pytest.raises(StoreConflict):
        store.save_product({**source, "purchase_cost": "22"}, first["product_version_id"])
    restored = store.save_product(source, changed["product_version_id"])
    assert restored["business_version_no"] == 3
    german = store.save_product({**source, "market": "EU", "eu_member_state": "DE"})
    assert german["product_id"] == first["product_id"]
    assert german["destination_key"] == "EU:DE"
    assert german["business_version_no"] == 1
    assert store.get_product_version(first["product_id"], first["product_version_id"])["profile"]["purchase_cost"] == "20"
    current = [p for p in store.list_products(limit=1000) if p["product_id"] == first["product_id"]]
    assert {p["product_version_id"] for p in current} == {restored["product_version_id"], german["product_version_id"]}
    with pytest.raises(StoreValidationError):
        store.update_product(first["product_id"], "US", {**source, "sku": "renamed"}, restored["product_version_id"])
    with pytest.raises(StoreConflict):
        store.save_product({**source, "sku": str(uuid4())}, first["product_version_id"])


def test_import_replay_duplicates_and_create_only(store):
    source = fresh()
    payload = uuid4().bytes
    key = str(uuid4())
    batch = store.import_batch(payload, [
        {"row": 2, "profile": source}, {"row": 3, "profile": source},
        {"row": 4, "profile": {**source, "market": "EU", "eu_member_state": "DE"}},
    ], key)
    assert [r["disposition"] for r in batch["rows"]] == ["CREATED", "DUPLICATE_IN_BATCH", "CREATED"]
    replay = store.import_batch(payload, [{"row": 2, "profile": source}], key)
    assert replay == {**batch, "replayed": True}
    alias = str(uuid4())
    assert store.import_batch(payload, [], alias)["batch_id"] == batch["batch_id"]
    for reserved_key in (key, alias):
        with pytest.raises(StoreConflict):
            store.import_batch(uuid4().bytes, [], reserved_key)
    unchanged = store.import_batch(uuid4().bytes, [{"row": 2, "profile": source}])
    assert unchanged["rows"][0]["disposition"] == "UNCHANGED"
    conflict = store.import_batch(uuid4().bytes, [{"row": 2, "profile": {**source, "purchase_cost": "33"}}])
    assert conflict["rows"][0]["disposition"] == "CONFLICT"


def test_import_database_failure_rolls_back_everything(store, monkeypatch):
    sources = [fresh(), fresh()]
    original = store._save
    count = 0

    def fail_second(cursor, *args, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            cursor.execute("SELECT 1/0")
        return original(cursor, *args, **kwargs)

    monkeypatch.setattr(store, "_save", fail_second)
    with pytest.raises(psycopg2.errors.DivisionByZero):
        store.import_batch(uuid4().bytes, [{"row": i + 2, "profile": p} for i, p in enumerate(sources)])
    with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM public.trade_product_identities WHERE sku_key IN (%s,%s)",
                       (sources[0]["sku"], sources[1]["sku"]))
        assert cursor.fetchone()[0] == 0


def test_concurrent_create_edit_and_import(store):
    source = fresh()
    with ThreadPoolExecutor(max_workers=2) as executor:
        created = list(executor.map(lambda _: store.save_product(source), range(2)))
    assert sorted(r["disposition"] for r in created) == ["CREATED", "UNCHANGED"]
    first = created[0]

    def edit(cost):
        try:
            return store.save_product({**source, "purchase_cost": cost}, first["product_version_id"])
        except StoreConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        changed = list(executor.map(edit, ["31", "32"]))
    assert sum(r is not None for r in changed) == 1
    data, imported = uuid4().bytes, fresh()
    with ThreadPoolExecutor(max_workers=2) as executor:
        batches = list(executor.map(lambda _: store.import_batch(data, [{"row": 2, "profile": imported}]), range(2)))
    assert batches[0]["batch_id"] == batches[1]["batch_id"]
    assert sorted(b["replayed"] for b in batches) == [False, True]


def test_snapshot_exact_frozen_profile_and_scope(store):
    saved = store.save_product(fresh())
    snapshot_id = str(uuid4())
    result = {"status": "NOT_COMPUTABLE", "evidence_pack": {"schema": "haven.evidence.v2"}}
    inputs = {"product": saved["profile"]}
    store.save_snapshot(snapshot_id, saved["product_id"], saved["product_version_id"], result, inputs, [], "2026-11-21")
    stored = store.get_snapshot(snapshot_id)
    assert stored["result"] == result and stored["inputs"] == inputs
    with pytest.raises(StoreConflict):
        store.save_snapshot(snapshot_id, saved["product_id"], saved["product_version_id"], {}, inputs, [], "2026-11-21")
    with pytest.raises(StoreValidationError):
        store.save_snapshot(str(uuid4()), saved["product_id"], saved["product_version_id"], {}, {"product": {}}, [], "2026-11-21")
    child_id = str(uuid4())
    store.save_snapshot(child_id, saved["product_id"], saved["product_version_id"], result, inputs, [], "2026-11-22", snapshot_id, "scenario")
    assert {s["snapshot_id"] for s in store.list_snapshots(saved["product_id"])} == {snapshot_id, child_id}
    with pytest.raises(StoreNotFound):
        store.get_snapshot(str(uuid4()))
    with pytest.raises(StoreNotFound):
        store.save_snapshot(str(uuid4()), saved["product_id"], saved["product_version_id"], result, inputs, [], "2026-11-21", str(uuid4()), "scenario")


def test_database_rejects_mismatched_references_and_mutation(store):
    first, second = store.save_product(fresh()), store.save_product(fresh())
    foreign_workspace, foreign_source = str(uuid4()), str(uuid4())
    # A second workspace is inserted directly only to exercise composite FKs.
    with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
        foreign_product = str(uuid4())
        cursor.execute("""INSERT INTO public.trade_product_identities
            (id,workspace_id,shop_key,seller_sku,sku_key) VALUES (%s,%s,'other-shop','foreign','foreign')""",
                       (foreign_product, foreign_workspace))
        cursor.execute("""INSERT INTO public.trade_products
            (sku,market,profile,workspace_id,shop_key,product_id,destination_key,business_version_no,profile_sha256)
            VALUES ('foreign','US','{}',%s,'other-shop',%s,'US',1,%s) RETURNING version""",
                       (foreign_workspace, foreign_product, "0" * 64))
        foreign_version = cursor.fetchone()[0]
        cursor.execute("""INSERT INTO public.calculation_snapshots
            (id,as_of,inputs,policy_versions,result,workspace_id,product_id,product_version_id)
            VALUES (%s,'2026-11-21','{}','[]','{}',%s,%s,%s)""",
                       (foreign_source, foreign_workspace, foreign_product, foreign_version))
    with pytest.raises(StoreNotFound):
        store.get_snapshot(foreign_source)
    cases = [
        ("""INSERT INTO public.calculation_snapshots
           (id,as_of,inputs,policy_versions,result,workspace_id,product_id,product_version_id)
           VALUES (%s,'2026-11-21','{}','[]','{}',%s,%s,%s)""",
         (str(uuid4()), WORKSPACE_ID, first["product_id"], second["product_version_id"])),
        ("""INSERT INTO public.calculation_snapshots
           (id,as_of,inputs,policy_versions,result,workspace_id,product_id,product_version_id)
           VALUES (%s,'2026-11-21','{}','[]','{}',%s,%s,%s)""",
         (str(uuid4()), str(uuid4()), first["product_id"], first["product_version_id"])),
        ("UPDATE public.trade_products SET profile='{}' WHERE version=%s", (first["product_version_id"],)),
        ("DELETE FROM public.trade_products WHERE version=%s", (first["product_version_id"],)),
        ("""INSERT INTO public.calculation_snapshots
           (id,as_of,inputs,policy_versions,result,product_id)
           VALUES (%s,'2026-11-21','{}','[]','{}',%s)""", (str(uuid4()), first["product_id"])),
        ("""INSERT INTO public.calculation_snapshots
           (id,as_of,inputs,policy_versions,result,workspace_id,product_id,product_version_id,source_snapshot_id,source_relation)
           VALUES (%s,'2026-11-21','{}','[]','{}',%s,%s,%s,%s,'scenario')""",
         (str(uuid4()), WORKSPACE_ID, first["product_id"], first["product_version_id"], foreign_source)),
        ("""INSERT INTO public.trade_products
           (sku,market,profile,workspace_id,shop_key,product_id,destination_key,business_version_no,profile_sha256)
           VALUES (%s,'US','{}',%s,'default-shop',%s,'US',1,%s)""",
         (first["profile"]["sku"], WORKSPACE_ID, first["product_id"], "0" * 64)),
        ("""INSERT INTO public.trade_products
           (sku,market,profile,workspace_id,shop_key,product_id,destination_key,business_version_no,profile_sha256)
           VALUES (%s,'EU','{}',%s,'default-shop',%s,'EU:DE',1,%s)""",
         (first["profile"]["sku"], WORKSPACE_ID, first["product_id"], "0" * 64)),
    ]
    for sql, params in cases:
        connection = psycopg2.connect(store.dsn)
        try:
            with pytest.raises(psycopg2.IntegrityError):
                with connection, connection.cursor() as cursor:
                    cursor.execute(sql, params)
        finally:
            connection.close()


def test_legacy_json_preserved_and_hidden(store):
    legacy = str(uuid4())
    with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
        cursor.execute("""INSERT INTO public.calculation_snapshots
            (id,as_of,inputs,policy_versions,result) VALUES (%s,'2026-11-21','{"legacy":true}','[]','{"evidence":"original"}')""", (legacy,))
    with pytest.raises(StoreNotFound):
        store.get_snapshot(legacy)
    with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT inputs,result,workspace_id FROM public.calculation_snapshots WHERE id=%s", (legacy,))
        assert cursor.fetchone() == ({"legacy": True}, {"evidence": "original"}, None)
