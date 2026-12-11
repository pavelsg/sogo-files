"""SOGo Files: fixed-upstream Nextcloud adapter. Run one worker."""
import json
import os
import re
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from urllib.parse import quote, unquote, urlsplit

import httpx
from defusedxml import ElementTree as ET
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.sogo_session import DEFAULT_INTERNAL_ORIGIN, active_mailbox, validate_internal_origin
from backend.store import AccountStore, Credential, StoreError

DAV = '{DAV:}'
PROPS = b'''<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop>
<d:resourcetype/><d:getcontentlength/><d:getlastmodified/><d:getcontenttype/>
<oc:permissions/></d:prop></d:propfind>'''
MAX_METADATA = 8 * 1024 * 1024
FILE_CHUNK_BYTES = 64 * 1024
ATTACHMENT_BUFFER_BUDGET = 320 * 1024 * 1024
ATTACHMENT_MAX_CONCURRENT = 8
SHARES_ENDPOINT = '/ocs/v2.php/apps/files_sharing/api/v1/shares'
SHARE_OUTCOME_UNKNOWN = 'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.'
API_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; sandbox",
}


def fail(code, message):
    raise HTTPException(code, message)


def parts(path):
    # Input is already decoded once by HTTP framework. Encode each component once.
    if not isinstance(path, str) or not path.startswith('/') or path.startswith('//') or len(path) > 4096:
        fail(400, 'Invalid absolute file path')
    p = path[1:].removesuffix('/')
    names = p.split('/') if p else []
    if any(not n or n in ('.', '..') or '\\' in n or any(ord(c) < 32 or ord(c) == 127 for c in n) for n in names):
        fail(400, 'Invalid file path component')
    return names


def encoded(names):
    return '/'.join(quote(n, safe='') for n in names)


def canonical(path):
    return '/' + '/'.join(parts(path))


def check_segment(uid):
    if not isinstance(uid, str) or not uid or parts('/' + uid) != [uid]:
        fail(502, 'Nextcloud returned an invalid user ID')
    return uid


def base_url(value, *, origin=False):
    v = value.rstrip('/')
    u = urlsplit(v)
    if u.scheme != 'https' or not u.hostname or u.username or u.password or u.query or u.fragment or (origin and u.path):
        raise ValueError('Use a fixed HTTPS URL (PUBLIC_ORIGIN must not have a path)')
    if u.path and any(x in ('.', '..') for x in u.path.split('/')):
        raise ValueError('Invalid base path')
    return v


def safe_url(url, base, allowed):
    # Never send app passwords or poll tokens to a URL chosen by the browser or a redirect.
    if not isinstance(url, str):
        fail(502, 'Invalid Nextcloud URL')
    u, b = urlsplit(url), urlsplit(base)
    if (u.scheme, u.netloc) != (b.scheme, b.netloc) or u.username or u.password or u.query or u.fragment:
        fail(502, 'Unexpected Nextcloud URL origin')
    relative = u.path[len(b.path):] if u.path.startswith(b.path + '/') else None
    if relative is None or not any(relative.startswith(p) if p.endswith('/') else relative == p for p in allowed):
        fail(502, 'Unexpected Nextcloud URL path')
    if any(n in ('.', '..') for n in unquote(u.path).split('/')):
        fail(502, 'Unexpected Nextcloud URL path')
    return url


