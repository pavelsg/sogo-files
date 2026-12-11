import asyncio
import os
from base64 import b64decode
from collections.abc import Iterator
from urllib.parse import parse_qs
from uuid import uuid4
from xml.etree import ElementTree
from xml.sax.saxutils import escape

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import create_app, filter_report, parse_listing, parse_search_results
from backend.sogo_session import validate_internal_origin
from backend.store import AccountStore

DSN = os.getenv('SOGO_FILES_TEST_MYSQL_DSN')
ALICE = {'Cookie': '0xHIGHFLYxSOGo=alice-session'}
ALICE_OTHER = {'Cookie': '0xHIGHFLYxSOGo=other-alice-session'}
BOB = {'Cookie': '0xHIGHFLYxSOGo=bob-session'}
ORIGIN_HEADERS = {'Origin': 'https://mail.example.test', 'X-Sogo-Files': '1'}


NC = 'https://cloud.example.test/nextcloud'
ORIGIN = 'https://mail.example.test'
ROOT = '/nextcloud/remote.php/dav/files/alice/'
TEAM_ROOT = '/nextcloud/remote.php/dav/groupfolders/alice/'
NEXTCLOUD_PREVIEW = '/nextcloud/index.php/core/preview.png'
PREVIEW_PNG = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQDC0HAAFYAN5yXxWBAAAAAElFTkSuQmCC')
PREVIEW_TEXT_LIMIT = 256 * 1024
PREVIEW_IMAGE_LIMIT = 4 * 1024 * 1024
DAV_NS = {'d': 'DAV:', 'oc': 'http://owncloud.org/ns', 'nc': 'http://nextcloud.org/ns'}


def xml_entry(path, directory=False, size='7', status='200 OK', *, properties=''):
    """Build a DAV response with optional feature-specific properties."""
    return f'''<d:response><d:href>{escape(path)}</d:href><d:propstat><d:prop>
    <d:resourcetype>{'<d:collection/>' if directory else ''}</d:resourcetype>
    <d:getcontentlength>{size}</d:getcontentlength><d:getlastmodified>Thu, 10 Dec 2026 10:00:00 GMT</d:getlastmodified>
    {properties}</d:prop><d:status>HTTP/1.1 {status}</d:status></d:propstat></d:response>'''


def listing(*entries):
    """Wrap valid DAV responses in a multi-status document."""
    namespaces = ' '.join(f'xmlns:{prefix}="{uri}"' for prefix, uri in DAV_NS.items())
    return (f'<d:multistatus {namespaces}>' + ''.join(entries) + '</d:multistatus>').encode()


def ocs(data, code=200):
    return httpx.Response(200, json={'ocs': {'meta': {'statuscode': code}, 'data': data}})


@pytest.fixture
def setup(monkeypatch, request):
    """Run the HTTP contract with isolated storage and both upstreams controlled."""
    if not DSN:
        class MemoryStore:
            """Provide the persistence interface for HTTP-only tests."""

            def __init__(self, _dsn, _key):
                self.accounts = {}

            def initialize(self):
                """Prepare an empty test store."""

            def get(self, owner):
                """Return the credential owned by this mailbox."""
                return self.accounts.get(owner)

            def put(self, owner, credential):
                """Write one binding and reject replacement."""
                if owner in self.accounts:
                    return False
                self.accounts[owner] = credential
                return True

            def delete(self, owner):
                """Remove only the specified mailbox's binding."""
                self.accounts.pop(owner, None)

        monkeypatch.setattr('backend.app.AccountStore', MemoryStore)
    state = {'poll_status': 200, 'uid': 'alice', 'requests': [], 'oversize': False, 'bad_poll': False, 'redirect': False, 'share_code': 200, 'revoke_code': 200, 'sogo_override': None}
    def upstream(req):
        state['requests'].append(req)
        path = req.url.path
        if path.endswith('/index.php/login/v2'):
            return httpx.Response(200, json={'login': NC + '/login/v2/flow/123', 'poll': {'endpoint': ('https://evil.example' if state['bad_poll'] else NC) + '/login/v2/poll', 'token': 'secret-poll'}})
        if path.endswith('/login/v2/poll'):
            assert parse_qs(req.content.decode()) == {'token':['secret-poll']}
            if state['poll_status'] == 404:
                return httpx.Response(404)
            return httpx.Response(200, json={'server':NC,'loginName':'alice@example.test','appPassword':'secret-app-pass'})
        assert req.headers['authorization'].startswith('Basic ')
        if path.endswith('/ocs/v2.php/cloud/user'):
            return ocs({'id':state['uid']})
        if path.endswith('/core/apppassword'):
            assert req.method == 'DELETE'
            assert req.headers['ocs-apirequest'] == 'true'
            return ocs([], state['revoke_code'])
        if 'browse_upstream' in state:
            return state['browse_upstream'](req)
        if req.method == 'PROPFIND':
            assert req.headers['depth'] == '1'
            return httpx.Response(207, content=listing(xml_entry(ROOT, True), xml_entry(ROOT + 'Docs/', True), xml_entry(ROOT + 'file%20%26%20%252e%25.txt'), xml_entry(ROOT+'Docs/nested.txt'), xml_entry(ROOT+'denied.txt', status='403 Forbidden'), xml_entry(ROOT+'bad%2Fname.txt')))
        if req.method == 'GET':
            if state['redirect']:
                return httpx.Response(302, headers={'location':'https://evil.example/steal'})
            if 'file_response' in state:
                return state['file_response']
            return httpx.Response(200, content=b'x' * (11 if state['oversize'] else 7), headers={'content-type':'text/html'})
        if req.method == 'DELETE' and path.endswith('/shares/123'):
            return ocs([], state.get('share_delete_code', 200))
        if req.method == 'POST' and path.endswith('/shares'):
            fields = parse_qs(req.content.decode())
            assert fields['shareType'] == ['3'] and fields['permissions'] == ['1'] and 'expireDate' in fields
            assert req.headers['ocs-apirequest'] == 'true'
            if state.get('share_timeout'):
                raise httpx.ReadTimeout('Share response timed out', request=req)
            if 'share_response' in state:
                return state['share_response']
            return ocs({'url':NC+'/s/example','id':'123','expiration':fields['expireDate'][0]}, state['share_code'])
        raise AssertionError(str(req.url))
    localpart = f'files-fixture-{uuid4().hex}'
    owners = (localpart + '@one.test', localpart + '@two.test')

    def sogo(req):
        assert str(req.url) == 'http://127.0.0.1:20000/SOGo/so/'
        assert req.headers['x-webobjects-server-url'] == ORIGIN
        assert req.headers['x-webobjects-server-name'] == 'mail.example.test'
        assert req.headers['x-webobjects-server-port'] == '443'
        assert 'authorization' not in req.headers
        assert 'x-files-user' not in req.headers
        if state['sogo_override'] is not None:
            return state['sogo_override']()
        owner = {
            '0xHIGHFLYxSOGo=alice-session': localpart + '%40one.test',
            '0xHIGHFLYxSOGo=other-alice-session': localpart + '%40one.test',
            '0xHIGHFLYxSOGo=bob-session': owners[1],
        }.get(req.headers['cookie'])
        if not owner:
            return httpx.Response(200, text='SOGo login')
        return httpx.Response(302, headers={'location': '/SOGo/so/' + owner})

    config = dict(NEXTCLOUD_URL=NC, PUBLIC_ORIGIN=ORIGIN, MYSQL_DSN=DSN or 'fixture',
                  CREDENTIAL_KEY=Fernet.generate_key().decode(),
                  ATTACHMENT_MAX_BYTES=str(getattr(request, 'param', 10)))
    app = create_app(config, httpx.MockTransport(upstream), sogo_transport=httpx.MockTransport(sogo))
    with TestClient(app, headers={**ALICE, **ORIGIN_HEADERS}) as client:
        try:
            yield client, state, config
        finally:
            if DSN:
                store = AccountStore(DSN, config['CREDENTIAL_KEY'])
                for owner in owners:
                    store.delete(owner)


