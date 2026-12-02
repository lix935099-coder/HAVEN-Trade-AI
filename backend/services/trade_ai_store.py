"""Frozen analysis context and idempotent local runs. Never changes business rules."""

import hashlib
import json
import logging
from io import BytesIO
from uuid import uuid4
from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from uuid import UUID
from .product_store import WORKSPACE_ID, StoreNotFound, StoreValidationError, StoreConflict, _jsonable
from .official_policy_store import OfficialPolicyStore
from .official_policy_intake import visible_text, official_scope_check, SOURCES
from .policy_release_store import PolicyReleaseStore
from .review_auth import AuthError
from .trade_ai_engine import PROMPT_VERSION, analyze, AiFailure
from .trade_ai_provider import provider_status, ArkTradeProvider
from .personal_providers import ConfigStore, ConfigError, PersonalProvider, resolve_revision
from ..schemas.v3.trade import CalculationRequest

logger = logging.getLogger(__name__)


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    calculation: CalculationRequest
    additional_facts: str = Field(default='', max_length=6000)
    document_ids: list[UUID] = Field(default_factory=list, max_length=4)
    mode: Literal['offline', 'model'] = 'offline'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def prepare_context(sources, body):
    ids = [str(value) for value in body.document_ids]
    if len(set(ids)) != len(ids): raise StoreValidationError('文档不能重复选择。')
    documents, pool = [], []
    service = sources
    catalog = service.list()
    selected = set(ids)
    for document_id in ids:
        document = service.get_document(document_id)
        raw = service.read_raw(document)
        try:
            if document['source_id'] == 'eu-cn-2026':
                from pypdf import PdfReader
                excerpt = PdfReader(BytesIO(raw)).pages[644].extract_text()
                method = 'pdf-page-645'
            elif document['source_id'] == 'us-hts-usb':
                excerpt, method = json.dumps(json.loads(raw), ensure_ascii=False), 'json-canonical'
            else:
                excerpt, method = visible_text(raw), 'visible-html-text'
        except Exception as error:
            raise StoreValidationError('所选原文无法生成可核对的文字片段。') from error
        documents.append({'document_id': document_id, 'sha256': document['sha256'],
            'title': SOURCES[document['source_id']]['title'], 'market': SOURCES[document['source_id']]['market'],
            'source_url': document['final_url'], 'excerpt': excerpt[:6000],
            'extraction': method, 'excerpt_version': 'trade-ai-context.v1'})
    product = body.calculation.product
    hs = product.hs_code_candidate or ''
    for source in catalog:
        if source['market'] != product.market.value: continue
        for candidate in source['candidates']:
            payload = candidate['payload']; code = payload.get('hs_code', '')
            if (candidate['document_id'] not in selected or payload.get('kind') not in {'general_duty_candidate', 'cn_duty_candidate'}
                    or len(code) < 8 or (hs and not (code.startswith(hs) or hs.startswith(code)))):
                continue
            pool.append({'candidate_id': candidate['id'], 'hs_code': code, 'description': payload['description'][:500],
                         'document_id': candidate['document_id'], 'source_url': source['document']['final_url'],
                         'scope_status': 'CONDITIONAL_CANDIDATE'})
    pool.sort(key=lambda item: (0 if item['hs_code'] == hs else 1, item['hs_code']))
    return {'documents': documents, 'pool': pool[:8], 'readiness': official_scope_check(body.calculation.model_dump(mode='json'), catalog)}