def parse_listing(xml, requested, dav_root):
    """Only direct children of the requested directory, successful propstats only."""
    try:
        root = ET.fromstring(xml)
    except Exception:
        # Includes defusedxml's prohibited entity/DTD exceptions.
        fail(502, 'Invalid WebDAV XML response')
    if root.tag != DAV + 'multistatus':
        fail(502, 'Unexpected WebDAV response')
    parent = parts(requested)
    base = urlsplit(dav_root)
    prefix = base.path.rstrip('/') + '/'
    result = []
    found_folder = False
    for entry in root.findall(DAV + 'response'):
        href = entry.findtext(DAV + 'href', '')
        try:
            u = urlsplit(href)
        except ValueError:
            continue
        if u.netloc and (u.scheme, u.netloc) != (base.scheme, base.netloc):
            continue
        if u.query or u.fragment or not u.path.startswith(prefix):
            # Some servers omit the final slash on the user's root collection.
            if u.path != prefix.rstrip('/') or u.query or u.fragment:
                continue
        raw = u.path[len(prefix):].rstrip('/')
        try:
            names = [unquote(s, errors='strict') for s in raw.split('/')] if raw else []
        except UnicodeDecodeError:
            continue
        if any('/' in n for n in names):
            continue
        try:
            if parts('/' + '/'.join(names)) != names:
                continue
        except HTTPException:
            continue
        prop = {}
        for ps in entry.findall(DAV + 'propstat'):
            if re.search(r'\s200(?:\s|$)', ps.findtext(DAV + 'status', '')):
                p = ps.find(DAV + 'prop')
                if p is not None:
                    prop.update({child.tag: child for child in p})
        typ = prop.get(DAV + 'resourcetype')
        if typ is None:
            continue
        folder = typ.find(DAV + 'collection') is not None
        if names == parent:
            found_folder = folder
            continue
        if names[:-1] != parent or len(names) != len(parent) + 1:
            continue
        def text(tag):
            el = prop.get(tag)
            return el.text if el is not None else None
        size = text(DAV + 'getcontentlength')
        result.append(dict(name=names[-1], path='/' + '/'.join(names),
                           type='directory' if folder else 'file',
                           size=int(size) if not folder and size and size.isdecimal() and len(size) <= 19 else None,
                           modified=text(DAV + 'getlastmodified'),
                           permissions=text('{http://owncloud.org/ns}permissions')))
    if not found_folder:
        fail(404, 'Directory not found or inaccessible')
    return sorted(result, key=lambda x: (x['type'] != 'directory', x['name'].casefold()))


class Share(BaseModel):
    """Describe a request to create a read-only public Nextcloud link."""

    path: str = Field(max_length=4096)
    days: int = Field(default=7, ge=1, le=30)
    password: SecretStr | None = None


