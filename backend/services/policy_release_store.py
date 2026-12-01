"""Immutable rule packages with independent publication and withdrawal guards."""

import hashlib
import json
from decimal import Decimal
from uuid import uuid4
from psycopg2.extras import Json
from .product_store import WORKSPACE_ID, StoreConflict, StoreNotFound, StoreValidationError, _jsonable
from .review_auth import AuthError
from .official_policy_store import OfficialPolicyStore
from .official_policy_intake import PARSER_VERSION
from .policy_release_model import RulePackage, package_issues, package_repository, require_request_scope


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class PolicyReleaseStore:
    def __init__(self, products):
        self.products = products
        self.sources = OfficialPolicyStore(products)

    @staticmethod
    def may_write(actor):
        if actor['role'] not in {'admin', 'reviewer'}:
            raise AuthError(403, '查看者不能修改规则包。')

    def _candidate(self, c, candidate_id):
        c.execute('''SELECT c.*,d.source_id,d.sha256,d.final_url,d.byte_length
            FROM public.trade_policy_candidates c JOIN public.trade_policy_documents d
            ON (d.workspace_id,d.id)=(c.workspace_id,c.document_id)
            WHERE c.workspace_id=%s AND c.id=%s''', (WORKSPACE_ID, candidate_id))
        row = c.fetchone()
        if row is None: raise StoreNotFound('来源候选不存在。')
        return row

    def _bindings(self, c, package):
        ids = sorted({str(value) for component in package.components for value in component.candidate_ids})
        rows = []
        for candidate_id in ids:
            row = self._candidate(c, candidate_id)
            rows.append({'candidate_id': candidate_id, 'candidate_revision': row['revision'],
                'document_id': str(row['document_id']), 'document_sha256': row['sha256'],
                'payload_sha256': fingerprint(row['payload']), 'parser_version': row['parser_version'],
                'source_id': row['source_id'], 'source_url': row['final_url']})
        return rows

    def _issues(self, c, row):
        package = RulePackage.model_validate(row['payload'])
        issues, candidates = package_issues(package), {}
        def add(code, message): issues.append({'code': code, 'message': message})
        for binding in row['source_bindings']:
            current = self._candidate(c, binding['candidate_id'])
            candidates[binding['candidate_id']] = current
            if (current['revision'] != binding['candidate_revision'] or current['sha256'] != binding['document_sha256']
                    or fingerprint(current['payload']) != binding['payload_sha256'] or current['parser_version'] != PARSER_VERSION):
                add('SOURCE_REFERENCE_CHANGED', '引用或解析版本已变化，请核查后创建新草稿。')
            if current['review_status'] != 'SOURCE_CHECKED':
                add('SOURCE_NOT_CHECKED', '引用来源尚未核查或已驳回。')
            if current['payload'].get('market') != package.market:
                add('SOURCE_MARKET_MISMATCH', '引用来源与规则包市场不一致。')
            code = current['payload'].get('hs_code')
            if code and not package.hs_code.startswith(code):
                add('SOURCE_HS_MISMATCH', '引用税目不能覆盖本规则包的完整税号。')
            try: self.sources.read_raw(current)
            except (StoreNotFound, StoreValidationError): add('SOURCE_ARCHIVE_UNAVAILABLE', '引用原文缺失或摘要不符。')
        for component in package.components:
            if component.disposition != 'APPLICABLE': continue
            rows = [candidates[str(value)] for value in component.candidate_ids if str(value) in candidates]
            kinds = {'general_duty_candidate', 'cn_duty_candidate'} if component.fee_type == 'AD_VALOREM_DUTY' else {'standard_vat_candidate'}
            if component.fee_type != 'FIXED_PARCEL_FEE':
                matching = [source for source in rows if source['payload'].get('kind') in kinds
                    and source['payload'].get('rate_fraction') is not None
                    and Decimal(source['payload']['rate_fraction']) == component.rate]
                if not matching: add('RATE_SOURCE_MISSING', '税率须对应一个已核查的简单数值候选；不支持自行合并税率。')
            elif not any(source['payload'].get('fixed_amount') == str(component.fixed_amount) for source in rows):
                add('FIXED_AMOUNT_SOURCE_MISSING', '固定金额尚无可表示的结构化来源候选。')
            if component.fee_type == 'IMPORT_VAT' and not any(source['source_id'] == 'de-vat-base' for source in rows):
                add('VAT_BASE_SOURCE_MISSING', '德国进口 VAT 还须引用已核查的计税基础资料。')
        return issues

    def _row(self, c, package_id):
        c.execute('SELECT * FROM public.trade_policy_packages WHERE workspace_id=%s AND id=%s', (WORKSPACE_ID, package_id))
        row = c.fetchone()
        if row is None: raise StoreNotFound('规则包不存在。')
        return row

    def _event(self, c, row, actor, note):
        c.execute('''INSERT INTO public.trade_policy_package_events
            (workspace_id,package_id,actor_id,actor_name,status,revision,note) VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (WORKSPACE_ID, row['id'], actor['id'], actor['display_name'], row['status'], row['revision'], note))

    def create(self, actor, package):
        self.may_write(actor)
        payload = package.model_dump(mode='json')
        with self.products._transaction(write=True) as c:
            bindings = self._bindings(c, package)
            c.execute('''INSERT INTO public.trade_policy_packages
                (id,workspace_id,author_id,author_name,payload,source_bindings,content_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
                (str(uuid4()), WORKSPACE_ID, actor['id'], actor['display_name'], Json(payload), Json(bindings), fingerprint(payload)))
            row = c.fetchone()
            self._event(c, row, actor, '建立不可变规则草稿；尚未发布。')
            return _jsonable({**row, 'issues': self._issues(c, row)})

    def get(self, package_id):
        with self.products._transaction() as c:
            row = self._row(c, package_id)
            issues = self._issues(c, row)
            c.execute('''SELECT actor_id,actor_name,status,revision,note,created_at FROM public.trade_policy_package_events
                WHERE workspace_id=%s AND package_id=%s ORDER BY id''', (WORKSPACE_ID, package_id))
            return _jsonable({**row, 'issues': issues, 'events': c.fetchall()})

    def list(self, limit=50, offset=0):
        with self.products._transaction() as c:
            c.execute('''SELECT id,author_id,author_name,payload,status,revision,created_at FROM public.trade_policy_packages
                WHERE workspace_id=%s ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s''', (WORKSPACE_ID, limit, offset))
            return _jsonable(c.fetchall())

    def transition(self, actor, package_id, expected_revision, status, note):
        self.may_write(actor)
        if not note.strip() or len(note) > 4000: raise StoreValidationError('状态变更须填写说明。')
        with self.products._transaction(write=True) as c:
            row = self._row(c, package_id)
            if row['revision'] != expected_revision: raise StoreConflict('规则包修订已变化。')
            author = str(row['author_id']) == actor['id']
            if status == 'IN_REVIEW' and row['status'] == 'DRAFT':
                if not author: raise AuthError(403, '仅作者可以提交草稿。')
            elif status == 'PUBLISHED' and row['status'] == 'IN_REVIEW':
                if actor['role'] != 'admin' or author: raise AuthError(403, '发布须由另一管理员复核，作者不能自行发布。')
            elif status == 'REJECTED' and row['status'] == 'IN_REVIEW':
                if author: raise AuthError(403, '复核须由另一账号处理。')
            elif status == 'WITHDRAWN' and row['status'] == 'PUBLISHED':
                if actor['role'] != 'admin': raise AuthError(403, '仅管理员可以撤回发布。')
            else: raise StoreValidationError('无效的规则包状态迁移。')
            if status in {'IN_REVIEW', 'PUBLISHED'}:
                issues = self._issues(c, row)
                if issues: raise StoreValidationError('；'.join(dict.fromkeys(item['message'] for item in issues)))
            c.execute('''UPDATE public.trade_policy_packages SET status=%s,revision=revision+1
                WHERE workspace_id=%s AND id=%s RETURNING *''', (status, WORKSPACE_ID, package_id))
            updated = c.fetchone()
            self._event(c, updated, actor, note.strip())
        return self.get(package_id)

    def active(self, actor, package_id):
        self.may_write(actor)
        with self.products._transaction() as c:
            row = self._row(c, package_id)
            self.guard(c, package_id, row['revision'])
            package = RulePackage.model_validate(row['payload'])
            c.execute('''SELECT id,actor_id,actor_name,note,created_at FROM public.trade_policy_package_events
                WHERE workspace_id=%s AND package_id=%s AND status='PUBLISHED' ORDER BY id DESC LIMIT 1''', (WORKSPACE_ID, package_id))
            row['publication'] = c.fetchone()
            return _jsonable(row), package_repository(package, str(row['id']), row['source_bindings'])

    def eligible(self, request):
        results = []
        with self.products._transaction() as c:
            c.execute('''SELECT * FROM public.trade_policy_packages WHERE workspace_id=%s AND status='PUBLISHED'
                AND payload->>'market'=%s AND payload->>'hs_code'=%s ORDER BY created_at DESC''',
                (WORKSPACE_ID, request.product.market.value, request.product.hs_code_candidate))
            rows = c.fetchall()
            for row in rows:
                try: require_request_scope(RulePackage.model_validate(row['payload']), request)
                except ValueError: continue
                if not self._issues(c, row):
                    results.append({'id': str(row['id']), 'title': row['payload']['title'], 'revision': row['revision']})
        return results

    def guard(self, c, package_id, revision):
        row = self._row(c, package_id)
        if row['status'] != 'PUBLISHED' or row['revision'] != revision:
            raise StoreConflict('规则包已撤回、尚未发布或修订发生变化。')
        issues = self._issues(c, row)
        if issues: raise StoreValidationError('；'.join(dict.fromkeys(item['message'] for item in issues)))
