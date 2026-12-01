"""Versioned official documents and source reviews in the local workspace."""

import hashlib
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit
from psycopg2.extras import Json

from .official_policy_intake import SOURCES, PARSER_VERSION, extract_candidates
from .product_store import WORKSPACE_ID, StoreValidationError, StoreConflict, StoreNotFound, _jsonable
from .review_auth import AuthError

SOURCE_DIRECTORY = Path(__file__).resolve().parents[2] / '.local-data/policy-sources'


class OfficialPolicyStore:
    def __init__(self, products, directory=None):
        self.products = products
        self.directory = Path(directory) if directory is not None else SOURCE_DIRECTORY

    def failed_attempt(self, source_id, error_code, retrieved_at=None):
        if source_id not in SOURCES:
            raise StoreValidationError('Unknown official source.')
        with self.products._transaction(write=True) as c:
            c.execute('''INSERT INTO public.trade_policy_source_attempts
                (workspace_id,source_id,status,error_code,retrieved_at)
                VALUES (%s,%s,'UNAVAILABLE',%s,COALESCE(%s::timestamptz,now()))''',
                (WORKSPACE_ID, source_id, error_code[:100], retrieved_at))

    def ingest(self, source_id, raw, metadata):
        if source_id not in SOURCES or not isinstance(raw, bytes) or len(raw) > SOURCES[source_id].get('max_bytes', 5 * 1024 * 1024):
            raise StoreValidationError('Unknown source or source exceeds capture limit.')
        digest = hashlib.sha256(raw).hexdigest()
        url = urlsplit(metadata['final_url'])
        expected_host = urlsplit(SOURCES[source_id]['url']).hostname
        if (url.scheme != 'https' or url.hostname != expected_host or url.username or url.password
                or url.port not in {None, 443} or metadata.get('sha256', digest) != digest):
            raise StoreValidationError('Source URL or checksum does not match the official catalog.')
        filename = f'{source_id}-{digest}.bin'
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / filename
        if target.exists() and target.read_bytes() != raw:
            raise StoreValidationError('Existing source archive has been modified.')
        if not target.exists():
            target.write_bytes(raw)
        error_code = None
        try:
            candidates = extract_candidates(source_id, raw, metadata.get('content_type', ''))
        except (ValueError, KeyError, TypeError) as error:
            candidates, error_code = [], type(error).__name__
        with self.products._transaction(write=True) as c:
            c.execute('''INSERT INTO public.trade_policy_documents
                (id,workspace_id,source_id,sha256,filename,final_url,content_type,byte_length,retrieved_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(workspace_id,source_id,sha256) DO NOTHING''',
                (str(uuid4()), WORKSPACE_ID, source_id, digest, filename, metadata['final_url'],
                 metadata.get('content_type', ''), len(raw), metadata['retrieved_at']))
            c.execute('SELECT id FROM public.trade_policy_documents WHERE workspace_id=%s AND source_id=%s AND sha256=%s',
                      (WORKSPACE_ID, source_id, digest))
            document_id = c.fetchone()['id']
            for candidate in candidates:
                c.execute('''INSERT INTO public.trade_policy_candidates
                    (id,workspace_id,document_id,candidate_key,parser_version,payload)
                    VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(document_id,parser_version,candidate_key) DO NOTHING''',
                    (str(uuid4()), WORKSPACE_ID, document_id, candidate['candidate_key'], PARSER_VERSION, Json(candidate)))
            status = 'PARSE_FAILED' if error_code else 'CAPTURED'
            c.execute('''INSERT INTO public.trade_policy_source_attempts
                (workspace_id,source_id,status,document_id,error_code,retrieved_at) VALUES (%s,%s,%s,%s,%s,%s)''',
                (WORKSPACE_ID, source_id, status, document_id, error_code, metadata['retrieved_at']))
        return {'document_id': str(document_id), 'source_id': source_id, 'sha256': digest,
                'status': status, 'candidates': len(candidates)}

    def list(self):
        results = []
        with self.products._transaction() as c:
            for source_id, spec in SOURCES.items():
                c.execute('''SELECT status,error_code,retrieved_at,document_id FROM public.trade_policy_source_attempts
                    WHERE workspace_id=%s AND source_id=%s ORDER BY id DESC LIMIT 1''', (WORKSPACE_ID, source_id))
                attempt = c.fetchone()
                c.execute('''SELECT d.* FROM public.trade_policy_documents d
                    JOIN public.trade_policy_source_attempts a ON a.document_id=d.id AND a.workspace_id=d.workspace_id
                    WHERE d.workspace_id=%s AND d.source_id=%s ORDER BY a.id DESC LIMIT 1''', (WORKSPACE_ID, source_id))
                document = c.fetchone()
                candidates = []
                if document:
                    c.execute('''SELECT id,document_id,payload,review_status,revision FROM public.trade_policy_candidates
                        WHERE workspace_id=%s AND document_id=%s AND parser_version=%s ORDER BY candidate_key''',
                        (WORKSPACE_ID, document['id'], PARSER_VERSION))
                    candidates = c.fetchall()
                    for candidate in candidates:
                        c.execute('''SELECT actor_name,status,note,created_at,document_sha256,revision
                            FROM public.trade_policy_candidate_events WHERE workspace_id=%s AND candidate_id=%s ORDER BY id''',
                            (WORKSPACE_ID, candidate['id']))
                        candidate['events'] = c.fetchall()
                c.execute('''SELECT id,sha256,retrieved_at FROM public.trade_policy_documents
                    WHERE workspace_id=%s AND source_id=%s ORDER BY created_at DESC LIMIT 100''', (WORKSPACE_ID, source_id))
                versions = c.fetchall()
                results.append({'source_id': source_id, **spec, 'latest_attempt': attempt or {},
                                'document': document, 'candidates': candidates, 'versions': versions})
        return _jsonable(results)

    def get_document(self, document_id):
        with self.products._transaction() as c:
            c.execute('SELECT * FROM public.trade_policy_documents WHERE workspace_id=%s AND id=%s', (WORKSPACE_ID, document_id))
            document = c.fetchone()
            if document is None:
                raise StoreNotFound('Official document not found.')
            return _jsonable(document)

    def read_raw(self, document):
        source_id, digest = document['source_id'], document['sha256']
        if source_id not in SOURCES or len(digest) != 64 or any(char not in '0123456789abcdef' for char in digest):
            raise StoreValidationError('Invalid document archive identity.')
        path = (self.directory / f'{source_id}-{digest}.bin').resolve()
        if path.parent != self.directory.resolve():
            raise StoreValidationError('Document archive escapes source directory.')
        try:
            if path.stat().st_size > SOURCES[source_id].get('max_bytes', 5 * 1024 * 1024):
                raise StoreValidationError('Document archive exceeds capture limit.')
            raw = path.read_bytes()
        except OSError as error:
            raise StoreNotFound('Frozen document file is unavailable.') from error
        if len(raw) != document['byte_length'] or hashlib.sha256(raw).hexdigest() != digest:
            raise StoreValidationError('Frozen document checksum mismatch.')
        return raw

    def review(self, actor, candidate_id, expected_revision, document_sha256, status, note):
        if actor['role'] not in {'admin', 'reviewer'}:
            raise AuthError(403, 'Only administrators and reviewers can check source documents.')
        if status not in {'SOURCE_CHECKED', 'REJECTED'} or not note.strip() or len(note) > 4000:
            raise StoreValidationError('A source review requires a status and nonempty note.')
        with self.products._transaction(write=True) as c:
            c.execute('''SELECT c.*,d.sha256,d.source_id,d.byte_length FROM public.trade_policy_candidates c
                JOIN public.trade_policy_documents d ON (d.workspace_id,d.id)=(c.workspace_id,c.document_id)
                WHERE c.workspace_id=%s AND c.id=%s FOR UPDATE OF c''', (WORKSPACE_ID, candidate_id))
            candidate = c.fetchone()
            if candidate is None:
                raise StoreNotFound('Policy candidate not found.')
            if candidate['revision'] != expected_revision or candidate['sha256'] != document_sha256:
                raise StoreConflict('Candidate revision or document identity changed.')
            self.read_raw(candidate)
            c.execute('''UPDATE public.trade_policy_candidates SET review_status=%s,revision=revision+1
                WHERE workspace_id=%s AND id=%s RETURNING id,revision,review_status''', (status, WORKSPACE_ID, candidate_id))
            updated = c.fetchone()
            c.execute('''INSERT INTO public.trade_policy_candidate_events
                (workspace_id,candidate_id,actor_id,actor_name,status,revision,document_sha256,note)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                (WORKSPACE_ID, candidate_id, actor['id'], actor['display_name'], status, updated['revision'], document_sha256, note.strip()))
            return {**_jsonable(updated), 'usable_for_calculation': False, 'calculation_dataset': 'unchanged'}
