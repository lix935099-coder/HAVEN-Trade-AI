"""Authenticated tasks describe review evidence; they never approve a calculation."""
import hashlib
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4
from psycopg2.extras import Json
from .product_store import WORKSPACE_ID, StoreNotFound, StoreConflict, StoreValidationError, _jsonable, _uuid, _page
from .review_auth import AuthError


def materials_validated(materials):
    if not isinstance(materials,list) or len(materials)>20:
        raise StoreValidationError('At most 20 materials may be attached.')
    result=[]
    for value in materials:
        if not isinstance(value,dict):
            raise StoreValidationError('Invalid material.')
        kind=value.get('kind')
        allowed={'kind','url','note'} if kind=='url' else {'kind','name','sha256','note'}
        if kind not in {'url','file_metadata'} or set(value)-allowed:
            raise StoreValidationError('Unsupported material fields.')
        note=value.get('note','')
        if not isinstance(note,str) or len(note)>4000:
            raise StoreValidationError('Invalid material note.')
        if kind=='url':
            url=value.get('url')
            if not isinstance(url,str) or len(url)>2000:
                raise StoreValidationError('Invalid material URL.')
            try:
                parsed=urlsplit(url)
                valid=parsed.scheme in {'http','https'} and parsed.hostname and not parsed.username and not parsed.password
            except ValueError:
                valid=False
            if not valid or any(ord(ch)<33 for ch in url):
                raise StoreValidationError('Only HTTP(S) material URLs are allowed.')
            result.append({'kind':kind,'url':url,'note':note})
        else:
            name,digest=value.get('name'),value.get('sha256')
            if not isinstance(name,str) or not name.strip() or len(name)>255 or not isinstance(digest,str) or not re.fullmatch('[a-fA-F0-9]{64}',digest):
                raise StoreValidationError('File metadata requires a name and SHA256 digest.')
            result.append({'kind':kind,'name':name.strip(),'sha256':digest.lower(),'note':note,'verified':False})
    return result


def problem_codes(value):
    codes=set()
    def visit(item):
        if isinstance(item,dict):
            for key,val in item.items():
                if key in {'code','problem_code','reason_code','reason'} and isinstance(val,str):
                    codes.add(val)
                if key in {'problem_codes','reason_codes','review_reasons','reasons','blocking_reasons'} and isinstance(val,list):
                    codes.update(x for x in val if isinstance(x,str))
                visit(val)
        elif isinstance(item,list):
            for child in item: visit(child)
    visit(value)
    return sorted(codes)