def connect(client):
    r = client.post('/connect'); assert r.status_code == 200, r.text
    assert 'secret-poll' not in r.text
    r = client.post('/connect/poll'); assert r.status_code == 200, r.text
    assert r.json() == {'connected': True}


def test_connect_list_download_share_and_disconnect(setup):
    client, state, cfg = setup
    connect(client)
    status = client.get('/status').json()
    assert status['account'] == 'alice' and status['attachmentMaxBytes'] == 10
    r = client.get('/list'); assert r.status_code == 200, r.text
    items = r.json()['items']
    assert [i['name'] for i in items] == ['Docs', 'file & %2e%.txt']
    r = client.get('/download', params={'path':items[1]['path']})
    assert r.content == b'x'*7 and r.headers['content-type'] == 'application/octet-stream'
    assert r.headers['content-disposition'].startswith('attachment;')
    assert state['requests'][-1].url.raw_path.endswith(b'file%20%26%20%252e%25.txt')
    assert client.post('/share', json={'path':'/Docs','days':7}).json()['url'] == NC+'/s/example'
    assert client.post('/disconnect').json()['revokedInNextcloud'] is True
    assert client.get('/status').json()['connected'] is False


def test_auth_and_isolation(setup):
    client, state, _ = setup
    assert client.get('/status', headers={'Cookie': 'other=abc', 'X-Files-User': 'mailbox@one.test'}).status_code == 401
    assert client.post('/connect', headers={'Origin':'https://evil.example'}).status_code == 403
    assert client.get('/status', headers={'Sec-Fetch-Site':'cross-site'}).status_code == 403
    connect(client)
    assert client.get('/status', headers=BOB).json()['connected'] is False
    assert client.get('/list', headers=BOB).status_code == 409
    assert client.post('/disconnect', headers=BOB).status_code == 200
    assert client.get('/status').json()['connected'] is True


def test_paths(setup):
    client, state, _ = setup
    connect(client)
    for path in ['/../secret','/a/./b','/a//b','/a\\b','/a\x00b','relative']:
        assert client.get('/list', params={'path':path}).status_code == 400
    assert client.get('/download', params={'path':'/'}).status_code == 400


@pytest.mark.parametrize(('view', 'path', 'results'), [
    ('personal', '/', ['/Personal', '/mine.txt']),
    ('personal', '/Personal', ['/Personal/child.txt']),
    ('team-folders', '/', ['/Team']),
])
def test_listing_filters_personal_files_and_team_folders(setup, view, path, results):
    """Filter personal DAV listings and fall back when team-folder DAV is absent."""
    client, state, _ = setup
    connect(client)
    owner = '<oc:owner-id>alice</oc:owner-id>'
    group = '<nc:mount-type>group</nc:mount-type>'
    shared = '<nc:mount-type>shared</nc:mount-type>'
    content = listing(
        xml_entry(ROOT, True),
        xml_entry(ROOT + 'Personal/', True, properties=owner),
        xml_entry(ROOT + 'Personal/child.txt', properties=owner),
        xml_entry(ROOT + 'mine.txt', properties=owner),
        xml_entry(ROOT + 'Team/', True, properties=owner + group),
        xml_entry(ROOT + 'Team/inside.txt', properties=owner + group),
        xml_entry(ROOT + 'Incoming/', True, properties=owner + shared),
        xml_entry(ROOT + 'local-but-foreign.txt', properties='<oc:owner-id>bob</oc:owner-id>'),
    )

    def upstream(req: httpx.Request) -> httpx.Response:
        """Simulate an older server without the separate team-folder collection."""
        if req.url.path.rstrip('/') == TEAM_ROOT.rstrip('/'):
            assert view == 'team-folders'
            return httpx.Response(404)
        return httpx.Response(207, content=content)

    state['browse_upstream'] = upstream
    before = len(state['requests'])

    response = client.get('/list', params={'view': view, 'path': path})

    assert response.status_code == 200, response.text
    assert response.json()['path'] == path
    assert [item['path'] for item in response.json()['items']] == results
    request = state['requests'][-1]
    assert request.method == 'PROPFIND'
    assert request.url.path == ROOT + (path.strip('/') + '/' if path != '/' else '')
    assert request.headers['depth'] == '1'
    properties = ElementTree.fromstring(request.content).find('d:prop', DAV_NS)
    assert properties.find('nc:mount-type', DAV_NS) is not None
    if view == 'personal':
        assert properties.find('oc:owner-id', DAV_NS) is not None
    else:
        fallback_requests = state['requests'][before:]
        assert [req.url.path.rstrip('/') for req in fallback_requests] == [
            TEAM_ROOT.rstrip('/'), ROOT.rstrip('/'),
        ]


