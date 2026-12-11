"""Verify the disposable preview fixture and its production bridge integration."""

from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import app as files_app
from backend.store import Credential
from dev import mock_nextcloud

DAV_FILES = '/remote.php/dav/files/demo/'
DAV_TEAM_FOLDERS = '/remote.php/dav/groupfolders/demo/'
DAV_TAGS = '/remote.php/dav/systemtags/'
PREVIEW_ENDPOINT = '/index.php/core/preview.png'
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
DEMO_MAILBOX = 'alex@one.test'


@pytest.fixture
def cloud() -> Iterator[httpx.Client]:
    """Provide an authenticated mock Nextcloud client with no real network transport."""
    transport = httpx.MockTransport(mock_nextcloud.mock_request)
    auth = (mock_nextcloud.CLOUD_UID, mock_nextcloud.CLOUD_PASSWORD)
    with httpx.Client(base_url=mock_nextcloud.CLOUD_ORIGIN, auth=auth, transport=transport) as client:
        yield client


def test_mock_upstream_requires_demo_auth_and_uses_the_fixture_host(cloud: httpx.Client) -> None:
    """Reject alternate hosts and credentials without forwarding to an external service."""
    assert cloud.request('PROPFIND', DAV_FILES, auth=None).status_code == 401
    assert cloud.request('PROPFIND', DAV_FILES, auth=('demo', 'wrong')).status_code == 401
    foreign = cloud.get('https://outside.example' + DAV_FILES + 'Read%20me.txt')
    assert foreign.status_code >= 400
    assert 'location' not in foreign.headers
    assert cloud.get('/not-a-nextcloud-endpoint').status_code == 404


@pytest.mark.parametrize(('folder', 'expected'), [
    ('/', {'/Documents', '/Team space', '/Read me.txt', '/Project photo.png'}),
    ('/Documents', {'/Documents/Meeting notes.txt', '/Documents/Project brief.pdf'}),
    ('/Team space', {'/Team space/Team checklist.txt'}),
])
def test_mock_dav_lists_navigable_sample_folders(cloud: httpx.Client, folder: str, expected: set[str]) -> None:
    """Return DAV entries that the bridge resolves into the documented sample paths."""
    collection = DAV_FILES if folder == '/' else f'{DAV_FILES}{folder.strip("/")}/'
    response = cloud.request(
        'PROPFIND', collection, headers={'Depth': '1'}, content=files_app.FILE_PROPFIND,
    )
    assert response.status_code == 207
    items = files_app.parse_listing(response.content, folder, mock_nextcloud.CLOUD_ORIGIN + DAV_FILES)
    assert expected <= {item['path'] for item in items}


@pytest.mark.parametrize(('path', 'media_type', 'signature'), [
    ('Project photo.png', 'image/png', PNG_SIGNATURE),
    ('Documents/Project brief.pdf', 'application/pdf', b'%PDF-'),
])
def test_mock_serves_originals_and_raster_previews(
    cloud: httpx.Client, path: str, media_type: str, signature: bytes,
) -> None:
    """Return original attachment bytes and browser-compatible image previews."""
    original = cloud.get(DAV_FILES + path)
    preview = cloud.get(PREVIEW_ENDPOINT, params={'file': '/' + path})
    assert original.status_code == 200
    assert original.headers['content-type'].partition(';')[0] == media_type
    assert original.content.startswith(signature)
    assert preview.status_code == 200
    assert preview.headers['content-type'] == 'image/png'
    assert preview.content.startswith(PNG_SIGNATURE)
    assert preview.content[12:16] == b'IHDR'
    assert cloud.get(PREVIEW_ENDPOINT, params={'file': '/missing.pdf'}).status_code == 404


