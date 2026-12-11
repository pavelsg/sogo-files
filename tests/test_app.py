import os
from urllib.parse import parse_qs
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from cryptography.fernet import Fernet
from backend.app import create_app, parse_listing
from backend.store import AccountStore

DSN = os.getenv('SOGO_FILES_TEST_MYSQL_DSN')
ALICE = {'Cookie': '0xHIGHFLYxSOGo=alice-session'}
ALICE_OTHER = {'Cookie': '0xHIGHFLYxSOGo=other-alice-session'}
BOB = {'Cookie': '0xHIGHFLYxSOGo=bob-session'}
ORIGIN_HEADERS = {'Origin': 'https://mail.example.test', 'X-Sogo-Files': '1'}


NC = 'https://cloud.example.test/nextcloud'
ORIGIN = 'https://mail.example.test'
ROOT = '/nextcloud/remote.php/dav/files/alice/'


def xml_entry(path, directory=False, size='7', status='200 OK'):
    from xml.sax.saxutils import escape
    return f'''<d:response><d:href>{escape(path)}</d:href><d:propstat><d:prop>
    <d:resourcetype>{'<d:collection/>' if directory else ''}</d:resourcetype>
    <d:getcontentlength>{size}</d:getcontentlength><d:getlastmodified>Thu, 10 Dec 2026 10:00:00 GMT</d:getlastmodified>
    </d:prop><d:status>HTTP/1.1 {status}</d:status></d:propstat></d:response>'''


def listing(*entries):
    return ('<d:multistatus xmlns:d="DAV:">' + ''.join(entries) + '</d:multistatus>').encode()


def ocs(data, code=200):
    return httpx.Response(200, json={'ocs': {'meta': {'statuscode': code}, 'data': data}})


@pytest.fixture
def setup(monkeypatch):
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
        if req.method == 'PROPFIND':
            assert req.headers['depth'] == '1'
            return httpx.Response(207, content=listing(xml_entry(ROOT, True), xml_entry(ROOT + 'Docs/', True), xml_entry(ROOT + 'file%20%26%20%252e%25.txt'), xml_entry(ROOT+'Docs/nested.txt'), xml_entry(ROOT+'denied.txt', status='403 Forbidden'), xml_entry(ROOT+'bad%2Fname.txt')))
        if req.method == 'GET':
            if state['redirect']:
                return httpx.Response(302, headers={'location':'https://evil.example/steal'})
            return httpx.Response(200, content=b'x' * (11 if state['oversize'] else 7), headers={'content-type':'text/html'})
        if path.endswith('/shares'):
            fields = parse_qs(req.content.decode())
            assert fields['shareType'] == ['3'] and fields['permissions'] == ['1'] and 'expireDate' in fields
            assert req.headers['ocs-apirequest'] == 'true'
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
                  CREDENTIAL_KEY=Fernet.generate_key().decode(), ATTACHMENT_MAX_BYTES='10')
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


def test_xml_entity_rejected():
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        parse_listing(b'<!DOCTYPE x [<!ENTITY x "a">]><x>&x;</x>', '/', NC+'/remote.php/dav/files/alice/')


def test_non_folder_listing_rejected():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        parse_listing(listing(xml_entry(ROOT+'file')), '/file', NC+'/remote.php/dav/files/alice/')
    assert exc.value.status_code == 404