def test_team_folder_collection_maps_visible_mount_points(setup):
    """Use actual mount paths from the collection, including nested mounts."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(207, content=listing(
        xml_entry(TEAM_ROOT, True),
        xml_entry(TEAM_ROOT + 'Design/', True, properties=(
            '<nc:mount-point>/Teams/Design/</nc:mount-point><d:displayname>Design &amp; UX</d:displayname>'
        )),
        xml_entry(TEAM_ROOT + 'Ops/', True, properties='<nc:mount-point>/Ops/</nc:mount-point>'),
        xml_entry(TEAM_ROOT + 'Missing/', True),
        xml_entry(TEAM_ROOT + 'Traversal/', True, properties='<nc:mount-point>/Ops/../Data</nc:mount-point>'),
        xml_entry(TEAM_ROOT + 'Remote/', True, properties='<nc:mount-point>https://evil.example/Outside</nc:mount-point>'),
        xml_entry(TEAM_ROOT + 'Design/Nested/', True, properties='<nc:mount-point>/Unrelated</nc:mount-point>'),
        xml_entry('https://elsewhere.test' + TEAM_ROOT + 'Remote/', True, properties=(
            '<nc:mount-point>/Foreign</nc:mount-point>'
        )),
        xml_entry(TEAM_ROOT + 'file.txt', properties='<nc:mount-point>/File</nc:mount-point>'),
    ))
    before = len(state['requests'])

    response = client.get('/list', params={'view': 'team-folders'})

    assert response.status_code == 200, response.text
    items = response.json()['items']
    assert {(item['path'], item['name'], item['type']) for item in items} == {
        ('/Teams/Design', 'Design & UX', 'directory'), ('/Ops', 'Ops', 'directory')
    }
    request, = state['requests'][before:]
    assert request.method == 'PROPFIND' and request.url.path.rstrip('/') == TEAM_ROOT.rstrip('/')
    assert request.headers['depth'] == '1'
    assert ElementTree.fromstring(request.content).find('d:prop/nc:mount-point', DAV_NS) is not None


@pytest.mark.parametrize(('params', 'filter_name', 'filter_value'), [
    ({'view': 'favorites'}, 'oc:favorite', '1'),
    ({'view': 'tags', 'tag': '104'}, 'oc:systemtag', '104'),
])
def test_report_lists_nested_files_and_preserves_safe_paths(setup, params, filter_name, filter_value):
    """A virtual listing returns descendants without requiring a root response."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(207, content=listing(
        xml_entry(ROOT + 'Docs/Nested/', True),
        xml_entry(ROOT + 'Docs/name%20%26%20%252e.txt'),
        xml_entry(ROOT + 'Docs/denied.txt', status='403 Forbidden'),
        xml_entry(ROOT + 'Docs/%2e%2e/inaccessible.txt'),
        xml_entry(ROOT + 'Docs/unsafe%2Fname.txt'),
        xml_entry(ROOT + 'Docs/private.txt?name=other'),
        xml_entry('https://elsewhere.test' + ROOT + 'Docs/foreign.txt'),
        xml_entry('/nextcloud/remote.php/dav/files/bob/foreign.txt'),
    ))

    response = client.get('/list', params=params)

    assert response.status_code == 200, response.text
    assert response.json()['path'] == '/'
    assert {(item['path'], item['type']) for item in response.json()['items']} == {
        ('/Docs/Nested', 'directory'), ('/Docs/name & %2e.txt', 'file'),
    }
    request = state['requests'][-1]
    assert request.method == 'REPORT'
    assert request.url.path.rstrip('/') == ROOT.rstrip('/')
    report = ElementTree.fromstring(request.content)
    assert report.tag == '{http://owncloud.org/ns}filter-files'
    assert report.findtext(f'oc:filter-rules/{filter_name}', namespaces=DAV_NS) == filter_value


def test_tags_index_includes_only_visible_tags_with_numeric_ids(setup):
    """List visible tags using DAV metadata instead of trusting arbitrary paths."""
    client, state, _ = setup
    connect(client)
    tag_root = '/nextcloud/remote.php/dav/systemtags/'

    def tag_properties(name: str, *, visible: bool = True) -> str:
        """Represent one user-facing system tag."""
        return (
            f'<oc:display-name>{escape(name)}</oc:display-name>'
            f'<oc:user-visible>{str(visible).lower()}</oc:user-visible>'
        )

    state['browse_upstream'] = lambda req: httpx.Response(207, content=listing(
        xml_entry(tag_root, True),
        xml_entry(tag_root + '42', properties=tag_properties('Planning & ops')),
        xml_entry(tag_root + '43', properties=tag_properties('Hidden', visible=False)),
        xml_entry(tag_root + '44', properties=tag_properties('Denied'), status='403 Forbidden'),
        xml_entry(tag_root + '4/private', properties=tag_properties('Nested')),
        xml_entry(tag_root + 'invalid', properties=tag_properties('Invalid')),
        xml_entry('https://elsewhere.test' + tag_root + '46', properties=tag_properties('Wrong origin')),
    ))

    response = client.get('/list', params={'view': 'tags'})

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['path'] == '/' and payload['items'] == []
    assert [(str(tag['id']), tag['name']) for tag in payload['tags']] == [('42', 'Planning & ops')]
    request = state['requests'][-1]
    assert request.method == 'PROPFIND' and request.url.path.rstrip('/') == tag_root.rstrip('/')
    assert request.headers['depth'] == '1'


