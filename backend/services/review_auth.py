"""Local review identities. Passwords and session secrets never leave this service."""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from .product_store import WORKSPACE_ID, StoreValidationError, StoreConflict, StoreNotFound, _jsonable, _uuid

PUBLIC = 'id,username,display_name,role,active'

class AuthError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


def hash_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 512:
        raise StoreValidationError('Password must contain 12..512 characters.')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    return f'scrypt${salt.hex()}${digest.hex()}'


def verify_password(password, stored):
    try:
        _, salt, digest = stored.split('$')
        candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
        return hmac.compare_digest(candidate.hex(), digest)
    except (ValueError, TypeError, AttributeError):
        return False


def user_public(row):
    return {key: _jsonable(row[key]) for key in ('id','username','display_name','role')}


class ReviewAuth:
    def __init__(self, products):
        self.products = products

    def has_admin(self):
        with self.products._transaction() as c:
            c.execute("SELECT 1 FROM public.trade_review_users WHERE workspace_id=%s AND role='admin' AND active LIMIT 1", (WORKSPACE_ID,))
            return c.fetchone() is not None

    def create_user(self, actor, username, display_name, password, role, bootstrap=False):
        if not bootstrap and (not actor or actor['role'] != 'admin'):
            raise AuthError(403, 'Administrator permission required.')
        username = username.strip().lower()
        if not re.fullmatch(r'[a-z0-9_.-]{3,64}', username) or not display_name.strip() or len(display_name)>120:
            raise StoreValidationError('Invalid username or display name.')
        if role not in {'admin','reviewer','viewer'}:
            raise StoreValidationError('Invalid role.')
        digest = hash_password(password)
        from uuid import uuid4
        with self.products._transaction(write=True) as c:
            if bootstrap:
                c.execute("SELECT 1 FROM public.trade_review_users WHERE workspace_id=%s AND role='admin'", (WORKSPACE_ID,))
                if c.fetchone():
                    return None
            c.execute(f'''INSERT INTO public.trade_review_users
                (id,workspace_id,username,display_name,role,password_hash) VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT (workspace_id,username) DO NOTHING RETURNING {PUBLIC}''',
                (str(uuid4()),WORKSPACE_ID,username,display_name.strip(),role,digest))
            row = c.fetchone()
            if row is None:
                raise StoreConflict('Username already exists.')
            return {**user_public(row), 'active': row['active']}

    def list_users(self, actor):
        if actor['role'] != 'admin':
            raise AuthError(403, 'Administrator permission required.')
        with self.products._transaction() as c:
            c.execute(f'SELECT {PUBLIC} FROM public.trade_review_users WHERE workspace_id=%s ORDER BY username', (WORKSPACE_ID,))
            return [{**user_public(row),'active':row['active']} for row in c.fetchall()]

    def login(self, username, password):
        username = username.strip().lower()
        now = datetime.now(timezone.utc)
        error = None
        result = None
        # A workspace-wide bucket also bounds random-username guessing on this local app.
        with self.products._transaction(write=True) as c:
            c.execute('''INSERT INTO public.trade_review_login_limits(workspace_id,bucket)
                VALUES (%s,'login') ON CONFLICT DO NOTHING''', (WORKSPACE_ID,))
            c.execute("SELECT * FROM public.trade_review_login_limits WHERE workspace_id=%s AND bucket='login' FOR UPDATE", (WORKSPACE_ID,))
            bucket = c.fetchone()
            reset = now - bucket['window_start'] >= timedelta(minutes=5)
            if not reset and bucket['failures'] >= 10:
                error = AuthError(429, 'Too many failed sign-ins. Retry after five minutes.')
            else:
                c.execute('SELECT * FROM public.trade_review_users WHERE workspace_id=%s AND username=%s', (WORKSPACE_ID,username))
                row = c.fetchone()
                # Use the same expensive derivation for unknown identities.
                valid = verify_password(password, row['password_hash'] if row else 'scrypt$'+'00'*16+'$'+'00'*64)
                if not row or not row['active'] or not valid:
                    c.execute("""UPDATE public.trade_review_login_limits SET failures=%s,window_start=%s
                        WHERE workspace_id=%s AND bucket='login'""", (1 if reset else bucket['failures']+1, now if reset else bucket['window_start'], WORKSPACE_ID))
                    error = AuthError(401, 'Invalid username or password.')
                else:
                    c.execute("UPDATE public.trade_review_login_limits SET failures=0,window_start=%s WHERE workspace_id=%s AND bucket='login'", (now,WORKSPACE_ID))
                    token = secrets.token_urlsafe(32)
                    c.execute('INSERT INTO public.trade_review_sessions(token_hash,workspace_id,user_id,expires_at) VALUES (%s,%s,%s,%s)',
                        (hashlib.sha256(token.encode()).hexdigest(),WORKSPACE_ID,row['id'],now+timedelta(hours=8)))
                    result = (user_public(row), token)
        if error:
            raise error
        return result

    def session_user(self, token):
        if not token or len(token)>256:
            return None
        with self.products._transaction() as c:
            c.execute('''SELECT u.* FROM public.trade_review_users u JOIN public.trade_review_sessions s ON s.user_id=u.id
                AND s.workspace_id=u.workspace_id WHERE s.workspace_id=%s AND s.token_hash=%s
                AND s.revoked_at IS NULL AND s.expires_at>now() AND u.active''', (WORKSPACE_ID,hashlib.sha256(token.encode()).hexdigest()))
            row = c.fetchone()
            return user_public(row) if row else None

    def logout(self, token):
        if token:
            with self.products._transaction(write=True) as c:
                c.execute('UPDATE public.trade_review_sessions SET revoked_at=now() WHERE workspace_id=%s AND token_hash=%s',
                    (WORKSPACE_ID,hashlib.sha256(token.encode()).hexdigest()))

    def _event(self, c, actor, target_id, event_type):
        c.execute('INSERT INTO public.trade_security_events(workspace_id,actor_id,target_id,event_type) VALUES (%s,%s,%s,%s)',
                  (WORKSPACE_ID, actor['id'], target_id, event_type))

    def _target(self, c, target_id):
        c.execute('SELECT * FROM public.trade_review_users WHERE workspace_id=%s AND id=%s FOR UPDATE', (WORKSPACE_ID, _uuid(target_id)))
        row = c.fetchone()
        if row is None:
            raise StoreNotFound('Account not found.')
        return row

    def _revoke(self, c, target_id):
        c.execute('UPDATE public.trade_review_sessions SET revoked_at=now() WHERE workspace_id=%s AND user_id=%s AND revoked_at IS NULL', (WORKSPACE_ID, target_id))

    def change_password(self, actor, current_password, new_password):
        digest = hash_password(new_password)
        with self.products._transaction(write=True) as c:
            row = self._target(c, actor['id'])
            if not row['active'] or not verify_password(current_password, row['password_hash']):
                raise AuthError(401, '当前密码不正确。')
            c.execute('UPDATE public.trade_review_users SET password_hash=%s WHERE workspace_id=%s AND id=%s', (digest, WORKSPACE_ID, actor['id']))
            self._revoke(c, actor['id'])
            self._event(c, actor, actor['id'], 'PASSWORD_CHANGED')
        return {'ok': True, 'sign_in_required': True}

    def reset_password(self, actor, target_id, new_password):
        if actor['role'] != 'admin':
            raise AuthError(403, 'Administrator permission required.')
        if str(target_id) == actor['id']:
            raise AuthError(422, '修改本人密码请验证当前密码。')
        digest = hash_password(new_password)
        with self.products._transaction(write=True) as c:
            self._target(c, target_id)
            c.execute('UPDATE public.trade_review_users SET password_hash=%s WHERE workspace_id=%s AND id=%s', (digest, WORKSPACE_ID, target_id))
            self._revoke(c, target_id)
            self._event(c, actor, target_id, 'PASSWORD_RESET')
        return {'ok': True}

    def set_active(self, actor, target_id, active):
        if actor['role'] != 'admin':
            raise AuthError(403, 'Administrator permission required.')
        with self.products._transaction(write=True) as c:
            row = self._target(c, target_id)
            if row['active'] == active:
                return {**user_public(row), 'active': active}
            if not active and row['role'] == 'admin':
                c.execute("SELECT count(*) AS count FROM public.trade_review_users WHERE workspace_id=%s AND active AND role='admin'", (WORKSPACE_ID,))
                if c.fetchone()['count'] <= 1:
                    raise AuthError(409, '不能停用最后一个活跃管理员。')
            c.execute('UPDATE public.trade_review_users SET active=%s WHERE workspace_id=%s AND id=%s', (active, WORKSPACE_ID, target_id))
            if not active:
                self._revoke(c, target_id)
            self._event(c, actor, target_id, 'ACCOUNT_ENABLED' if active else 'ACCOUNT_DISABLED')
            return {**user_public(row), 'active': active}

    def security_events(self, actor, limit=50, offset=0):
        if actor['role'] != 'admin':
            raise AuthError(403, 'Administrator permission required.')
        with self.products._transaction() as c:
            c.execute('SELECT id,actor_id,target_id,event_type,created_at FROM public.trade_security_events WHERE workspace_id=%s ORDER BY id DESC LIMIT %s OFFSET %s', (WORKSPACE_ID, limit, offset))
            return [_jsonable(dict(row)) for row in c.fetchall()]