class TradeAiStore:
    def __init__(self, products):
        self.products, self.sources = products, OfficialPolicyStore(products)

    def _visible(self, row, actor):
        if row is None or (actor['role'] == 'reviewer' and str(row['actor_id']) != actor['id']):
            raise StoreNotFound('分析记录不存在。')
        return row

    def expire_runs(self):
        with self.products._transaction(write=True) as c:
            c.execute('''UPDATE public.trade_ai_runs SET status='FAILED',
                error_code=CASE WHEN status='QUEUED' THEN 'QUEUE_TIMEOUT' ELSE 'RUN_INTERRUPTED' END,
                finished_at=now()
                WHERE workspace_id=%s AND (
                  (status='RUNNING' AND COALESCE(run_deadline, started_at+interval '90 seconds')<=statement_timestamp())
                  OR (status='QUEUED' AND started_at+interval '10 minutes'<=statement_timestamp())
                )''', (WORKSPACE_ID,))

    def get(self, actor, run_id):
        with self.products._transaction() as c:
            c.execute('SELECT * FROM public.trade_ai_runs WHERE workspace_id=%s AND id=%s', (WORKSPACE_ID, run_id))
            return _jsonable(self._visible(c.fetchone(), actor))

    def list(self, actor, limit=50, offset=0):
        with self.products._transaction() as c:
            c.execute('''SELECT id,request_id,actor_id,actor_name,mode,provider_model,status,phase,error_code,started_at,finished_at
                FROM public.trade_ai_runs WHERE workspace_id=%s AND (%s::uuid IS NULL OR actor_id=%s::uuid)
                ORDER BY started_at DESC,id DESC LIMIT %s OFFSET %s''',
                (WORKSPACE_ID, actor['id'] if actor['role'] == 'reviewer' else None,
                 actor['id'] if actor['role'] == 'reviewer' else None, limit, offset))
            return _jsonable(c.fetchall())

    def enqueue(self, actor, body):
        if actor['role'] not in {'admin', 'reviewer'}: raise AuthError(403, '查看者不能发起分析。')
        payload = body.model_dump(mode='json')
        product = body.calculation.product
        if len(product.description) > 6000: raise StoreValidationError('商品说明不能超过 6000 字符。')
        if not product.description.strip() and not body.additional_facts.strip():
            raise StoreValidationError('请提供商品说明或补充规格。')
        if len(set(body.document_ids)) != len(body.document_ids):
            raise StoreValidationError('文档不能重复选择。')
        settings = provider_status()
        if body.mode == 'model':
            configuration = ConfigStore().get(actor['id'])
            payload['_provider_revision'] = configuration['revision'] if configuration else 'deployment'
            if configuration:
                if configuration['ai']['provider'] != 'deployment':
                    settings = {'model': configuration['ai']['model']}
        digest = fingerprint(payload)
        with self.products._transaction(write=True) as c:
            c.execute('''INSERT INTO public.trade_ai_runs
                (id,workspace_id,request_id,actor_id,actor_name,mode,provider_model,prompt_version,input_fingerprint,inputs,source_context,status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'{}','QUEUED')
                ON CONFLICT(workspace_id,request_id) DO NOTHING''',
                (str(uuid4()), WORKSPACE_ID, str(body.request_id), actor['id'], actor['display_name'], body.mode,
                 settings['model'] if body.mode == 'model' else None, PROMPT_VERSION, digest, Json(payload)))
            c.execute('''SELECT id, actor_id, input_fingerprint, status, phase, mode, error_code, started_at, finished_at
                FROM public.trade_ai_runs WHERE workspace_id=%s AND request_id=%s''', (WORKSPACE_ID, str(body.request_id)))
            row = self._visible(c.fetchone(), actor)
            if str(row['actor_id']) != actor['id'] or row['input_fingerprint'] != digest:
                raise StoreConflict('请求 ID 已用于其他输入。')
            return _jsonable({key: row[key] for key in ('id', 'status', 'phase', 'mode', 'error_code', 'started_at', 'finished_at')})

    def process_next(self, provider=None):
        with self.products._transaction(write=True) as c:
            c.execute('''WITH next_run AS (
                SELECT id FROM public.trade_ai_runs WHERE workspace_id=%s AND status='QUEUED'
                  AND started_at+interval '10 minutes'>statement_timestamp()
                ORDER BY started_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            ) UPDATE public.trade_ai_runs AS run SET status='RUNNING', phase='PREPARING',
                run_deadline=clock_timestamp()+interval '90 seconds'
              FROM next_run WHERE run.id=next_run.id RETURNING run.id,run.inputs,run.provider_model,run.actor_id''', (WORKSPACE_ID,))
            row = c.fetchone()
        if row is None:
            return False

        run_id = str(row['id'])
        result, error = None, None
        try:
            inputs = dict(row['inputs'])
            revision = inputs.pop('_provider_revision', None)
            body = AnalysisRequest.model_validate(inputs)
            configured_provider = None
            if revision:
                configuration = resolve_revision(ConfigStore(), str(row['actor_id']), revision)
                if configuration:
                    configured_provider = PersonalProvider(configuration, model=row['provider_model'])
            product = body.calculation.product
            context = prepare_context(self.sources, body)
            with self.products._transaction(write=True) as c:
                c.execute('''UPDATE public.trade_ai_runs SET phase='ANALYZING',source_context=%s
                    WHERE id=%s AND workspace_id=%s AND status='RUNNING' AND run_deadline>clock_timestamp()''',
                    (Json(context), run_id, WORKSPACE_ID))
                if not c.rowcount:
                    return True
            texts = {'product_description': product.description, 'additional_facts': body.additional_facts}
            scope = {'market': product.market.value, 'eu_member_state': product.eu_member_state,
                     'origin': product.origin, 'as_of': body.calculation.as_of.isoformat()}
            result = analyze(texts, context['documents'], context['pool'], body.mode,
                             provider or configured_provider or ArkTradeProvider(row['provider_model']), scope)
            result['official_readiness'] = context['readiness']
            result['eligible_releases'] = PolicyReleaseStore(self.products).eligible(body.calculation)
        except ConfigError as failure:
            error = 'CONFIG_CHANGED' if str(failure) == 'CONFIG_CHANGED' else 'PROVIDER_CONFIG_UNAVAILABLE'
        except AiFailure as failure:
            error = failure.code
            result = {'method': 'ark_model' if body.mode == 'model' else 'deterministic_rules',
                      'steps': failure.steps, 'manual_review_required': True, 'usable_for_calculation': False}
        except (StoreValidationError, StoreNotFound):
            error = 'SOURCE_CONTEXT_FAILED'
        except Exception as failure:
            logger.error('Trade AI run %s failed with %s', run_id, type(failure).__name__)
            error = 'ANALYSIS_PROCESSING_FAILED'
        with self.products._transaction(write=True) as c:
            c.execute('''UPDATE public.trade_ai_runs SET status=%s,result=%s,error_code=%s,finished_at=now()
                WHERE workspace_id=%s AND id=%s AND status='RUNNING' AND run_deadline>clock_timestamp()''',
                ('FAILED' if error else 'COMPLETED', Json(result) if result else None, error, WORKSPACE_ID, run_id))
        return True

    def last_model_observation(self, model, actor_id=None, revision=None):
        with self.products._transaction() as c:
            c.execute('''SELECT status,error_code,finished_at FROM public.trade_ai_runs
                WHERE workspace_id=%s AND mode='model' AND provider_model=%s AND status<>'RUNNING'
                AND (%s::uuid IS NULL OR actor_id=%s::uuid)
                AND (%s::text IS NULL OR inputs->>'_provider_revision'=%s)
                AND finished_at>now()-interval '10 minutes' ORDER BY finished_at DESC LIMIT 1''', (WORKSPACE_ID, model, actor_id, actor_id, revision, revision))
            return _jsonable(c.fetchone())