def test_recent_uses_account_scope_and_keeps_result_order(setup):
    """Recent is a bounded DAV search and keeps the server's activity order."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(207, content=listing(
        xml_entry(ROOT + 'Documents/Z.txt'),
        xml_entry(ROOT + 'Documents/A.txt'),
        xml_entry('/nextcloud/remote.php/dav/files/bob/secret.txt'),
    ))

    response = client.get('/list', params={'view': 'recent'})

    assert response.status_code == 200, response.text
    assert [item['path'] for item in response.json()['items']] == ['/Documents/Z.txt', '/Documents/A.txt']
    request = state['requests'][-1]
    assert request.method == 'SEARCH' and request.url.path.rstrip('/') == '/nextcloud/remote.php/dav'
    search = ElementTree.fromstring(request.content)
    assert search.findtext('.//d:scope/d:href', namespaces=DAV_NS).rstrip('/') == '/files/alice'
    assert search.findtext('.//d:scope/d:depth', namespaces=DAV_NS) == 'infinity'
    assert search.findtext('.//d:limit/d:nresults', namespaces=DAV_NS) == '100'
    assert search.find('.//d:orderby/d:order/d:descending', DAV_NS) is not None


def test_recent_retries_when_server_rejects_activity_properties(setup):
    """Keep Recent usable with older DAV search implementations."""
    client, state, _ = setup
    connect(client)

    def upstream(req: httpx.Request) -> httpx.Response:
        """Reject newer filter properties and allow a modified-date query."""
        if b'last_activity' in req.content or b'upload_time' in req.content:
            return httpx.Response(400)
        return httpx.Response(207, content=listing(xml_entry(ROOT + 'Current.txt')))

    state['browse_upstream'] = upstream
    before = len(state['requests'])

    response = client.get('/list', params={'view': 'recent'})

    assert response.status_code == 200, response.text
    assert [item['path'] for item in response.json()['items']] == ['/Current.txt']
    first, fallback = state['requests'][before:]
    first_xml = ElementTree.fromstring(first.content)
    fallback_xml = ElementTree.fromstring(fallback.content)
    assert first_xml.find('.//d:orderby//nc:last_activity', DAV_NS) is not None
    assert fallback_xml.find('.//d:orderby//d:getlastmodified', DAV_NS) is not None
    assert b'upload_time' not in fallback.content and b'last_activity' not in fallback.content


def test_recent_preserves_auth_error_without_retry(setup):
    """Retry only search compatibility errors, preserving revocation feedback."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(401)
    before = len(state['requests'])

    response = client.get('/list', params={'view': 'recent'})

    assert response.status_code == 401
    assert 'expired or was revoked' in response.json()['detail']
    assert [req.method for req in state['requests'][before:]] == ['SEARCH']


@pytest.mark.parametrize(('view', 'remote_available', 'expected'), [
    ('shared-with-you', False, {'/Incoming/Renamed': 'directory', '/Old target': 'file'}),
    ('shared-with-you', True, {
        '/Incoming/Renamed': 'directory', '/Old target': 'file',
        '/Cloud/Remote folder': 'directory', '/Cloud/report.txt': 'file',
    }),
    ('shared-by-you', False, {'/Docs/link.txt': 'file', '/Docs/group.txt': 'file'}),
    ('shared-by-link', False, {'/Docs/link.txt': 'file'}),
])
def test_shares_choose_accessible_paths_and_list_only_matching_types(setup, view, remote_available, expected):
    """Normalize share records into usable DAV paths without leaking share tokens."""
    client, state, _ = setup
    connect(client)
    incoming = view == 'shared-with-you'
    local_shares = [
        {'path': '/Docs/link.txt', 'item_type': 'file', 'share_type': 3, 'permissions': 1, 'token': 'private-token'},
        {'path': '/Docs/link.txt', 'item_type': 'file', 'share_type': '3', 'permissions': 1},
        {'path': '/Docs/group.txt', 'item_type': 'file', 'share_type': 1, 'permissions': 1},
        {'path': '/Docs/../outside.txt', 'item_type': 'file', 'share_type': 3, 'permissions': 1},
        {'path': 'https://other.example.test/side.txt', 'item_type': 'file', 'share_type': 3, 'permissions': 1},
        {'path': '/unknown', 'item_type': 'unknown', 'share_type': 3, 'permissions': 1},
    ]
    incoming_shares = [
        {'item_type': 'folder', 'share_type': 0, 'file_target': '/Stale target',
         'path': '/Incoming/Renamed', 'permissions': 1},
        {'item_type': 'folder', 'share_type': 0, 'path': '/Incoming/Denied', 'permissions': 0},
        {'item_type': 'file', 'share_type': 0, 'file_target': '/Old target', 'permissions': 1},
        {'item_type': 'file', 'share_type': 0, 'path': '/Incoming/Pending', 'permissions': 1, 'accepted': 0},
    ]
    remote_shares = [
        {'mountpoint': '/Cloud/Remote folder', 'name': '/Remote name', 'accepted': 1, 'remote_id': '52',
         'type': 'dir', 'mimetype': 'httpd/unix-directory', 'permissions': 1, 'refresh_token': 'private-remote-token'},
        {'mountpoint': '/Cloud/report.txt', 'accepted': 1, 'remote_id': '53', 'type': 'file',
         'mimetype': 'text/plain', 'permissions': 1, 'item_size': 72, 'mtime': 1765456800},
        {'mountpoint': '/Cloud/Pending', 'accepted': 0, 'remote_id': '54', 'type': 'dir', 'permissions': 1},
        {'mountpoint': '/Cloud/../Other', 'accepted': 1, 'remote_id': '55', 'type': 'dir', 'permissions': 1},
        {'mountpoint': '/Incoming/Renamed', 'accepted': 1, 'remote_id': '56', 'type': 'dir', 'permissions': 1},
    ]

    def upstream(req: httpx.Request) -> httpx.Response:
        """Deliver the OCS record set requested by the current view."""
        assert req.method == 'GET'
        assert req.headers['ocs-apirequest'] == 'true'
        assert req.url.params.get('format') == 'json'
        if req.url.path == '/nextcloud/ocs/v2.php/apps/files_sharing/api/v1/remote_shares':
            assert incoming and 'shared_with_me' not in req.url.params
            return ocs(remote_shares) if remote_available else httpx.Response(404)
        assert req.url.path == '/nextcloud/ocs/v2.php/apps/files_sharing/api/v1/shares'
        assert (req.url.params.get('shared_with_me') == 'true') == incoming
        return ocs(incoming_shares if incoming else local_shares)

    state['browse_upstream'] = upstream
    before = len(state['requests'])

    response = client.get('/list', params={'view': view})

    assert response.status_code == 200, response.text
    items = response.json()['items']
    assert len(items) == len(expected)
    assert {item['path']: item['type'] for item in items} == expected
    assert 'private-token' not in response.text
    assert 'private-remote-token' not in response.text
    assert '/Stale target' not in response.text
    endpoints = [req.url.path.rsplit('/', 1)[-1] for req in state['requests'][before:]]
    assert endpoints == (['shares', 'remote_shares'] if incoming else ['shares'])
    if remote_available:
        remote_file = next(item for item in items if item['path'] == '/Cloud/report.txt')
        assert remote_file['size'] == 72
        assert remote_file['modified']