class ReviewTasks:
    def __init__(self, products): self.products=products

    @staticmethod
    def _admin(actor):
        if actor['role']!='admin': raise AuthError(403,'Administrator permission required.')

    def _task(self,c,task_id,actor,lock=False):
        c.execute('SELECT * FROM public.trade_review_tasks WHERE workspace_id=%s AND id=%s'+(' FOR UPDATE' if lock else ''), (WORKSPACE_ID,_uuid(task_id)))
        row=c.fetchone()
        if row is None or (actor['role']=='reviewer' and str(row['assignee_id'])!=actor['id']):
            raise StoreNotFound('Review task not found.')
        return _jsonable(dict(row))

    @staticmethod
    def _event(c,task,actor,event_type,note,materials):
        c.execute('''INSERT INTO public.trade_review_events(task_id,actor_id,actor_name,event_type,status,note,materials)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (task['id'],actor['id'],actor['display_name'],event_type,task['status'],note,Json(materials)))

    def create(self,actor,snapshot_id,question):
        self._admin(actor)
        if not question.strip(): raise StoreValidationError('Question is required.')
        snapshot=self.products.get_snapshot(snapshot_id)
        pack=snapshot['result'].get('evidence_pack',{})
        fingerprint=hashlib.sha256(json.dumps({'policy_versions':snapshot['policy_versions'],'frozen_policies':pack.get('frozen_policies'),
            'coverage_checks':pack.get('coverage_checks')},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        task_id=str(uuid4())
        with self.products._transaction(write=True) as c:
            c.execute('''INSERT INTO public.trade_review_tasks(id,workspace_id,product_id,product_version_id,snapshot_id,question,problem_codes,policy_fingerprint)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', (task_id,WORKSPACE_ID,snapshot['product_id'],snapshot['product_version_id'],snapshot['snapshot_id'],question.strip(),Json(problem_codes(snapshot['result'])),fingerprint))
            task=self._task(c,task_id,actor)
            self._event(c,task,actor,'CREATED',question.strip(),[])
        return self.get(actor,task_id)

    def list(self,actor,limit=100,offset=0):
        _page(limit,offset)
        with self.products._transaction() as c:
            c.execute('''SELECT t.*,u.display_name AS assignee_name FROM public.trade_review_tasks t
                LEFT JOIN public.trade_review_users u ON u.id=t.assignee_id WHERE t.workspace_id=%s
                AND (%s::uuid IS NULL OR t.assignee_id=%s::uuid) ORDER BY t.created_at DESC,t.id LIMIT %s OFFSET %s''',
                (WORKSPACE_ID,actor['id'] if actor['role']=='reviewer' else None,actor['id'] if actor['role']=='reviewer' else None,limit,offset))
            return _jsonable([dict(row) for row in c.fetchall()])

    def get(self,actor,task_id):
        with self.products._transaction() as c:
            task=self._task(c,task_id,actor)
            c.execute('SELECT id,event_type,actor_id,actor_name,status,note,materials,created_at FROM public.trade_review_events WHERE task_id=%s ORDER BY id',(task['id'],))
            task['events']=_jsonable([dict(row) for row in c.fetchall()])
            c.execute('SELECT display_name FROM public.trade_review_users WHERE id=%s',(task['assignee_id'],))
            assigned=c.fetchone()
            task['assignee_name']=assigned['display_name'] if assigned else None
            c.execute('''SELECT id AS snapshot_id,product_version_id,source_snapshot_id,source_relation,created_at,result->>'status' AS status,result->'review_actor' AS review_actor
                FROM public.calculation_snapshots WHERE workspace_id=%s AND source_snapshot_id=%s ORDER BY created_at,id''',(WORKSPACE_ID,task['snapshot_id']))
            task['recalculations']=_jsonable([dict(row) for row in c.fetchall()])
        task['snapshot']=self.products.get_snapshot(task['snapshot_id'])
        original=self.products.get_product_version(task['product_id'],task['product_version_id'])
        current=self.products.get_current_version(task['product_id'],original['destination_key'])
        task['current_product_version_id']=current['product_version_id']
        task['version_is_current']=current['product_version_id']==task['product_version_id']
        return task

    def assign(self,actor,task_id,assignee_id,expected_revision,note):
        self._admin(actor)
        with self.products._transaction(write=True) as c:
            task=self._task(c,task_id,actor,True)
            if task['revision']!=expected_revision: raise StoreConflict('Task changed; refresh.')
            if task['status'] in {'RESOLVED','SUPERSEDED'}: raise StoreValidationError('Reopen a resolved task before assignment.')
            c.execute("SELECT 1 FROM public.trade_review_users WHERE workspace_id=%s AND id=%s AND active AND role='reviewer'",(WORKSPACE_ID,_uuid(assignee_id)))
            if not c.fetchone(): raise StoreValidationError('Assignee must be an active reviewer.')
            # Reassignment preserves an ongoing review state; initial assignment opens work.
            task['status']='ASSIGNED' if task['status']=='OPEN' else task['status']
            c.execute('UPDATE public.trade_review_tasks SET assignee_id=%s,status=%s,revision=revision+1 WHERE id=%s',(assignee_id,task['status'],task['id']))
            self._event(c,task,actor,'ASSIGNED',note.strip() or 'Review assigned.',[])
        return self.get(actor,task_id)

    def append(self,actor,task_id,expected_revision,status,note,materials):
        if actor['role'] not in {'admin','reviewer'}: raise AuthError(403,'Review permission required.')
        if not note.strip(): raise StoreValidationError('A reason or conclusion is required.')
        materials=materials_validated(materials)
        transitions={'ASSIGNED':{'IN_REVIEW'},'IN_REVIEW':{'NEEDS_MORE_INFO','RESOLVED'},'NEEDS_MORE_INFO':{'IN_REVIEW'},'REOPENED':{'IN_REVIEW'},'RESOLVED':{'REOPENED'}}
        with self.products._transaction(write=True) as c:
            task=self._task(c,task_id,actor,True)
            if task['revision']!=expected_revision: raise StoreConflict('Task changed; refresh.')
            if status in {'REOPENED','SUPERSEDED'}: self._admin(actor)
            allowed=status in transitions.get(task['status'],set()) or (status=='SUPERSEDED' and task['status'] not in {'RESOLVED','SUPERSEDED'})
            if not allowed: raise StoreValidationError('Invalid review state transition.')
            task['status']=status
            c.execute('UPDATE public.trade_review_tasks SET status=%s,revision=revision+1 WHERE id=%s',(status,task['id']))
            self._event(c,task,actor,'STATUS_CHANGED',note.strip(),materials)
        return self.get(actor,task_id)

    def authorize_recalculation(self,actor,snapshot_id):
        if actor['role']=='admin': return
        with self.products._transaction() as c:
            c.execute('''SELECT 1 FROM public.trade_review_tasks WHERE workspace_id=%s AND snapshot_id=%s
                AND assignee_id=%s AND status<>'SUPERSEDED' ''',(WORKSPACE_ID,snapshot_id,actor['id']))
            if actor['role']!='reviewer' or c.fetchone() is None: raise AuthError(403,'Assigned review permission required for recalculation.')
