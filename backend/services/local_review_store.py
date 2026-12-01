"""Local operator notes pinned to an immutable snapshot, never a tax approval."""

import hashlib
import json
from uuid import uuid4

import psycopg2
from psycopg2.extras import Json, RealDictCursor

from .product_store import WORKSPACE_ID, StoreNotFound


class LocalReviewStore:
    def __init__(self, product_store):
        self.products = product_store

    def _connection(self):
        return psycopg2.connect(self.products.dsn, cursor_factory=RealDictCursor)

    def create(self, snapshot_id):
        snapshot = self.products.get_snapshot(snapshot_id)
        pack = snapshot['result']['evidence_pack']
        fingerprint = hashlib.sha256(json.dumps(
            {'policies': pack.get('frozen_policies'), 'coverage': pack.get('coverage_checks')},
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        connection = self._connection()
        try:
            with connection, connection.cursor() as cursor:
                cursor.execute('''INSERT INTO public.trade_local_reviews
                    (id, workspace_id, product_id, product_version_id, snapshot_id, policy_fingerprint)
                    VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (snapshot_id) DO NOTHING''',
                    (str(uuid4()), WORKSPACE_ID, snapshot['product_id'], snapshot['product_version_id'],
                     snapshot_id, fingerprint))
                cursor.execute('SELECT * FROM public.trade_local_reviews WHERE workspace_id=%s AND snapshot_id=%s',
                               (WORKSPACE_ID, snapshot_id))
                result = dict(cursor.fetchone())
                result['events'] = self._events(cursor, result['id'])
                return result
        finally:
            connection.close()

    @staticmethod
    def _events(cursor, review_id):
        cursor.execute('SELECT * FROM public.trade_local_review_events WHERE review_id=%s ORDER BY id', (review_id,))
        return [dict(row) for row in cursor.fetchall()]

    def append(self, review_id, status, note, source_refs):
        connection = self._connection()
        try:
            with connection, connection.cursor() as cursor:
                cursor.execute('SELECT * FROM public.trade_local_reviews WHERE workspace_id=%s AND id=%s FOR UPDATE',
                               (WORKSPACE_ID, review_id))
                review = cursor.fetchone()
                if review is None:
                    raise StoreNotFound('Local review does not exist.')
                cursor.execute('''INSERT INTO public.trade_local_review_events
                    (review_id,actor,status,note,source_refs) VALUES (%s,'local-operator',%s,%s,%s)''',
                    (review_id, status, note, Json(source_refs)))
                cursor.execute('UPDATE public.trade_local_reviews SET status=%s WHERE id=%s', (status, review_id))
                return {'id': str(review_id), 'status': status, 'events': self._events(cursor, review_id)}
        finally:
            connection.close()