@pytest.mark.parametrize('params', [
    {'view': 'arbitrary'},
    {'view': 'favorites', 'path': '/Somewhere'},
    {'view': 'all', 'tag': '104'},
    {'view': 'tags', 'tag': '<invalid/>'},
    {'view': 'tags', 'tag': '-1'},
    {'view': 'personal', 'path': '/../other'},
])
def test_invalid_view_inputs_never_call_nextcloud(setup, params):
    """Reject invalid views, paths and tag IDs before any upstream request."""
    client, state, _ = setup
    connect(client)
    before = len(state['requests'])
    assert client.get('/list', params=params).status_code in (400, 422)
    assert len(state['requests']) == before


def test_view_cannot_bypass_mailbox_session_or_connection(setup):
    """Scope every sidebar query to the active linked SOGo mailbox."""
    client, state, _ = setup
    connect(client)
    before = len(state['requests'])
    assert client.get('/list', params={'view': 'tags'}, headers={'Cookie': ''}).status_code == 401
    assert client.get('/list', params={'view': 'recent'}, headers=BOB).status_code == 409
    assert len(state['requests']) == before


def test_attachment_size_and_redirect(setup):
    client, state, _ = setup
    connect(client)
    assert client.get('/attachment', params={'path':'/file'}).content == b'x'*7
    state['oversize'] = True
    assert client.get('/attachment', params={'path':'/file'}).status_code == 413
    assert client.get('/download', params={'path':'/file'}).content == b'x'*11
    state['redirect'] = True
    assert client.get('/download', params={'path':'/file'}).status_code == 502
    assert all(r.url.host == 'cloud.example.test' for r in state['requests'])


class FileChunks(httpx.SyncByteStream):
    """Supply a streamed file without generating Content-Length."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Store the chunks and track whether the app closes the stream."""
        self.chunks = chunks
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        """Yield upstream bytes in order."""
        yield from self.chunks

    def close(self) -> None:
        """Record release of the upstream stream."""
        self.closed = True


@pytest.mark.parametrize(('path', 'encoded_path'), [
    ('/Docs/notes & %2e.MD', b'Docs/notes%20%26%20%252e.MD'),
    ('/LICENSE', b'LICENSE'),
    ('/README', b'README'),
])
def test_preview_serves_untrusted_text_as_plain_text(setup, path, encoded_path):
    """Fetch text in the linked DAV root and make markup inert."""
    client, state, _ = setup
    connect(client)
    original = '<svg onload="alert(1)">café</svg>'
    state['browse_upstream'] = lambda req: httpx.Response(
        200, content=original.encode('utf-8-sig'), headers={'Content-Type': 'text/plain'},
    )
    before = len(state['requests'])

    response = client.get('/preview', params={'path': path})

    assert response.status_code == 200, response.text
    assert response.text == original
    assert response.headers['content-type'] == 'text/plain; charset=utf-8'
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert 'sandbox' in response.headers['content-security-policy']
    [request] = state['requests'][before:]
    assert request.method == 'GET'
    assert request.url.raw_path == ROOT.encode() + encoded_path
    assert request.headers['accept-encoding'] == 'identity'