def test_mock_populates_team_tags_and_recent_views(cloud: httpx.Client) -> None:
    """Supply usable data for the additional Files sidebar views."""
    team_response = cloud.request('PROPFIND', DAV_TEAM_FOLDERS, headers={'Depth': '1'})
    mounts = files_app.parse_team_folders(team_response.content, mock_nextcloud.CLOUD_ORIGIN + DAV_TEAM_FOLDERS)
    assert '/Team space' in {mount['path'] for mount in mounts}

    tags_response = cloud.request('PROPFIND', DAV_TAGS, headers={'Depth': '1'})
    tags = files_app.parse_tags(tags_response.content, mock_nextcloud.CLOUD_ORIGIN + DAV_TAGS)
    assert tags

    root = mock_nextcloud.CLOUD_ORIGIN + DAV_FILES
    tag_response = cloud.request('REPORT', DAV_FILES, content=files_app.filter_report(int(tags[0]['id'])))
    assert files_app.parse_search_results(tag_response.content, root)
    favorites = cloud.request('REPORT', DAV_FILES, content=files_app.filter_report())
    assert files_app.parse_search_results(favorites.content, root)
    recent = cloud.request(
        'SEARCH', '/remote.php/dav/',
        content=files_app.recent_search(mock_nextcloud.CLOUD_UID, 0, use_upload_time=True),
    )
    assert files_app.parse_search_results(recent.content, root)


def test_local_factory_routes_through_the_real_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seed the development account and use the standard listing and preview handlers."""
    accounts: dict[str, Credential] = {}

    class MemoryStore:
        """Share seeded state with the production app without requiring test MariaDB."""

        def __init__(self, _dsn: str, _key: str) -> None:
            """Use the account storage shared by this test."""
            self.accounts = accounts

        def initialize(self) -> None:
            """Keep the one-time seeded state across store instances."""

        def get(self, owner: str) -> Credential | None:
            """Return the credential bound to the fixture mailbox."""
            return self.accounts.get(owner)

        def put(self, owner: str, credential: Credential) -> bool:
            """Store the fixture credential once."""
            if owner in self.accounts:
                return False
            self.accounts[owner] = credential
            return True

    def authenticated_mailbox(*_args: object, **_kwargs: object) -> tuple[str, bytes]:
        """Provide the mailbox identity normally obtained from the native SOGo listener."""
        return DEMO_MAILBOX, b'demo-session-key'

    monkeypatch.setattr(mock_nextcloud, 'AccountStore', MemoryStore)
    monkeypatch.setattr(files_app, 'AccountStore', MemoryStore)
    monkeypatch.setattr(files_app, 'active_mailbox', authenticated_mailbox)
    with TestClient(mock_nextcloud.create_preview_app()) as client:
        status = client.get('/status')
        assert status.status_code == 200
        assert status.json()['account'] == mock_nextcloud.CLOUD_UID
        listing = client.get('/list', params={'path': '/Documents'})
        assert listing.status_code == 200
        assert 'Meeting notes.txt' in {item['name'] for item in listing.json()['items']}

        notes_path = '/Documents/Meeting notes.txt'
        text = client.get('/preview', params={'path': notes_path})
        attachment = client.get('/attachment', params={'path': notes_path})
        assert text.status_code == attachment.status_code == 200
        assert text.headers['content-type'].startswith('text/plain')
        assert text.content == attachment.content
        assert 'filename*=' in attachment.headers['content-disposition']

        image = client.get('/preview', params={'path': '/Documents/Project brief.pdf'})
        assert image.status_code == 200
        assert image.headers['content-type'] == 'image/png'
        assert image.content.startswith(PNG_SIGNATURE)

        incoming = client.get('/list', params={'view': 'shared-with-you'})
        assert incoming.status_code == 200
        assert '/Team space/Team checklist.txt' in {item['path'] for item in incoming.json()['items']}
        share = client.post('/share', json={'path': notes_path}, headers={
            'Origin': 'https://127.0.0.1:8784', 'X-SOGo-Files': '1',
        })
        assert share.status_code == 200
        assert share.json()['url'].startswith(mock_nextcloud.CLOUD_ORIGIN + '/s/')
    assert accounts[DEMO_MAILBOX].uid == mock_nextcloud.CLOUD_UID