class AttachmentCapacityMiddleware:
    """Reserve attachment buffer capacity until the response is sent or cancelled."""

    def __init__(self, app: ASGIApp, *, max_concurrent: int) -> None:
        """Set the number of transfers that can hold buffers in this worker.

        Args:
            app: Downstream Files API application.
            max_concurrent: Maximum number of in-flight attachment responses.
        """
        self.app = app
        self.slots = threading.BoundedSemaphore(max_concurrent)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply backpressure to attachment requests without queueing them.

        Args:
            scope: ASGI connection scope.
            receive: Callback for receiving ASGI messages.
            send: Callback for sending ASGI messages.
        """
        if scope['type'] != 'http' or scope['method'] != 'GET':
            await self.app(scope, receive, send)
            return
        root_path = scope.get('root_path', '').rstrip('/')
        if scope['path'] not in ('/attachment', root_path + '/attachment'):
            await self.app(scope, receive, send)
            return
        if not self.slots.acquire(blocking=False):
            response = JSONResponse(
                {'detail': 'Attachment capacity is busy. Try again shortly.'},
                status_code=503,
                headers=API_HEADERS,
            )
            await response(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.slots.release()


def create_app(
    config=None,
    transport: httpx.BaseTransport | None = None,
    *,
    sogo_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Build the Files API for one configured SOGo instance.

    Args:
        config: Configuration mapping. Defaults to the service environment.
        transport: Optional Nextcloud transport for tests.
        sogo_transport: Optional SOGo transport for tests.

    Returns:
        The FastAPI application.
    """
    cfg = os.environ if config is None else config
    nc = base_url(cfg['NEXTCLOUD_URL'])
    origin = base_url(cfg['PUBLIC_ORIGIN'], origin=True)
    sogo_origin = validate_internal_origin(cfg.get('SOGO_INTERNAL_ORIGIN', DEFAULT_INTERNAL_ORIGIN))
    store = AccountStore(cfg['MYSQL_DSN'], cfg['CREDENTIAL_KEY'])
    limit = int(cfg.get('ATTACHMENT_MAX_BYTES', 15 * 1024 * 1024))
    if not 0 < limit <= 100 * 1024 * 1024:
        raise ValueError('Attachment limit must be between 1 byte and 100 MiB')

    @asynccontextmanager
    async def lifespan(_app):
        """Check storage and initialize the application schema before serving."""
        await run_in_threadpool(store.initialize)
        yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    pending = {}
    guard = threading.RLock()  # Single worker; serialize one-time grant consumption.

    @app.exception_handler(StoreError)
    async def storage_unavailable(_request, _error):
        """Report a storage failure without exposing database connection details."""
        return JSONResponse(status_code=503, content={'detail': 'Files storage is unavailable'})

    @app.middleware('http')
    async def no_cache(request, call_next):
        """Apply privacy and content headers to Files API responses."""
        response = await call_next(request)
        response.headers.update(API_HEADERS)
        return response

    # Reserve headroom for bytearray growth and transfer overhead.
    # Register outside the HTTP middleware so the slot covers downstream sends.
    max_concurrent = min(ATTACHMENT_MAX_CONCURRENT, ATTACHMENT_BUFFER_BUDGET // (3 * limit))
    app.add_middleware(AttachmentCapacityMiddleware, max_concurrent=max_concurrent)

    def session(request: Request) -> tuple[str, bytes]:
        """Validate browser request policy and resolve the native SOGo session."""
        if request.headers.get('sec-fetch-site') == 'cross-site':
            fail(403, 'Cross-site request denied')
        if request.method != 'GET':
            if request.headers.get('origin') != origin or request.headers.get('x-sogo-files') != '1':
                fail(403, 'Invalid request origin or CSRF header')
        return active_mailbox(request, origin, sogo_transport, internal_origin=sogo_origin)

    def identity(session_info: tuple[str, bytes] = Depends(session)) -> str:
        """Return the primary SOGo mailbox for an authenticated request."""
        return session_info[0]

    def client(cred: Credential | None = None):
        return httpx.Client(auth=(cred.login, cred.password.get_secret_value()) if cred else None,
                            timeout=httpx.Timeout(30, connect=10), follow_redirects=False,
                            trust_env=False, transport=transport,
                            headers={'User-Agent': 'SOGo Files/0.1', 'Accept-Encoding': 'identity'})

    def check(response, expected):
        if response.status_code in expected:
            return
        if response.status_code == 401:
            fail(401, 'Nextcloud authorization expired or was revoked. Disconnect and reconnect.')
        if response.status_code in (403, 404, 409, 413, 429):
            fail(response.status_code, 'Nextcloud refused the operation or the item is unavailable')
        fail(502, 'Unexpected response from Nextcloud')

    def request(method, url, cred=None, expected=(200,), **kw):
        try:
            with client(cred) as c, c.stream(method, url, **kw) as r:
                check(r, expected)
                content = bytearray()
                for chunk in r.iter_bytes(chunk_size=65536):
                    if len(content) + len(chunk) > MAX_METADATA:
                        fail(502, 'Nextcloud metadata response too large')
                    content.extend(chunk)
                return r.status_code, bytes(content)
        except httpx.HTTPError:
            fail(502, 'Could not communicate with Nextcloud')

    def decode_json(raw):
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeDecodeError):
            fail(502, 'Invalid JSON from Nextcloud')

    def ocs(method, endpoint, cred, **kw):
        """Return OCS response data and distinguish rejection from upstream failure."""
        _, raw = request(method, nc + endpoint, cred, headers={'OCS-APIRequest': 'true', 'Accept': 'application/json'}, params={'format': 'json'}, **kw)
        data = decode_json(raw).get('ocs')
        if not isinstance(data, dict) or not isinstance(data.get('meta'), dict):
            fail(502, 'Invalid Nextcloud OCS response')
        status = str(data['meta'].get('statuscode'))
        if not re.fullmatch(r'[1-4][0-9]{2}', status):
            fail(502, 'Unexpected Nextcloud OCS status')
        if status not in ('100', '200'):
            fail(403, 'Nextcloud policy rejected this operation')
        return data.get('data', {})

    def account(user):
        cred = store.get(user)
        if not cred:
            fail(409, 'Connect your Nextcloud account first')
        return cred

    def root(cred):
        return nc + '/remote.php/dav/files/' + quote(cred.uid, safe='') + '/'

    def dav_url(cred, path):
        return root(cred) + encoded(parts(path))

    @app.get('/status')
    def status(user: str = Depends(identity)):
        cred = store.get(user)
        return {'connected': bool(cred), 'account': cred.uid if cred else None, 'attachmentMaxBytes': limit}

    @app.post('/connect')
    def connect(session_info: tuple[str, bytes] = Depends(session)):
        """Begin or resume an authorization for the verified browser session."""
        user, session_key = session_info
        with guard:
            if store.get(user):
                fail(409, 'Disconnect before linking another account')
            now = time.monotonic()
            for k in list(pending):
                if pending[k]['expires'] <= now:
                    del pending[k]
            if user in pending and pending[user]['session'] == session_key:
                return {'loginUrl': pending[user]['login'], 'expiresIn': max(0, int(pending[user]['expires'] - now))}
            if user not in pending and len(pending) >= 500:
                fail(503, 'Too many active login flows; retry later')
            _, raw = request('POST', nc + '/index.php/login/v2')
            data = decode_json(raw)
            try:
                endpoint = safe_url(data['poll']['endpoint'], nc, ['/login/v2/poll', '/index.php/login/v2/poll'])
                login = safe_url(data['login'], nc, ['/login/v2/flow/', '/index.php/login/v2/flow/'])
                token = data['poll']['token']
                if not isinstance(token, str) or not token or len(token) > 4096:
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                fail(502, 'Invalid login flow response')
            pending[user] = dict(endpoint=endpoint, login=login, token=token, expires=now + 1200, last=0, session=session_key)
            return {'loginUrl': login, 'expiresIn': 1200}

    @app.post('/connect/poll')
    def poll(session_info: tuple[str, bytes] = Depends(session)):
        """Claim a one-time grant for the browser session that started it."""
        user, session_key = session_info
        with guard:
            if store.get(user):
                return {'connected': True}
            flow = pending.get(user)
            now = time.monotonic()
            if not flow or flow['expires'] <= now:
                pending.pop(user, None)
                fail(410, 'Login flow expired. Start a new connection.')
            if flow['session'] != session_key:
                fail(410, 'Login flow belongs to a different SOGo session. Start a new connection.')
            if now - flow['last'] < 2:
                return {'connected': False}
            flow['last'] = now
            code, raw = request('POST', flow['endpoint'], expected=(200, 404), data={'token': flow['token']})
            if code == 404:
                return {'connected': False}
            pending.pop(user, None)  # Nextcloud returns credentials only once.
            data = decode_json(raw)
            try:
                login, password = data['loginName'], data['appPassword']
                if (
                    not isinstance(login, str) or not 1 <= len(login) <= 512
                    or ':' in login or not isinstance(password, str) or not 1 <= len(password) <= 4096
                ):
                    raise ValueError()
                if data['server'].rstrip('/') != nc:
                    raise ValueError()
            except (KeyError, TypeError, ValueError, AttributeError):
                fail(502, 'Nextcloud returned unexpected account details; revoke the grant and retry')
            # The login name can differ from both the DAV ID and the SOGo mailbox.
            granted = Credential(login=login, password=SecretStr(password), uid=login)
            try:
                info = ocs('GET', '/ocs/v2.php/cloud/user', granted)
                if not isinstance(info, dict):
                    fail(502, 'Invalid Nextcloud account response')
                cred = Credential(login=login, password=granted.password, uid=check_segment(info.get('id')))
                if not store.put(user, cred):
                    fail(409, 'A Nextcloud account is already connected')
            except (HTTPException, StoreError):
                revoke(granted)
                raise
            return {'connected': True}

    def revoke(cred: Credential) -> bool:
        """Best-effort revoke the Nextcloud app password through its own grant."""
        try:
            ocs('DELETE', '/ocs/v2.php/core/apppassword', cred)
        except HTTPException:
            return False
        return True

    @app.post('/connect/cancel')
    def cancel(session_info: tuple[str, bytes] = Depends(session)):
        """Cancel only the pending flow owned by this browser session."""
        user, session_key = session_info
        with guard:
            flow = pending.get(user)
            if flow is not None and flow['session'] == session_key:
                del pending[user]
        return {'cancelled': True}

    @app.post('/disconnect')
    def disconnect(user: str = Depends(identity)):
        """Unlink the mailbox and report whether upstream revocation succeeded."""
        with guard:
            pending.pop(user, None)
            cred = store.get(user)
            store.delete(user)
            revoked = revoke(cred) if cred else None
        return {'connected': False, 'revokedInNextcloud': revoked}

    @app.get('/list')
    def listing(path: str = '/', user: str = Depends(identity)):
        path = canonical(path)
        cred = account(user)
        url = dav_url(cred, path).rstrip('/') + '/'
        _, content = request('PROPFIND', url, cred, expected=(207,), headers={'Depth': '1', 'Content-Type': 'application/xml'}, content=PROPS)
        return {'path': path, 'items': parse_listing(content, path, root(cred))}

    def open_file(path, user):
        names = parts(path)
        if not names:
            fail(400, 'Select a file, not the root directory')
        cred = account(user)
        c = client(cred)
        try:
            r = c.send(c.build_request('GET', dav_url(cred, path)), stream=True)
            check(r, (200,))
        except BaseException as exc:
            c.close()
            if isinstance(exc, httpx.HTTPError):
                fail(502, 'Could not download from Nextcloud')
            raise
        disposition = "attachment; filename*=UTF-8''" + quote(names[-1], safe='')
        return c, r, {'Content-Disposition': disposition, 'X-Content-Type-Options': 'nosniff'}

    @app.get('/download')
    def download(path: str, user: str = Depends(identity)):
        c, r, headers = open_file(path, user)
        def stream():
            try:
                yield from r.iter_bytes(chunk_size=65536)
            finally:
                r.close()
                c.close()
        return StreamingResponse(stream(), media_type='application/octet-stream', headers=headers)

    @app.get('/attachment')
    def attachment(path: str, user: str = Depends(identity)):
        """Buffer a complete attachment after enforcing the configured size limit."""
        c, r, headers = open_file(path, user)
        try:
            # The client requested identity encoding. Decoders can expand data
            # before the byte limit below has a chance to check it.
            if r.headers.get('content-encoding', '').strip().lower() not in ('', 'identity'):
                fail(502, 'Nextcloud returned an unsupported attachment encoding')
            length = r.headers.get('content-length', '')
            if length.isdecimal() and int(length) > limit:
                fail(413, 'File exceeds the attachment limit; share a link instead')
            data = bytearray()
            for chunk in r.iter_bytes(chunk_size=FILE_CHUNK_BYTES):
                if len(data) + len(chunk) > limit:
                    fail(413, 'File exceeds the attachment limit; share a link instead')
                data.extend(chunk)
        except httpx.HTTPError:
            fail(502, 'Could not download the attachment')
        finally:
            r.close()
            c.close()

        async def chunks() -> AsyncIterator[bytes]:
            """Send bounded chunks so slow recipients apply backpressure."""
            for offset in range(0, len(data), FILE_CHUNK_BYTES):
                yield bytes(data[offset:offset + FILE_CHUNK_BYTES])

        headers['Content-Length'] = str(len(data))
        return StreamingResponse(chunks(), media_type='application/octet-stream', headers=headers)

    @app.post('/share')
    def share(item: Share, user: str = Depends(identity)):
        """Create a public link and resolve or surface uncertain outcomes."""
        path = canonical(item.path)
        if path == '/':
            fail(400, 'Select a file or subdirectory to share')
        cred = account(user)
        fields = {'path': path, 'shareType': '3', 'permissions': '1',
                  'expireDate': (date.today() + timedelta(days=item.days)).isoformat()}
        if item.password:
            password = item.password.get_secret_value()
            if len(password) > 256:
                fail(400, 'Share password too long')
            if password:
                fields['password'] = password
        try:
            data = ocs('POST', SHARES_ENDPOINT, cred, data=fields)
        except HTTPException as error:
            if error.status_code != 502:
                raise
            fail(502, SHARE_OUTCOME_UNKNOWN)
        if not isinstance(data, dict):
            fail(502, SHARE_OUTCOME_UNKNOWN)
        share_id = data.get('id')
        try:
            url = safe_url(data.get('url'), nc, ['/s/', '/index.php/s/'])
            if url.endswith('/s/'):
                fail(502, 'Nextcloud returned a share URL without a token')
        except (HTTPException, ValueError):
            # A successful create response identifies its new share. Only a
            # validated numeric ID can be used to address it for cleanup.
            if not re.fullmatch(r'[1-9][0-9]{0,19}', str(share_id)):
                fail(502, SHARE_OUTCOME_UNKNOWN)
            try:
                ocs('DELETE', f'{SHARES_ENDPOINT}/{share_id}', cred)
            except HTTPException:
                fail(502, SHARE_OUTCOME_UNKNOWN)
            fail(502, 'Nextcloud returned an unusable link. The new share was revoked.')
        return {'url': url, 'expires': data.get('expiration'), 'id': share_id}

    return app