@pytest.mark.parametrize('path', ['/Photos/a+b.png', '/Docs/report (draft).pdf', '/Folder/财务.xlsx'])
def test_preview_uses_nextcloud_generated_raster(setup, path):
    """Use Nextcloud's fixed preview route and current linked credentials."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(
        200, content=PREVIEW_PNG, headers={'Content-Type': 'image/png'},
    )
    before = len(state['requests'])

    response = client.get('/preview', params={'path': path})

    assert response.status_code == 200, response.text
    assert response.content == PREVIEW_PNG
    assert response.headers['content-type'] == 'image/png'
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert 'sandbox' in response.headers['content-security-policy']
    [request] = state['requests'][before:]
    assert request.method == 'GET'
    assert request.url.host == 'cloud.example.test'
    assert request.url.path == NEXTCLOUD_PREVIEW
    assert dict(request.url.params) == {
        'file': path, 'x': '1600', 'y': '1600', 'a': '1',
        'mode': 'fill', 'forceIcon': '0', 'mimeFallback': '0',
    }
    assert request.headers['accept-encoding'] == 'identity'
    assert 'cookie' not in request.headers
    assert 'x-nc-preview' not in request.headers


@pytest.mark.parametrize(('upstream_status', 'expected'), [(400, 415), (404, 415), (401, 401), (403, 403)])
def test_preview_unavailable_does_not_override_access_denials(setup, upstream_status, expected):
    """Report unsupported previews distinctly from Nextcloud access failures."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(upstream_status)

    response = client.get('/preview', params={'path': '/Docs/preview.pdf'})

    assert response.status_code == expected
    assert isinstance(response.json()['detail'], str)


@pytest.mark.parametrize(('media_type', 'payload'), [
    ('image/svg+xml', b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'),
    ('application/pdf', b'%PDF-1.6'),
    ('image/png', b'<html><script>alert(1)</script></html>'),
    ('image/jpeg', PREVIEW_PNG),
])
def test_preview_rejects_non_raster_or_mislabeled_bytes(setup, media_type, payload):
    """Require the declared raster format to match the response bytes."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(
        200, content=payload, headers={'Content-Type': media_type},
    )

    response = client.get('/preview', params={'path': '/Docs/preview.pdf'})

    assert response.status_code == 415
    assert response.headers['content-type'] == 'application/json'
    assert payload not in response.content


@pytest.mark.parametrize('payload', [b'\xffbad UTF-8', b'abc\x00def'])
def test_preview_rejects_binary_data_in_text_files(setup, payload):
    """Do not show binary data as a text preview based only on the file extension."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(200, content=payload)

    response = client.get('/preview', params={'path': '/Docs/report.txt'})

    assert response.status_code == 415
    assert response.headers['content-type'] == 'application/json'


@pytest.mark.parametrize(('path', 'media_type', 'limit'), [
    ('/large.txt', 'text/plain', PREVIEW_TEXT_LIMIT),
    ('/large.pdf', 'image/png', PREVIEW_IMAGE_LIMIT),
])
@pytest.mark.parametrize('length_known', [False, True])
def test_preview_bounds_declared_and_streamed_sizes(setup, path, media_type, limit, length_known):
    """Reject oversized previews even when Nextcloud omits Content-Length."""
    client, state, _ = setup
    connect(client)
    headers = {'Content-Type': media_type}
    if length_known:
        headers['Content-Length'] = str(limit + 1)
    initial = PREVIEW_PNG if media_type == 'image/png' else b''
    stream = FileChunks([initial] + [b'a' * 65536] * (limit // 65536) + [b'b'])
    state['browse_upstream'] = lambda req: httpx.Response(200, headers=headers, stream=stream)

    response = client.get('/preview', params={'path': path})

    assert response.status_code == 413
    assert response.headers['content-type'] == 'application/json'
    assert stream.closed


def test_preview_closes_unexpectedly_encoded_upstream_body(setup):
    """Reject compressed responses before the preview byte cap can be bypassed."""
    client, state, _ = setup
    connect(client)
    stream = FileChunks([b'invalid gzip'])
    state['browse_upstream'] = lambda req: httpx.Response(
        200, headers={'Content-Type': 'image/png', 'Content-Encoding': 'gzip'}, stream=stream,
    )

    response = client.get('/preview', params={'path': '/diagram.pdf'})

    assert response.status_code == 502
    assert stream.closed


@pytest.mark.parametrize('path', ['/report.txt', '/report.pdf'])
def test_preview_does_not_follow_upstream_redirects(setup, path):
    """Never send Nextcloud credentials to a redirect target."""
    client, state, _ = setup
    connect(client)
    state['browse_upstream'] = lambda req: httpx.Response(
        302, headers={'Location': 'https://other.example.test/preview'},
    )
    before = len(state['requests'])

    response = client.get('/preview', params={'path': path})

    assert response.status_code == 502
    [request] = state['requests'][before:]
    assert request.url.host == 'cloud.example.test'


def test_preview_requires_linked_mailbox_and_valid_file_path(setup):
    """Reject anonymous, cross-site, other-mailbox, and unsafe preview requests."""
    client, state, _ = setup
    connect(client)
    before = len(state['requests'])
    params = {'path': '/report.pdf'}

    assert client.get('/preview', params=params, headers={'Cookie': ''}).status_code == 401
    assert client.get('/preview', params=params, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert client.get('/preview', params=params, headers=BOB).status_code == 409
    for path in ('/', '/../report.txt', '/Docs/../report.pdf', '//report.pdf', 'https://other.example.test/preview'):
        assert client.get('/preview', params={'path': path}).status_code == 400
    assert len(state['requests']) == before


@pytest.mark.parametrize(('chunks', 'headers', 'status'), [
    ([b'12345', b'67890'], {}, 200),
    ([b'12345', b'678901'], {}, 413),
    ([b'encoded'], {'content-encoding': 'gzip'}, 502),
])
def test_attachment_validates_stream_before_sending(setup, chunks, headers, status):
    """Enforce the complete attachment limit even when its size is unknown."""
    client, state, _ = setup
    connect(client)
    stream = FileChunks(chunks)
    state['file_response'] = httpx.Response(200, headers=headers, stream=stream)
    response = client.get('/attachment', params={'path': '/file'})
    assert response.status_code == status
    assert stream.closed
    if status == 200:
        assert response.content == b''.join(chunks)
        assert response.headers['content-length'] == '10'


@pytest.mark.parametrize('setup', [100 * 1024 * 1024], indirect=True)
@pytest.mark.parametrize('cancel', [False, True])
def test_attachment_capacity_covers_response_send(setup, cancel):
    """Keep the shared file-buffer permit through send and release it afterward."""
    client, state, _ = setup
    connect(client)

    async def verify():
        """Run attachment requests concurrently against the same app instance."""
        first_sending = asyncio.Event()
        finish_send = asyncio.Event()

        async def hold_first_response(scope, receive, send):
            """Pause the first attachment at the downstream body send."""
            async def gated_send(message):
                """Wait for the test to release this connection."""
                if message['type'] == 'http.response.body' and scope['query_string'].endswith(b'&hold=1'):
                    first_sending.set()
                    await finish_send.wait()
                await send(message)

            await client.app(scope, receive, gated_send)

        async with httpx.AsyncClient(
            base_url=ORIGIN, headers=ALICE, transport=httpx.ASGITransport(app=hold_first_response),
        ) as concurrent_client:
            first = asyncio.create_task(concurrent_client.get('/attachment?path=/file&hold=1'))
            try:
                await asyncio.wait_for(first_sending.wait(), timeout=5)
                before = len(state['requests'])
                busy = await concurrent_client.get('/attachment', params={'path': '/file'})
                assert busy.status_code == 503
                assert busy.headers['cache-control'] == 'no-store'
                preview_busy = await concurrent_client.get('/preview', params={'path': '/file.txt'})
                assert preview_busy.status_code == 503
                assert preview_busy.headers['cache-control'] == 'no-store'
                assert len(state['requests']) == before
                assert (await concurrent_client.get('/status')).status_code == 200
                assert (await concurrent_client.get('/download', params={'path': '/file'})).content == b'x' * 7
            finally:
                if cancel:
                    first.cancel()
                finish_send.set()
                if cancel:
                    with pytest.raises(asyncio.CancelledError):
                        await first
                else:
                    assert (await first).content == b'x' * 7
            assert (await concurrent_client.get('/attachment', params={'path': '/file'})).content == b'x' * 7
            assert (await concurrent_client.get('/preview', params={'path': '/file.txt'})).content == b'x' * 7

    asyncio.run(verify())


def test_independent_nextcloud_usernames(setup):
    client, state, _ = setup
    connect(client)
    state['uid'] = 'another-cloud-account'
    assert client.post('/connect', headers=BOB).status_code == 200
    assert client.post('/connect/poll', headers=BOB).status_code == 200
    assert client.get('/status', headers=BOB).json()['account'] == 'another-cloud-account'
    assert client.get('/status').json()['account'] == 'alice'


def test_unlink_when_nextcloud_cannot_revoke(setup):
    client, state, _ = setup
    connect(client)
    state['revoke_code'] = 403
    assert client.post('/disconnect').json()['revokedInNextcloud'] is False
    assert not client.get('/status').json()['connected']


@pytest.mark.parametrize('status, location, expected', [
    (200, '', 401),
    (302, '/SOGo/so/', 401),
    (302, 'https://other.example.test/SOGo/so/mailbox@one.test', 401),
    (302, '/SOGo/so/mailbox@one.test/Mail', 401),
    (302, '/SOGo/so/mailbox%2Fmore@one.test', 401),
    (302, '/SOGo/so/mailbox@one.test?target=x', 401),
    (302, 'https://mail.example.test/SOGo/so/mailbox@one.test', 200),
    (503, '', 503),
])
def test_session_redirect_contract(setup, status, location, expected):
    client, state, _ = setup
    state['sogo_override'] = lambda: httpx.Response(status, headers={'Location': location})
    assert client.get('/status').status_code == expected
    assert not state['requests']


def test_configured_sogo_listener_preserves_public_origin(setup, monkeypatch):
    """Use the configured HTTPS listener and accept only public or relative redirects."""
    _, _, config = setup
    internal_origin = 'https://sogo.example.test:8443'
    mailbox_path = '/SOGo/so/mailbox@one.test'
    redirects = iter([ORIGIN + mailbox_path, mailbox_path, internal_origin + mailbox_path])
    for key, value in config.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv('SOGO_INTERNAL_ORIGIN', internal_origin + '/')

    def sogo(request: httpx.Request) -> httpx.Response:
        """Verify the probe URL and browser-facing headers before returning a redirect."""
        assert request.method == 'GET'
        assert str(request.url) == internal_origin + '/SOGo/so/'
        assert request.headers['host'] == 'mail.example.test'
        assert request.headers['x-webobjects-server-url'] == ORIGIN
        assert request.headers['x-webobjects-server-name'] == 'mail.example.test'
        assert request.headers['x-webobjects-server-port'] == '443'
        assert request.headers['cookie'] == ALICE['Cookie']
        return httpx.Response(302, headers={'location': next(redirects)})

    app = create_app(sogo_transport=httpx.MockTransport(sogo))
    headers = {'Cookie': 'unrelated=value; ' + ALICE['Cookie']}
    with TestClient(app) as client:
        for expected in (200, 200, 401):
            assert client.get('/status', headers=headers).status_code == expected


@pytest.mark.parametrize('origin', [
    'http://127.0.0.1:20001',
    'http://[::1]:20000',
    'https://sogo.example.test',
    'https://[2001:db8::1]:8443',
])
def test_sogo_internal_origin_accepts_https_and_loopback(origin):
    """Allow HTTPS and literal loopback HTTP with an optional root slash."""
    assert validate_internal_origin(origin) == origin
    assert validate_internal_origin(origin + '/') == origin


@pytest.mark.parametrize('origin', [
    None,
    '',
    'sogo.example.test',
    'ftp://sogo.example.test',
    'http://sogo.example.test',
    'http://localhost:20000',
    'http://192.0.2.1:20000',
    'http://[::]:20000',
    'https://sogo.example.test:0',
    'https://sogo.example.test:65536',
    'https://sogo.example.test:',
    'https://sogo..example.test',
    'https://operator:password@sogo.example.test',
    'https://sogo.example.test/SOGo',
    'https://sogo.example.test/?',
    'https://sogo.example.test/#',
    'https://sogo.example.test\n',
])
def test_invalid_sogo_internal_origin_fails_app_creation(origin):
    """Reject unsafe or malformed listener settings before serving requests."""
    with pytest.raises(ValueError, match='SOGO_INTERNAL_ORIGIN'):
        create_app(dict(NEXTCLOUD_URL=NC, PUBLIC_ORIGIN=ORIGIN, SOGO_INTERNAL_ORIGIN=origin))


def test_session_cookie_is_single_and_opaque(setup):
    client, _, _ = setup
    assert client.get('/status', headers={'Cookie': '0xHIGHFLYxSOGo=wrong'}).status_code == 401
    assert client.get('/status', headers={
        'Cookie': '0xHIGHFLYxSOGo=alice-session; 0xHIGHFLYxSOGo=bob-session',
    }).status_code == 401
    assert client.get('/status', headers={
        'Cookie': 'unrelated=value; 0xHIGHFLYxSOGo=alice-session',
        'Authorization': 'Basic ignored',
    }).status_code == 200


def test_reject_external_poll(setup):
    client, state, _ = setup
    state['bad_poll'] = True
    assert client.post('/connect').status_code == 502
    assert len(state['requests']) == 1


def test_pending_poll_and_user_binding(setup):
    client, state, _ = setup
    assert client.post('/connect').status_code == 200
    assert client.post('/connect/poll', headers=BOB).status_code == 410
    assert client.post('/connect/poll', headers=ALICE_OTHER).status_code == 410
    assert client.post('/connect/cancel', headers=ALICE_OTHER).status_code == 200
    state['poll_status'] = 404
    assert client.post('/connect/poll').json() == {'connected':False}
    assert not client.get('/status').json()['connected']


def test_share_policy_error(setup):
    client, state, _ = setup
    connect(client)
    state['share_code'] = 403
    assert client.post('/share',json={'path':'/file'}).status_code == 403
    assert client.post('/share',json={'path':'/file','days':0}).status_code == 422


@pytest.mark.parametrize(('share_url', 'delete_code', 'message'), [
    ('https://other.example.test/s/share', 200, 'The new share was revoked.'),
    (NC + '/s/', 200, 'The new share was revoked.'),
    ('https://[broken/s/share', 200, 'The new share was revoked.'),
    ('https://other.example.test/s/share', 403, 'Check sharing settings in Nextcloud before retrying.'),
])
def test_share_rolls_back_unusable_link(setup, share_url, delete_code, message):
    """Only revoke the share identified by a successful creation response."""
    client, state, _ = setup
    connect(client)
    state['share_response'] = ocs({'id': 123, 'url': share_url})
    state['share_delete_code'] = delete_code
    response = client.post('/share', json={'path': '/file'})
    assert response.status_code == 502
    assert message in response.json()['detail']
    create, delete = state['requests'][-2:]
    assert create.method == 'POST'
    assert delete.method == 'DELETE'
    assert delete.url.path == create.url.path + '/123'
    assert delete.headers['authorization'] == create.headers['authorization']


@pytest.mark.parametrize('outcome', [
    'timeout', 'gateway', 'invalid-json', 'missing-status', 'ocs-failure', 'invalid-data', 'invalid-id',
])
def test_share_warns_when_creation_is_uncertain(setup, outcome):
    """Report uncertainty without retrying creation or deleting an unidentified share."""
    client, state, _ = setup
    connect(client)
    if outcome == 'timeout':
        state['share_timeout'] = True
    else:
        state['share_response'] = {
            'gateway': httpx.Response(502),
            'invalid-json': httpx.Response(200, text='invalid JSON'),
            'missing-status': httpx.Response(200, json={'ocs': {'meta': {}}}),
            'ocs-failure': ocs([], 500),
            'invalid-data': ocs([]),
            'invalid-id': ocs({'id': '123/456', 'url': 'https://other.example.test/s/share'}),
        }[outcome]
    before = len(state['requests'])
    response = client.post('/share', json={'path': '/file'})
    assert response.status_code == 502
    assert 'Nextcloud may have created the link.' in response.json()['detail']
    assert [request.method for request in state['requests'][before:]] == ['POST']


def test_xml_entity_rejected():
    with pytest.raises(HTTPException):
        parse_listing(b'<!DOCTYPE x [<!ENTITY x "a">]><x>&x;</x>', '/', NC+'/remote.php/dav/files/alice/')


def test_non_folder_listing_rejected():
    with pytest.raises(HTTPException) as exc:
        parse_listing(listing(xml_entry(ROOT+'file')), '/file', NC+'/remote.php/dav/files/alice/')
    assert exc.value.status_code == 404


def test_dav_search_results_deduplicate_without_reordering():
    """Keep the first successful result for a path returned more than once."""
    xml = listing(
        xml_entry(ROOT + 'Parent/denied.txt', status='403 Forbidden'),
        xml_entry(ROOT + 'Parent/Z.txt', size='19'),
        xml_entry(ROOT + 'Parent/A.txt', size='14'),
        xml_entry('https://cloud.example.test' + ROOT + 'Parent/Z.txt', size='999'),
    )
    results = parse_search_results(xml, NC + '/remote.php/dav/files/alice/')
    assert [(item['path'], item['size']) for item in results] == [
        ('/Parent/Z.txt', 19), ('/Parent/A.txt', 14),
    ]


@pytest.mark.parametrize('bad_id', [False, '104', -1, 0, 10**19])
def test_filter_report_validates_tag_id_at_helper_boundary(bad_id):
    """Validate tag identifiers before any value is included in XML."""
    with pytest.raises(HTTPException) as failure:
        filter_report(bad_id)
    assert failure.value.status_code == 400
