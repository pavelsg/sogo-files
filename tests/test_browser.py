"""Run Chromium integration tests with an offline SOGo host fixture."""
from base64 import b64decode
from pathlib import Path
import json
import os
import re
import shutil
from urllib.parse import urlsplit, parse_qs
import pytest

playwright = pytest.importorskip('playwright.sync_api')
CHROMIUM = os.getenv('CHROMIUM_PATH') or shutil.which('chromium')
pytestmark = pytest.mark.skipif(not CHROMIUM or os.getenv('RUN_BROWSER_TESTS') != '1', reason='Opt in with RUN_BROWSER_TESTS=1 and a local Chromium executable')
FRONT = Path(__file__).resolve().parents[1] / 'frontend'
BASE = 'http://localhost:8765'
HTML = '''<!doctype html><html><head><meta charset="utf-8"><title>SOGo fixture</title>
<style>
.fixture-toolbar { display: block; height: 64px; }
.fixture-toolbar-tall { height: 128px; }
.ng-hide { display: none; }
.sg-toolbar-group-last { height: 64px; }
.sg-toolbar-group-last a.md-icon-button { color: rgb(240, 244, 244); }
.sg-toolbar-group-last a.md-icon-button[disabled] { color: rgb(96, 116, 117); pointer-events: none; }
md-sidenav.md-sidenav-left > md-toolbar { background-color: rgb(70, 127, 134); color: rgb(240, 244, 244); }
md-sidenav.md-sidenav-left > md-content { background-color: rgb(215, 218, 223); color: rgb(35, 40, 46); }
md-sidenav.md-sidenav-left md-list-item.sg-selected { background-color: rgb(249, 251, 253); }
md-dialog-actions .md-button { background-color: transparent; }
md-dialog-actions .md-button:not([disabled]):hover { background-color: rgba(158, 158, 158, 0.2); }
md-dialog-actions .md-button.md-icon-button:not([disabled]):hover { background-color: transparent; }
</style></head><body>
<md-toolbar class="fixture-toolbar"><div class="sg-toolbar-group-last">
<a href="/Mail" class="md-icon-button" aria-label="Mail" disabled="disabled" tabindex="-1"><md-icon>email</md-icon></a>
</div></md-toolbar>
<md-sidenav class="md-sidenav-left"><md-toolbar><div class="sg-md-title">Alice</div>
<div class="md-caption">alice@sogo.test</div>
<a href="/Preferences" class="md-icon-button" aria-label="Preferences"><md-icon>settings</md-icon></a></md-toolbar>
<md-content><md-list-item class="sg-selected">Inbox</md-list-item></md-content></md-sidenav>
<main>Mail fixture</main><md-dialog id="mailEditor" style="display:none;width:900px;height:650px;position:relative;">
<div class="sg-mail-editor-attachments"><label for="fileInput"><md-icon style="color:rgb(106, 113, 121)">attach_file</md-icon></label><input type="file" id="fileInput" nv-file-select="nv-file-select" uploader="editor.uploader" multiple></div>
<div id="attached"></div></md-dialog>
<script src="/fixture.js"></script><script src="/static/files.js"></script></body></html>'''
FIXTURE = '''const draft = document.querySelector('#mailEditor');
function recordAttachment(file) {
  const entry = document.createElement('div');
  entry.textContent = file.name + ':' + file.size;
  document.querySelector('#attached').append(entry);
}
draft.querySelector('#fileInput').addEventListener('change', e => {
  recordAttachment(e.target.files[0]);
  // SOGo's uploader replaces the multiple-file input after a native selection.
  if (e.target.multiple) e.target.replaceWith(e.target.cloneNode());
});
draft.addEventListener('drop', e => {
  if (draft.matches('[nv-file-drop][uploader]')) recordAttachment(e.dataTransfer.files[0]);
});'''
PREFERENCES_TEMPLATE = '''
<script type="text/ng-template" id="preferences.html">
  <div id="left-sidenav"><md-content><md-list>
    <md-list-item ui-sref="preferences.general">General</md-list-item>
  </md-list></md-content></div>
  <md-content ui-view="module"></md-content>
</script>
<div id="fixture-preferences"></div>
<script src="/preferences-fixture.js"></script>
'''
PREFERENCES_FIXTURE = '''
window.UserPreferencesPath = '/Preferences';
const states = new Map([['preferences.general', {url: '/general'}]]);
const directives = new Map();
const stateProvider = {
  state(name, definition) {
    states.set(name, definition);
    return this;
  }
};
window.angular = {
  module(name) {
    if (name !== 'SOGo.PreferencesUI') throw new Error('Unexpected Preferences module');
    return {
      config([dependency, configure]) {
        if (dependency !== '$stateProvider') throw new Error('Unexpected Preferences config dependency');
        configure(stateProvider);
        return this;
      },
      directive(name, factory) {
        directives.set(name, factory);
        return this;
      }
    };
  }
};
document.addEventListener('DOMContentLoaded', () => {
  const host = document.querySelector('#fixture-preferences');
  host.innerHTML = document.getElementById('preferences.html').textContent;
  const outlet = host.querySelector('[ui-view="module"]');
  let destroy;
  function renderModule() {
    destroy?.();
    destroy = null;
    const path = location.hash.replace(/^#!?/, '');
    const state = [...states.values()].find(candidate => candidate.url === path);
    outlet.innerHTML = state?.views?.module?.template || '';
    const element = outlet.querySelector('md-content[sf-nextcloud-preferences]');
    if (!element) return;
    const scope = {$on(event, listener) {
      if (event === '$destroy') destroy = listener;
    }};
    directives.get('sfNextcloudPreferences')().link(scope, [element]);
  }
  host.addEventListener('click', event => {
    const link = event.target.closest('[ui-sref]');
    const state = states.get(link?.getAttribute('ui-sref'));
    if (state) {
      event.preventDefault();
      location.hash = state.url;
    }
  });
  window.addEventListener('hashchange', renderModule);
  renderModule();
});
'''
CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'"
THUMBNAIL_PNG = b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAYAAAD0In+KAAAADklEQVR4nGP4z8DwHwQBEPgD/U6VwW8AAAAASUVORK5CYII='
)


def fulfill_host(route: 'playwright.Route', path: str) -> bool:
    """Serve the host fixture and production frontend assets without a network server.

    Args:
        route: Intercepted browser request.
        path: URL path of the request.

    Returns:
        Whether the request was handled by the host fixture.
    """
    if path in ('/', '/Mail', '/Preferences'):
        document = HTML
        if path == '/Preferences':
            document = document.replace('class="fixture-toolbar"', 'class="fixture-toolbar fixture-toolbar-tall"')
            document = document.replace(' disabled="disabled" tabindex="-1"', '')
            document = document.replace('href="/Preferences" class="md-icon-button"',
                                        'href="/Preferences" class="md-icon-button ng-hide"')
            document = document.replace('<script src="/static/files.js"></script>',
                                        PREFERENCES_TEMPLATE + '<script src="/static/files.js"></script>')
        route.fulfill(body=document, content_type='text/html', headers={'Content-Security-Policy': CSP})
    elif path == '/fixture.js':
        route.fulfill(body=FIXTURE, content_type='application/javascript')
    elif path == '/preferences-fixture.js':
        route.fulfill(body=PREFERENCES_FIXTURE, content_type='application/javascript')
    elif path in ('/static/files.js', '/static/files.css'):
        asset = FRONT / path.split('/')[-1]
        content_type = 'text/css' if asset.suffix == '.css' else 'application/javascript'
        route.fulfill(body=asset.read_text(), content_type=content_type)
    else:
        return False
    return True


@pytest.mark.parametrize('share_failure', ['connection-reset', 'gateway-html'])
def test_browser_workflow(share_failure: str):
    """Verify an uncertain share result, a successful share, and the draft handoff."""
    state = {'share': None, 'path': None}
    errors = []
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1200, 'height': 850})
        page.on('pageerror', lambda e: errors.append(str(e)))
        def route(r):
            """Respond to browser calls for download, sharing and attachments."""
            u = urlsplit(r.request.url)
            if fulfill_host(r, u.path):
                return
            ep = u.path.removeprefix('/SOGo/files-api')
            path = parse_qs(u.query).get('path', ['/'])[0]
            if ep == '/status':
                data = {'connected': True, 'account': 'alice', 'attachmentMaxBytes': 1024}
            elif ep == '/list':
                state['path'] = path
                data = {'path':path,'items':([{'name':'Documents','path':'/Documents','type':'directory','size':None,'modified':None}] if path=='/' else [{'name':'hello & world.txt','path':'/Documents/hello & world.txt','type':'file','size':7,'modified':'Thu, 10 Dec 2026 10:00:00 GMT'}])}
            elif ep == '/share':
                state['share'] = json.loads(r.request.post_data)
                data = {'url':'https://cloud.example.test/s/share','id':'123'}
            elif ep in ('/attachment','/download'):
                return r.fulfill(body=b'example', content_type='application/octet-stream', headers={'Content-Disposition': 'attachment; filename="hello.txt"'})
            else:
                return r.fulfill(status=404, body='Not found')
            return r.fulfill(body=json.dumps(data), content_type='application/json')
        page.route(BASE+'/**', route)
        page.goto(BASE+'/')
        page.get_by_role('button',name='Files',exact=True).click()
        page.get_by_role('button', name='Documents', exact=True).click(timeout=10000)
        page.get_by_text('hello & world.txt', exact=True).wait_for()
        assert state['path'] == '/Documents'
        more = page.get_by_role('button', name='More actions for hello & world.txt')
        actions = page.get_by_role('menu', name='Actions for hello & world.txt')
        more.click()
        with page.expect_download() as downloaded:
            actions.get_by_role('menuitem', name='Download').click()
        assert downloaded.value.suggested_filename
        playwright.expect(actions).to_be_hidden()
        more.click()
        actions.get_by_role('menuitem', name='Share link').click()
        dialog = page.get_by_role('dialog', name='Share link', exact=True)
        playwright.expect(dialog.get_by_label('Expires in days')).to_be_focused()
        def fail_share_once(route):
            """Simulate a lost confirmation after the browser submits a share."""
            if share_failure == 'connection-reset':
                route.abort('connectionreset')
            else:
                route.fulfill(status=502, content_type='text/html', body='<h1>Bad Gateway</h1>')

        page.route(BASE + '/SOGo/files-api/share', fail_share_once, times=1)
        dialog.get_by_role('button', name='Create link', exact=True).click()
        playwright.expect(dialog.get_by_role('status')).to_have_text(
            'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.'
        )
        dialog.get_by_role('button', name='Create link', exact=True).click()
        playwright.expect(dialog.get_by_label('Share URL')).to_have_value('https://cloud.example.test/s/share')
        playwright.expect(dialog.get_by_role('button', name='Copy link')).to_be_visible()
        assert state['share']['days'] == 7
        dialog.get_by_role('button', name='Done').click()
        playwright.expect(dialog).to_be_hidden()
        playwright.expect(more).to_be_focused()
        page.get_by_role('navigation', name='File path').get_by_role('button', name='All files').click()
        playwright.expect(page.get_by_role('button', name='Documents', exact=True)).to_have_count(1)
        page.get_by_role('button', name='Files', exact=True).click()
        page.locator('#mailEditor').evaluate("el => el.style.display='block'")
        page.get_by_role('button',name='Attach from Files').click()
        picker = page.get_by_role('dialog', name='Attach from Nextcloud')
        playwright.expect(picker).to_be_visible()
        playwright.expect(picker.get_by_role('navigation', name='Files views')).to_have_count(0)
        page.get_by_role('button', name='Documents', exact=True).click()
        picker.get_by_role('button', name='More actions for hello & world.txt').click()
        picker.get_by_role('menuitem', name='Attach', exact=True).click()
        playwright.expect(page.locator('#attached')).to_have_text('hello & world.txt:7')
        assert page.locator('.sf-picker').count() == 0
        assert not errors, errors
        browser.close()


def listing_item(path: str, *, directory: bool = False) -> dict:
    """Build a Files list entry for a canonical path in the browser fixture.

    Args:
        path: Absolute path visible to the connected Nextcloud user.
        directory: Whether the entry can be opened as a folder.

    Returns:
        An entry in the bridge response format.
    """
    return {
        'name': path.rsplit('/', 1)[-1],
        'path': path,
        'type': 'directory' if directory else 'file',
        'size': None if directory else 7,
        'modified': None,
        'permissions': 'RG',
    }


@pytest.fixture
def sidebar_page():
    """Yield the browser page and observed Files API queries with a connected account."""
    queries = []
    errors = []
    listings = {
        (None, '/'): [listing_item('/Documents', directory=True), listing_item('/root.txt')],
        (None, '/Documents'): [
            listing_item('/Documents/Archive', directory=True),
            listing_item('/Documents/photo & layout.png'),
            listing_item('/Documents/brief.pdf'),
            listing_item('/Documents/notes.txt'),
        ],
        (None, '/Documents/Archive'): [listing_item('/Documents/Archive/old.txt')],
        (None, '/Team Space'): [listing_item('/Team Space/team-notes.txt')],
        ('personal', '/'): [listing_item('/Documents', directory=True)],
        ('personal', '/Documents'): [listing_item('/Documents/personal.txt')],
        ('recent', '/'): [listing_item('/Documents/recent.txt')],
        ('favorites', '/'): [listing_item('/Documents/favorite.txt')],
        ('shared-with-you', '/'): [listing_item('/received.txt')],
        ('shared-by-you', '/'): [listing_item('/sent.txt')],
        ('shared-by-link', '/'): [listing_item('/public.txt')],
        ('team-folders', '/'): [listing_item('/Team Space', directory=True)],
    }

    def route_request(route: 'playwright.Route') -> None:
        """Serve the requested view and record each listing to verify navigation."""
        request = urlsplit(route.request.url)
        if fulfill_host(route, request.path):
            return
        if request.path == '/SOGo/files-api/status':
            route.fulfill(json={'connected': True, 'account': 'alice', 'attachmentMaxBytes': 1024,
                                'uploadMaxBytes': 100})
            return
        if request.path != '/SOGo/files-api/list':
            route.fulfill(status=404, json={'detail': 'Unknown endpoint'})
            return
        query = parse_qs(request.query)
        path = query.get('path', ['/'])[0]
        view = query.get('view', [None])[0]
        tag = query.get('tag', [None])[0]
        queries.append((view, path, tag))
        if view == 'tags' and tag is None:
            route.fulfill(json={'path': '/', 'items': [], 'tags': [{'id': 42, 'name': 'Customer work'}]})
        elif view == 'tags' and tag == '42':
            route.fulfill(json={'path': '/', 'items': [listing_item('/Documents/tagged.txt')]})
        elif (view, path) in listings:
            route.fulfill(json={'path': path, 'items': listings[(view, path)]})
        else:
            route.fulfill(status=404, json={'detail': 'Unexpected view or path'})

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM, args=['--no-sandbox'])
        try:
            page = browser.new_page(viewport={'width': 1200, 'height': 850})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route(BASE + '/**', route_request)
            yield page, queries
            assert not errors, errors
        finally:
            browser.close()


def test_nextcloud_account_is_managed_in_sogo_preferences(sidebar_page):
    """Follow the native settings link, cancel or complete grants, and disconnect the account."""
    page, queries = sidebar_page
    connected = False
    authorized = False
    actions = []

    def account_route(route: 'playwright.Route') -> None:
        """Serve the account state and simulate one cancelled and one received grant."""
        nonlocal connected
        endpoint = urlsplit(route.request.url).path.removeprefix('/SOGo/files-api')
        if endpoint == '/status':
            route.fulfill(json={'connected': connected, 'account': 'alice' if connected else None,
                                'attachmentMaxBytes': 1024})
            return
        if endpoint not in ('/connect', '/connect/cancel', '/connect/poll', '/disconnect'):
            route.fallback()
            return
        assert route.request.method == 'POST'
        actions.append(endpoint)
        if endpoint == '/connect':
            data = {'loginUrl': 'https://cloud.example.test/login/v2/flow/123', 'expiresIn': 30}
        elif endpoint == '/connect/cancel':
            data = {'cancelled': True}
        elif endpoint == '/connect/poll':
            connected = authorized
            data = {'connected': connected}
        else:
            connected = False
            data = {'connected': False, 'revokedInNextcloud': False}
        route.fulfill(json=data)

    page.route(BASE + '/SOGo/files-api/**', account_route)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    settings = workspace.get_by_role('link', name='Nextcloud settings')
    playwright.expect(settings).to_be_visible()
    playwright.expect(workspace.get_by_role('button', name='Connect Nextcloud')).to_have_count(0)
    playwright.expect(workspace.get_by_role('button', name='Disconnect')).to_have_count(0)
    assert queries == []
    settings.click()

    playwright.expect(page).to_have_url(re.compile(r'/Preferences#!?/nextcloud$'))
    navigation = page.locator('#fixture-preferences #left-sidenav')
    nextcloud = navigation.locator('[ui-sref="preferences.nextcloud"]')
    playwright.expect(nextcloud).to_have_text('Nextcloud')
    preferences = page.locator('md-content[sf-nextcloud-preferences]')
    disconnected = preferences.get_by_text(re.compile(r'^No Nextcloud account connected\.?$'))
    playwright.expect(disconnected).to_be_visible()
    navigation.get_by_text('General').click()
    playwright.expect(preferences).to_have_count(0)
    nextcloud.click()
    playwright.expect(disconnected).to_be_visible()

    connect = preferences.get_by_role('button', name='Connect Nextcloud')
    authorization = preferences.get_by_role('link', name='Open Nextcloud authorization')
    connect.click()
    playwright.expect(authorization).to_have_attribute('href', 'https://cloud.example.test/login/v2/flow/123')
    playwright.expect(authorization).to_have_attribute('target', '_blank')
    preferences.get_by_role('button', name='Cancel').click()
    playwright.expect(connect).to_be_enabled()
    playwright.expect(authorization).to_have_count(0)
    assert [action for action in actions if action != '/connect/poll'] == ['/connect', '/connect/cancel']

    authorized = True
    connect.click()
    playwright.expect(preferences.get_by_text('Connected as alice', exact=True)).to_be_visible(timeout=10000)
    page.once('dialog', lambda dialog: dialog.accept())
    preferences.get_by_role('button', name='Disconnect').click()
    playwright.expect(disconnected).to_be_visible()
    playwright.expect(preferences.get_by_text('Revoke the app password in Nextcloud security settings.',
                                              exact=False)).to_be_visible()
    playwright.expect(connect).to_be_enabled()
    assert actions[actions.index('/connect/cancel') + 1:] == ['/connect', '/connect/poll', '/disconnect']


def test_disconnected_picker_links_to_settings_without_leaving_the_draft(sidebar_page):
    """Use a separate Preferences tab and refresh the connection in the same picker."""
    page, queries = sidebar_page
    connected = False

    def serve_status(route: 'playwright.Route') -> None:
        """Reflect an account linked from another browser tab."""
        route.fulfill(json={'connected': connected, 'account': 'alice' if connected else None,
                            'attachmentMaxBytes': 1024})

    page.route(BASE + '/SOGo/files-api/status', serve_status)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("""draft => {
      window.UserPreferencesPath = '/Preferences';
      document.querySelector('md-sidenav a[href="/Preferences"]').remove();
      draft.style.display = 'block';
      draft.dataset.state = 'preserved';
    }""")
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    settings = picker.get_by_role('link', name='Nextcloud settings')
    refresh = picker.get_by_role('button', name='Refresh')
    playwright.expect(settings).to_have_attribute('href', re.compile(r'/Preferences#!?/nextcloud$'))
    playwright.expect(settings).to_have_attribute('target', '_blank')
    playwright.expect(refresh).to_be_enabled()
    playwright.expect(refresh).to_have_text('')
    playwright.expect(refresh.locator('svg')).to_be_visible()
    playwright.expect(picker.get_by_role('button', name='Connect Nextcloud')).to_have_count(0)
    playwright.expect(picker.get_by_role('button', name='Disconnect')).to_have_count(0)
    assert queries == []

    connected = True
    refresh.click()
    playwright.expect(picker.get_by_role('table').get_by_text('root.txt')).to_be_visible()
    switch = picker.get_by_role('group', name='File layout').bounding_box()
    refresh_box = refresh.bounding_box()
    assert refresh_box['x'] >= switch['x'] + switch['width']
    assert refresh_box['y'] + refresh_box['height'] / 2 == pytest.approx(switch['y'] + switch['height'] / 2, abs=1)
    playwright.expect(settings).to_have_count(0)
    playwright.expect(picker.get_by_role('button', name='Disconnect')).to_have_count(0)

    connected = False
    refresh.click()
    playwright.expect(settings).to_be_visible()
    playwright.expect(picker.get_by_role('table')).to_have_count(0)
    playwright.expect(draft).to_have_attribute('data-state', 'preserved')
    playwright.expect(page).to_have_url(BASE + '/Mail')
    assert queries == [(None, '/', None)]


def test_files_list_overflow_supports_keyboard_and_outside_dismissal(sidebar_page):
    """Keep row actions accessible and preserve the Files workspace on dismissal."""
    page, _ = sidebar_page
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    table = workspace.get_by_role('table')
    file_row = table.get_by_role('row').filter(has_text='root.txt')
    more = file_row.get_by_role('button', name='More actions for root.txt')
    actions = workspace.get_by_role('menu', name='Actions for root.txt')

    playwright.expect(more).to_have_attribute('aria-haspopup', 'menu')
    playwright.expect(more).to_have_attribute('aria-expanded', 'false')
    playwright.expect(file_row.get_by_role('link', name='Download')).to_have_count(0)
    playwright.expect(file_row.get_by_role('button', name='Share link')).to_have_count(0)
    more.press('Enter')

    playwright.expect(more).to_have_attribute('aria-expanded', 'true')
    download = actions.get_by_role('menuitem', name='Download')
    open_cloud = actions.get_by_role('menuitem', name='Open in Nextcloud', exact=True)
    share = actions.get_by_role('menuitem', name='Share link')
    send = actions.get_by_role('menuitem', name='Send by email', exact=True)
    playwright.expect(actions.get_by_role('menuitem')).to_have_text([
        'Download', 'Open in Nextcloud', 'Share link', 'Send by email',
    ])
    for action in (download, open_cloud, share, send):
        icon = action.locator('svg')
        playwright.expect(icon).to_be_visible()
        playwright.expect(icon).to_have_attribute('aria-hidden', 'true')
    playwright.expect(download).to_be_focused()
    page.keyboard.press('ArrowDown')
    playwright.expect(open_cloud).to_be_focused()
    page.keyboard.press('ArrowDown')
    playwright.expect(share).to_be_focused()
    page.keyboard.press('ArrowDown')
    playwright.expect(send).to_be_focused()
    page.keyboard.press('Escape')
    playwright.expect(actions).to_be_hidden()
    playwright.expect(more).to_have_attribute('aria-expanded', 'false')
    playwright.expect(more).to_be_focused()
    playwright.expect(table).to_be_visible()

    more.click()
    playwright.expect(actions).to_be_visible()
    file_row.get_by_text('root.txt', exact=True).click()
    playwright.expect(actions).to_be_hidden()
    playwright.expect(more).to_have_attribute('aria-expanded', 'false')

    folder_more = table.get_by_role('button', name='More actions for Documents')
    folder_more.click()
    folder_actions = workspace.get_by_role('menu', name='Actions for Documents')
    playwright.expect(folder_actions.get_by_role('menuitem')).to_have_text(['Open in Nextcloud', 'Share link'])
    playwright.expect(folder_actions.get_by_role('menuitem', name='Open in Nextcloud')).to_be_focused()


@pytest.mark.parametrize('over_limit', [False, True], ids=['attachable', 'over-limit'])
def test_picker_list_places_download_and_attach_in_overflow(sidebar_page, over_limit):
    """Keep file and folder actions in the row menus and enforce the attachment limit."""
    page, _ = sidebar_page
    attachment_requests = []

    def serve_attachment(route: 'playwright.Route') -> None:
        """Record attachment attempts and return the original file bytes."""
        attachment_requests.append(parse_qs(urlsplit(route.request.url).query)['path'][0])
        route.fulfill(body=b'example', content_type='application/octet-stream')

    page.route(BASE + '/SOGo/files-api/attachment?*', serve_attachment)
    if over_limit:
        page.route(BASE + '/SOGo/files-api/status', lambda route: route.fulfill(
            json={'connected': True, 'account': 'alice', 'attachmentMaxBytes': 4}
        ))
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("(draft) => draft.style.display = 'block'")
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    table = picker.get_by_role('table')
    row = table.get_by_role('row').filter(has_text='root.txt')
    more = row.get_by_role('button', name='More actions for root.txt')
    actions = picker.get_by_role('menu', name='Actions for root.txt')

    playwright.expect(row.get_by_role('button', name='Attach', exact=True)).to_have_count(0)
    playwright.expect(row.get_by_role('link', name='Download')).to_have_count(0)
    table.get_by_role('button', name='More actions for Documents').click()
    folder_actions = picker.get_by_role('menu', name='Actions for Documents')
    playwright.expect(folder_actions.get_by_role('menuitem')).to_have_text(['Open in Nextcloud', 'Share link'])
    playwright.expect(folder_actions.get_by_role('menuitem', name='Open in Nextcloud')).to_be_focused()
    page.keyboard.press('Escape')
    more.click()
    playwright.expect(actions.get_by_role('menuitem')).to_have_text([
        'Download', 'Open in Nextcloud', 'Share link', 'Attach',
    ])
    download = actions.get_by_role('menuitem', name='Download')
    open_cloud = actions.get_by_role('menuitem', name='Open in Nextcloud', exact=True)
    share = actions.get_by_role('menuitem', name='Share link')
    attach = actions.get_by_role('menuitem', name='Attach')
    assert parse_qs(urlsplit(download.get_attribute('href')).query)['path'] == ['/root.txt']
    playwright.expect(download).to_be_focused()
    page.keyboard.press('ArrowDown')
    playwright.expect(open_cloud).to_be_focused()
    page.keyboard.press('ArrowDown')
    playwright.expect(share).to_be_focused()
    page.keyboard.press('End')
    playwright.expect(attach).to_be_focused()
    page.keyboard.press('Enter')

    if over_limit:
        playwright.expect(attach).to_be_disabled()
        playwright.expect(actions).to_be_visible()
        page.keyboard.press('Escape')
        row.get_by_text('root.txt', exact=True).dblclick()
        playwright.expect(picker.get_by_role('status')).to_have_text('File exceeds attachment limit.')
        playwright.expect(draft.locator('#attached > div')).to_have_count(0)
        assert not attachment_requests
        return
    playwright.expect(picker).to_have_count(0)
    playwright.expect(draft.locator('#attached > div')).to_have_text('root.txt:7')
    assert attachment_requests == ['/root.txt']


@pytest.mark.parametrize('gallery', [False, True], ids=['list', 'gallery'])
def test_files_share_dialog_restores_listing_and_focus(sidebar_page, gallery):
    """Dismiss the Files sharing dialog without submitting or leaving the listing."""
    page, queries = sidebar_page
    share_endpoint = BASE + '/SOGo/files-api/share'
    requests = []
    page.on('request', lambda request: requests.append(request.method) if request.url == share_endpoint else None)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    files = page.get_by_role('region', name='Nextcloud files')
    if gallery:
        files.get_by_role('button', name='Gallery view').click()
        listing = files.get_by_role('list', name='Files gallery')
        card = listing.get_by_role('listitem').filter(has_text='root.txt')
        card.hover()
        trigger = card.get_by_role('button', name='Share link')
        trigger.click()
    else:
        listing = files.get_by_role('table')
        trigger = listing.get_by_role('button', name='More actions for root.txt')
        trigger.click()
        files.get_by_role('menuitem', name='Share link', exact=True).click()

    dialog = page.get_by_role('dialog', name='Share link', exact=True)
    assert dialog.evaluate("node => node.matches('dialog:modal')")
    playwright.expect(dialog.get_by_label('Expires in days')).to_be_focused()
    playwright.expect(dialog.get_by_role('button', name='Create link', exact=True)).to_be_enabled()
    page.keyboard.press('Escape')
    playwright.expect(dialog).to_be_hidden()
    playwright.expect(trigger).to_be_focused()
    playwright.expect(listing.get_by_text('root.txt', exact=True)).to_be_visible()
    assert queries == [(None, '/', None)]
    assert requests == []


def test_write_controls_require_a_folder_in_the_files_workspace(sidebar_page):
    """Offer folder creation and upload only in a real workspace folder."""
    page, _ = sidebar_page
    page.goto(BASE + '/Mail')
    files_tab = page.get_by_role('button', name='Files', exact=True)
    files_tab.click()
    files = page.get_by_role('region', name='Nextcloud files')
    upload = files.get_by_role('button', name='Upload files', exact=True)
    new_folder = files.get_by_role('button', name='New folder', exact=True)
    playwright.expect(upload).to_be_enabled()
    playwright.expect(new_folder).to_be_enabled()
    with page.expect_file_chooser() as chooser:
        upload.click()
    assert chooser.value.is_multiple()
    # Dismiss the chooser without creating a file.
    chooser.value.set_files([])

    views = files.get_by_role('navigation', name='Files views')
    views.get_by_role('button', name='Recent', exact=True).click()
    playwright.expect(files.get_by_role('table').get_by_text('recent.txt', exact=True)).to_be_visible()
    playwright.expect(upload).to_have_count(0)
    playwright.expect(new_folder).to_have_count(0)
    views.get_by_role('button', name='Personal files', exact=True).click()
    playwright.expect(upload).to_be_enabled()
    playwright.expect(new_folder).to_be_enabled()
    files_tab.click()

    draft = page.locator('#mailEditor')
    draft.evaluate("draft => { draft.style.display = 'block'; }")
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    playwright.expect(picker.get_by_role('table').get_by_text('root.txt', exact=True)).to_be_visible()
    playwright.expect(picker.get_by_role('button', name='Upload files', exact=True)).to_have_count(0)
    playwright.expect(picker.get_by_role('button', name='New folder', exact=True)).to_have_count(0)
    playwright.expect(picker.locator('input[type="file"]')).to_have_count(0)


NATIVE_ATTACHMENT_ROOT = '/SOGo/so/alice%40sogo.test/Mail/0/folderINBOX/42'
NATIVE_ATTACHMENT = NATIVE_ATTACHMENT_ROOT + '/2/asAttachment/receipt.pdf'
UNNAMED_ATTACHMENT = NATIVE_ATTACHMENT_ROOT + '/6/asAttachment/Untitled-6'


def mount_received_attachment_cards(page: 'playwright.Page') -> 'playwright.Locator':
    """Render the native SOGo card structure and an imitation in email HTML."""
    page.goto(BASE + '/Mail')
    viewer = page.locator('main')
    viewer.evaluate("""(viewer, {root, unnamed}) => {
      function part(kind, filename, href) {
        return `<div class="mailer_mailcontent msg-attachment-${kind}">
          <div class="md-flex sg-mail-part" sg-compile="part.content">
            <md-card><md-card-content>
              <p class="md-caption" title="${filename}">${filename}</p>
            </md-card-content>
            <md-dialog-actions>
              <div class="md-flex sg-attachment-size">7 B</div>
              <a class="md-button sg-icon-button" href="${href}" aria-label="Download">
                <md-icon>file_download</md-icon>
              </a>
            </md-dialog-actions></md-card>
          </div></div>`;
      }
      viewer.innerHTML = `<div class="msg-body"><div layout="row">
        ${part('link', 'receipt.pdf', root + '/2/asAttachment/receipt.pdf')}
        ${part('image', 'photo.jpg', root + '/3/asAttachment/photo.jpg')}
        ${part('link', 'untitled-6', unnamed)}
        ${part('link', 'external.pdf', 'https://other.invalid' + root + '/4/asAttachment/external.pdf')}
        <div class="mailer_mailcontent msg-attachment-other">
          <div class="md-flex sg-mail-part" ng-bind-html="part.content">
            <div class="msg-body"><div layout="row">
              ${part('link', 'spoofed.pdf', root + '/5/asAttachment/spoofed.pdf')}
            </div></div>
          </div>
        </div>
      </div></div>`;
    }""", {'root': NATIVE_ATTACHMENT_ROOT, 'unnamed': UNNAMED_ATTACHMENT})
    return viewer


def attachment_card(viewer: 'playwright.Locator', filename: str) -> 'playwright.Locator':
    """Find a card by its native filename caption."""
    return viewer.locator('md-card').filter(has=viewer.page.get_by_text(filename, exact=True))


def test_received_attachment_adds_one_icon_only_control_and_cancels_without_download(sidebar_page):
    """Enhance each native file card without touching email HTML or external links."""
    page, _ = sidebar_page
    reads = []

    def record_unexpected_download(route: 'playwright.Route') -> None:
        """Record any attachment fetched before the user confirms a destination."""
        reads.append(route.request)
        route.abort()

    page.route(BASE + NATIVE_ATTACHMENT, record_unexpected_download)
    viewer = mount_received_attachment_cards(page)
    for filename in ('receipt.pdf', 'photo.jpg'):
        card = attachment_card(viewer, filename)
        save = card.get_by_role('button', name='Save to Nextcloud', exact=True)
        playwright.expect(save).to_have_count(1)
        playwright.expect(save).to_have_text('')
        playwright.expect(save.locator('svg')).to_have_count(1)
        assert save.evaluate("button => button.previousElementSibling.getAttribute('aria-label')") == 'Download'
    for filename in ('external.pdf', 'spoofed.pdf'):
        playwright.expect(attachment_card(viewer, filename).get_by_role(
            'button', name='Save to Nextcloud', exact=True
        )).to_have_count(0)

    save = attachment_card(viewer, 'receipt.pdf').get_by_role('button', name='Save to Nextcloud', exact=True)
    save.click()
    picker = page.get_by_role('dialog', name='Save to Nextcloud', exact=True)
    playwright.expect(picker.get_by_role('button', name='Documents', exact=True)).to_be_visible()
    playwright.expect(picker.get_by_text('root.txt', exact=True)).to_have_count(0)
    playwright.expect(picker.get_by_role('button', name='Search files')).to_have_count(0)
    playwright.expect(picker.get_by_role('searchbox')).to_have_count(0)
    assert picker.evaluate("dialog => dialog.matches(':modal')")
    page.keyboard.press('Escape')
    playwright.expect(picker).to_be_hidden()
    playwright.expect(save).to_be_focused()
    playwright.expect(save).to_have_count(1)
    assert reads == []


def test_save_attachment_icon_inherits_native_hover(sidebar_page):
    """Keep the same hover highlight as the native Download button."""
    page, _ = sidebar_page
    card = attachment_card(mount_received_attachment_cards(page), 'receipt.pdf')
    download = card.get_by_role('link', name='Download', exact=True)
    save = card.get_by_role('button', name='Save to Nextcloud', exact=True)
    for action in (download, save):
        action.hover()
        playwright.expect(action).to_have_css('background-color', 'rgba(158, 158, 158, 0.2)')
    page.mouse.move(0, 0)
    playwright.expect(save).to_have_css('background-color', 'rgba(0, 0, 0, 0)')


def test_dismissing_save_picker_aborts_pending_attachment_fetch(sidebar_page):
    """Cancel the mail read when the user leaves the picker before upload starts."""
    page, _ = sidebar_page
    reads = []
    writes = []

    def record_unexpected_upload(route: 'playwright.Route') -> None:
        """Record any attempted write following picker dismissal."""
        writes.append(route.request)
        route.abort()

    page.route(BASE + NATIVE_ATTACHMENT, reads.append)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/upload?')), record_unexpected_upload)
    viewer = mount_received_attachment_cards(page)
    icon = attachment_card(viewer, 'receipt.pdf').get_by_role('button', name='Save to Nextcloud', exact=True)
    icon.click()
    picker = page.get_by_role('dialog', name='Save to Nextcloud', exact=True)
    with page.expect_request(BASE + NATIVE_ATTACHMENT):
        picker.get_by_role('button', name='Save here', exact=True).click()
    with page.expect_event('requestfailed', predicate=lambda request: request.url == BASE + NATIVE_ATTACHMENT):
        page.keyboard.press('Escape')
    playwright.expect(picker).to_be_hidden()
    playwright.expect(icon).to_be_focused()
    assert len(reads) == 1
    assert writes == []


def test_save_received_attachment_in_new_nextcloud_folder(sidebar_page):
    """Create and navigate to a destination before copying exact attachment bytes."""
    page, _ = sidebar_page
    parent = '/Documents'
    name = 'Receipts & café'
    destination = f'{parent}/{name}'
    payload = b'\x00\xff\r\nPDF'
    requests = []
    created = []

    def create_folder(route: 'playwright.Route') -> None:
        """Validate the folder request and update the Nextcloud fixture."""
        assert route.request.method == 'POST'
        assert route.request.headers['x-sogo-files'] == '1'
        assert route.request.post_data_json == {'parent': parent, 'name': name}
        created.append(listing_item(destination, directory=True))
        route.fulfill(status=201, json={'path': destination})

    def list_folders(route: 'playwright.Route') -> None:
        """Expose the newly created child in the refreshed folder listing."""
        path, = parse_qs(urlsplit(route.request.url).query)['path']
        if path == parent:
            route.fulfill(json={'path': parent, 'items': [listing_item(f'{parent}/notes.txt'), *created]})
        elif path == destination and created:
            route.fulfill(json={'path': destination, 'items': []})
        else:
            route.fallback()

    def read_attachment(route: 'playwright.Route') -> None:
        """Return the bytes from the original authenticated download link."""
        requests.append(('GET', route.request.method))
        route.fulfill(body=payload, content_type='application/pdf',
                      headers={'Content-Disposition': 'attachment; filename="receipt.pdf"'})

    def upload_attachment(route: 'playwright.Route') -> None:
        """Record the exact bytes and destination of the Files API upload."""
        request = route.request
        assert request.method == 'PUT'
        assert request.headers['x-sogo-files'] == '1'
        assert request.headers['content-type'] == 'application/octet-stream'
        path, = parse_qs(urlsplit(request.url).query)['path']
        requests.append((path, request.post_data_buffer))
        route.fulfill(status=201, json={'path': path})

    page.route(BASE + '/SOGo/files-api/folders', create_folder)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/list?')), list_folders)
    page.route(BASE + NATIVE_ATTACHMENT, read_attachment)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/upload?')), upload_attachment)
    viewer = mount_received_attachment_cards(page)
    icon = attachment_card(viewer, 'receipt.pdf').get_by_role('button', name='Save to Nextcloud', exact=True)
    icon.click()
    picker = page.get_by_role('dialog', name='Save to Nextcloud', exact=True)
    picker.get_by_role('button', name='Documents', exact=True).click()
    picker.get_by_role('button', name='New folder', exact=True).click()
    form = page.get_by_role('dialog', name='New folder', exact=True)
    form.get_by_label('Folder name').fill(name)
    form.get_by_role('button', name='Create folder', exact=True).click()
    playwright.expect(form).to_be_hidden()
    picker.get_by_role('button', name=name, exact=True).click()
    playwright.expect(picker.get_by_role('navigation', name='File path')).to_contain_text(name)
    assert requests == []
    picker.get_by_role('button', name='Save here', exact=True).click()
    playwright.expect(picker).to_have_count(0)
    playwright.expect(icon).to_be_focused()
    assert requests == [('GET', 'GET'), (f'{destination}/receipt.pdf', payload)]


def test_save_received_attachment_without_a_mime_filename(sidebar_page):
    """Keep SOGo's display name for an unnamed binary part missing disposition."""
    page, _ = sidebar_page
    body = b'\x00unnamed\xff'
    writes = []

    def upload_attachment(route: 'playwright.Route') -> None:
        """Check that the fallback display name and original bytes reach Nextcloud."""
        request = route.request
        path, = parse_qs(urlsplit(request.url).query)['path']
        writes.append((path, request.post_data_buffer))
        route.fulfill(status=201, json={'path': path})

    page.route(BASE + UNNAMED_ATTACHMENT, lambda route: route.fulfill(
        body=body, content_type='application/octet-stream',
    ))
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/upload?')), upload_attachment)
    viewer = mount_received_attachment_cards(page)
    icon = attachment_card(viewer, 'untitled-6').get_by_role('button', name='Save to Nextcloud', exact=True)
    icon.click()
    picker = page.get_by_role('dialog', name='Save to Nextcloud', exact=True)
    picker.get_by_role('button', name='Save here', exact=True).click()
    playwright.expect(picker).to_have_count(0)
    playwright.expect(icon).to_be_focused()
    assert writes == [('/untitled-6', body)]


@pytest.mark.parametrize(('scenario', 'expected'), [
    ('oversize', r'(limit|too large)'),
    ('unexpected-html', r'(attachment|download)'),
    ('name-conflict', 'A file or folder with that name already exists'),
])
def test_save_received_attachment_reports_errors_in_the_destination_picker(sidebar_page, scenario, expected):
    """Avoid forwarding invalid bytes and leave a failed destination actionable."""
    page, _ = sidebar_page
    writes = []

    def read_attachment(route: 'playwright.Route') -> None:
        """Simulate a genuine attachment or an unexpected SOGo login response."""
        if scenario == 'unexpected-html':
            route.fulfill(body='<html>Sign in</html>', content_type='text/html')
            return
        body = b'x' * 101 if scenario == 'oversize' else b'attachment'
        route.fulfill(body=body, content_type='application/pdf',
                      headers={'Content-Disposition': 'attachment; filename="receipt.pdf"'})

    def reject_upload(route: 'playwright.Route') -> None:
        """Reject a filename that already exists in the destination."""
        writes.append(route.request.method)
        route.fulfill(status=409, json={'detail': 'A file or folder with that name already exists'})

    page.route(BASE + NATIVE_ATTACHMENT, read_attachment)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/upload?')), reject_upload)
    viewer = mount_received_attachment_cards(page)
    attachment_card(viewer, 'receipt.pdf').get_by_role('button', name='Save to Nextcloud', exact=True).click()
    picker = page.get_by_role('dialog', name='Save to Nextcloud', exact=True)
    save_here = picker.get_by_role('button', name='Save here', exact=True)
    save_here.click()
    playwright.expect(save_here).to_be_enabled()
    message = re.compile(expected, re.IGNORECASE)
    playwright.expect(picker.get_by_role('status').filter(has_text=message)).to_be_visible()
    playwright.expect(picker).to_be_visible()
    assert writes == (['PUT'] if scenario == 'name-conflict' else [])


@pytest.mark.parametrize('gallery', [False, True], ids=['list', 'gallery'])
def test_create_folder_and_upload_inside_it(sidebar_page, gallery):
    """Create a named child, preserve the current layout, then upload to it."""
    page, _ = sidebar_page
    name = 'Photos & café'
    parent = '/Documents'
    child = f'{parent}/{name}'
    uploaded_path = f'{child}/receipt.txt'
    folders = []
    files = []

    def create_folder(route: 'playwright.Route') -> None:
        """Check the authenticated workspace request and expose the new folder."""
        request = route.request
        assert request.method == 'POST'
        assert request.headers['x-sogo-files'] == '1'
        assert request.post_data_json == {'parent': parent, 'name': name}
        folders.append(listing_item(child, directory=True))
        route.fulfill(status=201, json={'path': child})

    def upload_file(route: 'playwright.Route') -> None:
        """Record the selected file once its new parent exists."""
        request = route.request
        assert folders and request.method == 'PUT'
        assert parse_qs(urlsplit(request.url).query) == {'path': [uploaded_path]}
        assert request.post_data_buffer == b'receipt'
        files.append(listing_item(uploaded_path))
        route.fulfill(status=201, json={'path': uploaded_path})

    def serve_listing(route: 'playwright.Route') -> None:
        """Show the fixture's parent and child collections after each write."""
        query = parse_qs(urlsplit(route.request.url).query)
        if query == {'path': [parent]}:
            route.fulfill(json={'path': parent, 'items': [listing_item(f'{parent}/notes.txt'), *folders]})
        elif query == {'path': [child]} and folders:
            route.fulfill(json={'path': child, 'items': files})
        else:
            route.fallback()

    page.route(BASE + '/SOGo/files-api/folders', create_folder)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/upload?')), upload_file)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/list?')), serve_listing)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    views = workspace.get_by_role('navigation', name='Files views')
    if gallery:
        views.get_by_role('button', name='Folder tree', exact=True).click()
        views.get_by_role('button', name='Expand Documents', exact=True).click()
        playwright.expect(views.get_by_text('No subfolders.', exact=True)).to_be_visible()
        views.get_by_role('button', name='Documents', exact=True).click()
        workspace.get_by_role('button', name='Gallery view').click()
    else:
        workspace.get_by_role('table').get_by_role('button', name='Documents', exact=True).click()
    listing = workspace.get_by_role('list', name='Files gallery') if gallery else workspace.get_by_role('table')
    trigger = workspace.get_by_role('button', name='New folder', exact=True)
    trigger.click()
    dialog = page.get_by_role('dialog', name='New folder', exact=True)
    field = dialog.get_by_label('Folder name')
    playwright.expect(field).to_be_focused()
    field.fill(name)
    field.press('Enter')

    playwright.expect(dialog).to_be_hidden()
    new_folder = listing.get_by_role('button', name=name, exact=True)
    playwright.expect(new_folder).to_be_visible()
    playwright.expect(trigger).to_be_focused()
    if gallery:
        playwright.expect(views.get_by_role('button', name='Collapse Documents', exact=True)).to_have_attribute(
            'aria-expanded', 'true'
        )
        playwright.expect(views.get_by_role('button', name=name, exact=True)).to_be_visible()
    assert len(folders) == 1
    new_folder.click()
    playwright.expect(workspace.get_by_text('This folder is empty.', exact=True)).to_be_visible()
    with page.expect_file_chooser() as picker:
        workspace.get_by_role('button', name='Upload files', exact=True).click()
    picker.value.set_files({'name': 'receipt.txt', 'mimeType': 'text/plain', 'buffer': b'receipt'})
    playwright.expect(listing.get_by_text('receipt.txt', exact=True)).to_be_visible()
    assert len(files) == 1


def test_new_folder_dialog_validates_names_and_preserves_input_on_conflict(sidebar_page):
    """Reject paths locally, retain an editable conflicting name, and restore focus."""
    page, _ = sidebar_page
    attempts = []
    conflict = 'A file or folder with that name already exists.'

    def duplicate_folder(route: 'playwright.Route') -> None:
        """Return a conflict for the only valid submitted name."""
        attempts.append(route.request.post_data_json)
        route.fulfill(status=409, json={'detail': conflict})

    page.route(BASE + '/SOGo/files-api/folders', duplicate_folder)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    trigger = workspace.get_by_role('button', name='New folder', exact=True)
    trigger.click()
    dialog = page.get_by_role('dialog', name='New folder', exact=True)
    field = dialog.get_by_label('Folder name')
    submit = dialog.get_by_role('button', name='Create folder', exact=True)
    for bad_name in ('child/grandchild', '..', '   '):
        field.fill(bad_name)
        field.press('Enter')
        playwright.expect(dialog).to_be_visible()
        assert attempts == []

    field.fill('Documents')
    submit.click()
    playwright.expect(dialog.get_by_role('status')).to_contain_text(conflict)
    playwright.expect(field).to_have_value('Documents')
    playwright.expect(submit).to_be_enabled()
    dialog.get_by_role('button', name='Cancel', exact=True).click()
    playwright.expect(dialog).to_be_hidden()
    playwright.expect(trigger).to_be_focused()
    trigger.click()
    playwright.expect(field).to_be_focused()
    field.press('Escape')
    playwright.expect(dialog).to_be_hidden()
    playwright.expect(trigger).to_be_focused()
    playwright.expect(workspace.get_by_role('table').get_by_text('root.txt', exact=True)).to_be_visible()
    assert attempts == [{'parent': '/', 'name': 'Documents'}]


@pytest.mark.parametrize('gallery', [False, True], ids=['list', 'gallery'])
def test_upload_batch_refreshes_the_folder_and_reports_failed_files(sidebar_page, gallery):
    """Send file bytes and report the failed items while keeping the selected layout."""
    page, _ = sidebar_page
    uploads = []
    uploaded = []
    folder_reads = []
    conflict = 'A file or folder with that name already exists.'
    names = ('new & café.bin', 'notes.txt', 'empty.txt', 'too big.txt')

    def serve_upload(route: 'playwright.Route') -> None:
        """Record each body and reject a name already present in the folder."""
        request = route.request
        assert request.method == 'PUT'
        assert request.headers['content-type'] == 'application/octet-stream'
        assert request.headers['x-sogo-files'] == '1'
        path, = parse_qs(urlsplit(request.url).query)['path']
        uploads.append((path, request.post_data_buffer or b''))
        if path == '/Documents/notes.txt':
            route.fulfill(status=409, json={'detail': conflict})
        else:
            uploaded.append(listing_item(path))
            route.fulfill(status=201, json={'path': path})

    def serve_folder(route: 'playwright.Route') -> None:
        """Reflect completed writes when the browser reloads this folder."""
        query = parse_qs(urlsplit(route.request.url).query)
        if query != {'path': ['/Documents']}:
            route.fallback()
            return
        folder_reads.append(len(uploaded))
        route.fulfill(json={'path': '/Documents', 'items': [listing_item('/Documents/notes.txt'), *uploaded]})

    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/upload?')), serve_upload)
    page.route(re.compile(re.escape(BASE + '/SOGo/files-api/list?')), serve_folder)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    files = page.get_by_role('region', name='Nextcloud files')
    files.get_by_role('table').get_by_role('button', name='Documents', exact=True).click()
    if gallery:
        files.get_by_role('button', name='Gallery view').click()
    listing = files.get_by_role('list', name='Files gallery') if gallery else files.get_by_role('table')
    upload = files.get_by_role('button', name='Upload files', exact=True)
    playwright.expect(listing.get_by_text('notes.txt', exact=True)).to_be_visible()
    with page.expect_file_chooser() as chooser:
        upload.click()
    chooser.value.set_files([
        {'name': name, 'mimeType': 'text/plain', 'buffer': body}
        for name, body in zip(names, (b'\x00\xff\r\n', b'duplicate', b'', b'X' * 101), strict=True)
    ])

    playwright.expect(listing.get_by_text(names[0], exact=True)).to_be_visible()
    playwright.expect(listing.get_by_text(names[2], exact=True)).to_be_visible()
    status = files.get_by_role('status').filter(has_text=conflict)
    playwright.expect(status).to_contain_text('Uploaded 2 of 4 to /Documents.')
    playwright.expect(status).to_contain_text(names[1])
    playwright.expect(status).to_contain_text(names[3])
    playwright.expect(upload).to_be_enabled()
    assert folder_reads == [0, 2]
    assert uploads == [('/Documents/new & café.bin', b'\x00\xff\r\n'),
                       ('/Documents/notes.txt', b'duplicate'), ('/Documents/empty.txt', b'')]


def test_upload_completion_keeps_a_newly_selected_folder(sidebar_page):
    """Keep the new folder on screen when a write to the original folder finishes."""
    page, queries = sidebar_page
    pending = []
    upload_endpoint = re.compile(re.escape(BASE + '/SOGo/files-api/upload?'))
    page.route(upload_endpoint, pending.append)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    files = page.get_by_role('region', name='Nextcloud files')
    table = files.get_by_role('table')
    upload = files.get_by_role('button', name='Upload files', exact=True)
    playwright.expect(table.get_by_text('root.txt', exact=True)).to_be_visible()
    with page.expect_file_chooser() as chooser:
        upload.click()
    with page.expect_request(upload_endpoint):
        chooser.value.set_files({'name': 'slow.txt', 'mimeType': 'text/plain', 'buffer': b'slow'})
    playwright.expect(upload).to_be_disabled()
    table.get_by_role('button', name='Documents', exact=True).click()
    playwright.expect(table.get_by_text('notes.txt', exact=True)).to_be_visible()
    assert parse_qs(urlsplit(pending[0].request.url).query)['path'] == ['/slow.txt']

    pending[0].fulfill(status=201, json={'path': '/slow.txt'})
    playwright.expect(upload).to_be_enabled()
    playwright.expect(table.get_by_text('notes.txt', exact=True)).to_be_visible()
    playwright.expect(table.get_by_text('root.txt', exact=True)).to_have_count(0)
    assert queries == [(None, '/', None), (None, '/Documents', None)]


def open_picker_share_dialog(picker: 'playwright.Locator', name: str) -> 'playwright.Locator':
    """Open the List share dialog for a named row."""
    picker.get_by_role('button', name=f'More actions for {name}', exact=True).click()
    picker.get_by_role('menu', name=f'Actions for {name}', exact=True).get_by_role(
        'menuitem', name='Share link', exact=True
    ).click()
    return picker.page.get_by_role('dialog', name='Share link', exact=True)


def mount_plain_draft(draft: 'playwright.Locator') -> 'playwright.Locator':
    """Add the native plain-text field and record its input notifications."""
    draft.evaluate("""draft => {
      draft.style.display = 'block';
      const field = document.createElement('textarea');
      field.className = 'plain-text';
      field.name = 'content';
      field.value = 'Hello selected world';
      field.setSelectionRange(6, 14);
      field.addEventListener('input', () => { draft.dataset.inputValue = field.value; });
      draft.prepend(field);
    }""")
    return draft.locator('textarea.plain-text[name="content"]')


@pytest.mark.parametrize('dismissal', ['Cancel', 'Escape'])
def test_picker_share_dialog_closes_only_itself_and_restores_row_focus(sidebar_page, dismissal):
    """Cancel the share without writing, losing the folder or closing the picker."""
    page, queries = sidebar_page
    share_endpoint = BASE + '/SOGo/files-api/share'
    requests = []
    page.on('request', lambda request: requests.append(request.method) if request.url == share_endpoint else None)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    field = mount_plain_draft(draft)
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    picker.get_by_role('table').get_by_role('button', name='Documents', exact=True).click()
    filename = 'photo & layout.png'
    more = picker.get_by_role('button', name=f'More actions for {filename}', exact=True)
    dialog = open_picker_share_dialog(picker, filename)

    playwright.expect(dialog).to_be_visible()
    playwright.expect(dialog).to_have_attribute('aria-modal', 'true')
    assert dialog.evaluate("node => node.matches('dialog:modal') && Boolean(node.closest('.sf-picker'))")
    playwright.expect(dialog.get_by_role('heading', name='Share link', exact=True)).to_be_visible()
    playwright.expect(dialog.get_by_role('button')).to_have_count(2)
    playwright.expect(dialog.get_by_role('button', name='Create and insert link', exact=True)).to_be_enabled()
    days = dialog.get_by_label('Expires in days')
    playwright.expect(days).to_be_focused()
    playwright.expect(days).to_have_value('7')
    days.fill('12')
    if dismissal == 'Escape':
        page.keyboard.press('Escape')
    else:
        dialog.get_by_role('button', name='Cancel', exact=True).click()

    playwright.expect(dialog).to_be_hidden()
    playwright.expect(picker).to_be_visible()
    playwright.expect(more).to_be_focused()
    playwright.expect(picker.get_by_role('table').get_by_text(filename, exact=True)).to_be_visible()
    playwright.expect(field).to_have_value('Hello selected world')
    assert queries == [(None, '/', None), (None, '/Documents', None)]
    assert requests == []


def test_picker_list_inserts_share_link_into_ckeditor(sidebar_page):
    """Create a protected share and send the filename link to the native editor model."""
    page, _ = sidebar_page
    requests = []
    share_url = 'https://cloud.example.test/s/share-link'
    filename = 'photo & layout.png'

    def serve_share(route: 'playwright.Route') -> None:
        """Record the selected item and options before returning its public URL."""
        assert route.request.method == 'POST'
        requests.append(route.request.post_data_json)
        route.fulfill(json={'url': share_url, 'id': '123'})

    page.route(BASE + '/SOGo/files-api/share', serve_share)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("""draft => {
      draft.style.display = 'block';
      const host = document.createElement('sg-ckeditor');
      const editable = document.createElement('div');
      editable.className = 'ck-editor__editable';
      editable.contentEditable = 'true';
      editable.textContent = 'Existing draft';
      const position = {};
      let selectionSet = false;
      editable.ckeditorInstance = {
        state: 'ready', isReadOnly: false,
        data: {
          processor: {toView(html) {
            const template = document.createElement('template');
            template.innerHTML = html;
            return template.content;
          }},
          toModel(view) { return view; }
        },
        model: {
          document: {selection: {getLastPosition() { return position; }}},
          change(edit) { edit({setSelection(target) { selectionSet = target === position; }}); },
          insertContent(fragment) {
            if (!selectionSet) throw new Error('Insertion must use the original selection end');
            editable.append(fragment);
          }
        },
        editing: {view: {focus() { editable.focus(); }}}
      };
      host.append(editable);
      draft.prepend(host);
    }""")
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    picker.get_by_role('table').get_by_role('button', name='Documents', exact=True).click()
    dialog = open_picker_share_dialog(picker, filename)
    days = dialog.get_by_label('Expires in days')
    playwright.expect(days).to_have_value('7')
    days.fill('12')
    dialog.get_by_label('Password (optional)').fill('fixture password')
    dialog.get_by_role('button', name='Create and insert link', exact=True).click()

    playwright.expect(dialog).to_be_hidden()
    playwright.expect(picker).to_have_count(0)
    editable = draft.locator('sg-ckeditor .ck-editor__editable')
    link = editable.get_by_role('link', name=filename, exact=True)
    playwright.expect(link).to_have_attribute('href', share_url)
    playwright.expect(link).to_have_attribute('title', filename)
    playwright.expect(editable).to_contain_text('Existing draft')
    playwright.expect(editable).to_be_focused()
    playwright.expect(draft.locator('#attached > div')).to_have_count(0)
    assert requests == [{'path': f'/Documents/{filename}', 'days': 12, 'password': 'fixture password'}]


def test_picker_list_inserts_folder_share_into_plain_draft(sidebar_page):
    """Insert a folder link at the plain-text selection end and notify SOGo."""
    page, _ = sidebar_page
    share_url = 'https://cloud.example.test/s/shared-folder'
    requests = []

    def serve_share(route: 'playwright.Route') -> None:
        """Return the public URL of the selected folder."""
        requests.append(route.request.post_data_json)
        route.fulfill(json={'url': share_url, 'id': '123'})

    page.route(BASE + '/SOGo/files-api/share', serve_share)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    field = mount_plain_draft(draft)
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    dialog = open_picker_share_dialog(picker, 'Documents')
    dialog.get_by_role('button', name='Create and insert link', exact=True).click()

    expected = f'Hello selected\nDocuments: {share_url}\n world'
    playwright.expect(dialog).to_be_hidden()
    playwright.expect(picker).to_have_count(0)
    playwright.expect(field).to_have_value(expected)
    playwright.expect(draft).to_have_attribute('data-input-value', expected)
    assert requests == [{'path': '/Documents', 'days': 7, 'password': None}]


def test_picker_list_share_requires_an_editor_before_creating_a_link(sidebar_page):
    """Avoid creating a share when the native editor disappears before submission."""
    page, _ = sidebar_page
    requests = []

    def record_share(route: 'playwright.Route') -> None:
        """Record any unexpected write after the editor has been removed."""
        requests.append(route.request.method)
        route.fulfill(json={'url': 'https://cloud.example.test/s/unexpected', 'id': '123'})

    page.route(BASE + '/SOGo/files-api/share', record_share)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    field = mount_plain_draft(draft)
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    dialog = open_picker_share_dialog(picker, 'root.txt')
    field.evaluate('field => field.remove()')
    dialog.get_by_role('button', name='Create and insert link', exact=True).click()

    playwright.expect(dialog.get_by_role('status')).to_contain_text(re.compile('draft editor', re.IGNORECASE))
    assert requests == []


def test_picker_list_share_rejects_an_http_link(sidebar_page):
    """Keep an insecure share response out of the draft."""
    page, _ = sidebar_page
    page.route(BASE + '/SOGo/files-api/share', lambda route: route.fulfill(
        json={'url': 'http://cloud.example.test/s/insecure', 'id': '123'}
    ))
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    field = mount_plain_draft(draft)
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    dialog = open_picker_share_dialog(picker, 'root.txt')
    with page.expect_response(BASE + '/SOGo/files-api/share'):
        dialog.get_by_role('button', name='Create and insert link', exact=True).click()

    playwright.expect(dialog.get_by_role('status')).to_contain_text('Nextcloud may have created the link.')
    playwright.expect(field).to_have_value('Hello selected world')
    playwright.expect(draft).not_to_have_attribute('data-input-value', re.compile('.+'))


def test_picker_list_share_does_not_insert_after_original_draft_is_discarded(sidebar_page):
    """Hold the share response until one draft is closed and another is present."""
    page, _ = sidebar_page
    pending = []
    share_endpoint = BASE + '/SOGo/files-api/share'
    page.route(share_endpoint, pending.append)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    field = mount_plain_draft(draft)
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    dialog = open_picker_share_dialog(picker, 'root.txt')
    submit = dialog.get_by_role('button', name='Create and insert link', exact=True)
    with page.expect_request(share_endpoint):
        submit.click()
    playwright.expect(submit).to_be_disabled()
    draft.evaluate("""draft => {
      const replacement = draft.cloneNode(true);
      replacement.querySelector('.sf-picker').remove();
      replacement.querySelector('textarea').value = 'Different draft';
      window.discardedComposer = draft;
      draft.replaceWith(replacement);
    }""")
    playwright.expect(dialog).to_be_hidden()
    playwright.expect(picker).to_have_count(0)

    with page.expect_response(share_endpoint) as response:
        pending[0].fulfill(json={'url': 'https://cloud.example.test/s/late', 'id': '123'})
    response.value.finished()
    page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    playwright.expect(field).to_have_value('Different draft')
    assert page.evaluate('window.discardedComposer.querySelector("textarea").value') == 'Hello selected world'


def test_attachment_picker_matches_native_composer_theme(sidebar_page):
    """Match the native toolbar, dialog surface, and close icon placement."""
    page, _ = sidebar_page
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("""draft => {
      draft.style.display = 'block';
      draft.style.backgroundColor = 'rgb(246, 245, 242)';
      draft.style.color = 'rgb(31, 32, 33)';
      draft.style.borderRadius = '6px';
      const toolbar = document.createElement('md-toolbar');
      toolbar.style.backgroundColor = 'rgb(54, 95, 106)';
      toolbar.style.color = 'rgb(248, 249, 250)';
      toolbar.style.minHeight = '56px';
      const tools = document.createElement('div');
      tools.className = 'md-toolbar-tools';
      tools.style.cssText = 'display:flex;align-items:center;justify-content:flex-end;height:56px;padding-inline:16px 27px';
      const nativeClose = document.createElement('button');
      nativeClose.setAttribute('ng-click', 'editor.cancel()');
      nativeClose.style.cssText = 'display:grid;place-items:center;width:40px;height:40px;margin-inline-end:-5px';
      const nativeIcon = document.createElement('md-icon');
      nativeIcon.style.cssText = 'width:24px;height:24px';
      nativeClose.append(nativeIcon);
      tools.append(nativeClose);
      toolbar.append(tools);
      draft.prepend(toolbar);
    }""")
    trigger = draft.get_by_role('button', name='Attach from Files')
    playwright.expect(trigger).to_have_text('')
    playwright.expect(trigger).to_have_attribute('title', 'Attach from Files')
    playwright.expect(trigger).to_have_attribute('aria-haspopup', 'dialog')
    playwright.expect(trigger).to_have_css('margin-inline-end', '14px')
    trigger_icon = trigger.locator('svg.sf-nextcloud-icon')
    playwright.expect(trigger_icon).to_be_visible()
    playwright.expect(trigger_icon).to_have_css('fill', 'rgb(106, 113, 121)')
    trigger.click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    header = picker.locator('md-toolbar')
    playwright.expect(header).to_have_css('background-color', 'rgb(54, 95, 106)')
    playwright.expect(header).to_have_css('color', 'rgb(248, 249, 250)')
    playwright.expect(header).to_have_css('min-height', '56px')
    playwright.expect(picker).to_have_css('background-color', 'rgb(246, 245, 242)')
    playwright.expect(picker).to_have_css('color', 'rgb(31, 32, 33)')
    playwright.expect(picker).to_have_css('border-radius', '6px')
    close = picker.get_by_role('button', name='Close', exact=True)
    playwright.expect(close).to_be_focused()
    playwright.expect(close.locator('svg')).to_be_visible()
    playwright.expect(close).to_have_text('')
    native_box = draft.locator('[ng-click="editor.cancel()"] md-icon').bounding_box()
    picker_box = close.locator('svg').bounding_box()
    assert picker_box == pytest.approx(native_box, abs=1)
    close.click()
    playwright.expect(picker).to_have_count(0)
    playwright.expect(trigger).to_be_focused()


@pytest.mark.parametrize('picker', [False, True], ids=['files', 'picker'])
def test_list_double_click_opens_folder_row(sidebar_page, picker):
    """Open the folder from a non-interactive cell in its List row."""
    page, queries = sidebar_page
    page.goto(BASE + '/Mail')
    if picker:
        page.locator('#mailEditor').evaluate("(draft) => draft.style.display = 'block'")
        page.get_by_role('button', name='Attach from Files').click()
        workspace = page.get_by_role('dialog', name='Attach from Nextcloud')
    else:
        page.get_by_role('button', name='Files', exact=True).click()
        workspace = page.get_by_role('region', name='Nextcloud files')

    table = workspace.get_by_role('table')
    folder_row = table.get_by_role('row').filter(has_text='Documents')
    modified_cell = folder_row.get_by_role('cell').nth(2)
    modified_cell.click()
    playwright.expect(folder_row).to_be_visible()
    modified_cell.dblclick()

    playwright.expect(table.get_by_text('notes.txt', exact=True)).to_be_visible()
    assert queries == [(None, '/', None), (None, '/Documents', None)]


@pytest.mark.parametrize(('gallery', 'debug_notice'), [
    pytest.param(False, None, id='list-default'),
    pytest.param(True, False, id='gallery-debug-off'),
    pytest.param(False, True, id='list-debug-on'),
])
def test_picker_double_click_attaches_file(sidebar_page, gallery, debug_notice):
    """Attach the original file and show the limit and handoff notice only in debug mode."""
    page, _ = sidebar_page
    requested_paths = []

    def serve_attachment(route: 'playwright.Route') -> None:
        """Record the selected file and return its original bytes."""
        requested_paths.append(parse_qs(urlsplit(route.request.url).query)['path'][0])
        route.fulfill(body=b'example', content_type='application/octet-stream')

    page.route(BASE + '/SOGo/files-api/attachment?*', serve_attachment)
    if debug_notice is not None:
        page.route(BASE + '/SOGo/files-api/status', lambda route: route.fulfill(json={
            'connected': True, 'account': 'alice', 'attachmentMaxBytes': 1024,
            'attachmentDebugNotice': debug_notice,
        }))
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("(draft) => draft.style.display = 'block'")
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    if gallery:
        picker.get_by_role('button', name='Gallery view').click()

    file_name = picker.get_by_text('root.txt', exact=True)
    playwright.expect(file_name).to_be_visible()
    limit = picker.get_by_text('Attachment limit: 1.0 KiB per file', exact=True)
    if debug_notice:
        playwright.expect(limit).to_be_visible()
    else:
        playwright.expect(limit).to_have_count(0)
        playwright.expect(picker.locator('.sf-controls')).to_be_hidden()
    file_name.click()
    playwright.expect(picker).to_be_visible()
    assert not requested_paths
    file_name.dblclick()

    playwright.expect(picker).to_have_count(0)
    playwright.expect(draft.locator('#attached > div')).to_have_text('root.txt:7')
    notice = draft.get_by_text('File handed to SOGo.', exact=False)
    if debug_notice:
        playwright.expect(notice).to_be_visible()
    else:
        playwright.expect(notice).to_have_count(0)
    assert requested_paths == ['/root.txt']


@pytest.mark.parametrize('picker', [False, True], ids=['files', 'picker'])
def test_list_sorting_keeps_folders_first(sidebar_page, picker):
    """Sort from all three List headings while preserving Gallery order and keyboard focus."""
    page, queries = sidebar_page
    entries = [
        {**listing_item('/file10.txt'), 'size': 2, 'modified': '2026-12-12T10:00:00Z'},
        {**listing_item('/Zoo', directory=True), 'modified': '2026-12-09T10:00:00Z'},
        {**listing_item('/unknown.txt'), 'size': None, 'modified': 'unknown'},
        {**listing_item('/alpha.txt'), 'size': 0, 'modified': '2026-12-10T10:00:00Z'},
        {**listing_item('/Archive', directory=True), 'modified': '2026-12-11T10:00:00Z'},
        {**listing_item('/file2.txt'), 'size': 1024, 'modified': '2026-12-08T10:00:00Z'},
    ]

    def serve_listing(route: 'playwright.Route') -> None:
        """Return the same unsorted fixture for each layout."""
        queries.append(parse_qs(urlsplit(route.request.url).query)['path'][0])
        route.fulfill(json={'path': '/', 'items': entries})

    page.route(BASE + '/SOGo/files-api/list?*', serve_listing)
    page.set_viewport_size({'width': 390, 'height': 850})
    page.goto(BASE + '/Mail')
    if picker:
        page.locator('#mailEditor').evaluate("draft => { draft.style.display = 'block'; draft.style.width = '370px'; }")
        page.get_by_role('button', name='Attach from Files').click()
        workspace = page.get_by_role('dialog', name='Attach from Nextcloud')
    else:
        page.get_by_role('button', name='Files', exact=True).click()
        workspace = page.get_by_role('region', name='Nextcloud files')

    table = workspace.get_by_role('table')
    names = table.locator('tbody :is(.sf-name, .sf-filename)')
    name_header = table.get_by_role('columnheader', name='Name')
    playwright.expect(name_header).to_have_attribute('aria-sort', 'ascending')
    playwright.expect(names).to_have_text(['Archive', 'Zoo', 'alpha.txt', 'file2.txt', 'file10.txt', 'unknown.txt'])
    name_header.get_by_role('button').press('Enter')
    playwright.expect(names).to_have_text(['Zoo', 'Archive', 'unknown.txt', 'file10.txt', 'file2.txt', 'alpha.txt'])

    size_header = table.get_by_role('columnheader', name='Size')
    size_header.get_by_role('button').click()
    playwright.expect(names).to_have_text(['Archive', 'Zoo', 'alpha.txt', 'file10.txt', 'file2.txt', 'unknown.txt'])
    size_header.get_by_role('button').click()
    playwright.expect(names).to_have_text(['Archive', 'Zoo', 'file2.txt', 'file10.txt', 'alpha.txt', 'unknown.txt'])

    date_header = table.get_by_role('columnheader', name='Modified')
    date_heading = date_header.get_by_role('button')
    date_heading.press('Enter')
    playwright.expect(names).to_have_text(['Zoo', 'Archive', 'file2.txt', 'alpha.txt', 'file10.txt', 'unknown.txt'])
    date_heading.press('Space')
    playwright.expect(date_heading).to_be_focused()
    playwright.expect(date_header).to_have_attribute('aria-sort', 'descending')
    playwright.expect(table.locator('[aria-sort]')).to_have_count(1)
    newest_first = ['Archive', 'Zoo', 'file10.txt', 'alpha.txt', 'file2.txt', 'unknown.txt']
    playwright.expect(names).to_have_text(newest_first)

    workspace.get_by_role('button', name='Gallery view').click()
    playwright.expect(date_heading).to_have_count(0)
    playwright.expect(workspace.locator('.sf-gallery-name')).to_have_text([entry['name'] for entry in entries])
    workspace.get_by_role('button', name='List view').click()
    playwright.expect(names).to_have_text(newest_first)
    assert queries == ['/']


def test_files_gallery_switch_renders_thumbnails_without_reloading_the_folder(sidebar_page):
    """Keep the current folder and its actions available in both layouts."""
    page, queries = sidebar_page
    requested_thumbnails = []
    photo_path = '/Documents/photo & layout.png'
    pdf_path = '/Documents/brief.pdf'

    def serve_thumbnail(route: 'playwright.Route') -> None:
        """Return a photo thumbnail and reject all other thumbnail requests."""
        request = urlsplit(route.request.url)
        path = parse_qs(request.query)['path'][0]
        requested_thumbnails.append(path)
        if path == photo_path:
            route.fulfill(body=THUMBNAIL_PNG, content_type='image/png')
        else:
            route.fulfill(status=404)

    page.route(BASE + '/SOGo/files-api/thumbnail?*', serve_thumbnail)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    layout = workspace.get_by_role('group', name='File layout')
    list_view = layout.get_by_role('button', name='List view')
    gallery_view = layout.get_by_role('button', name='Gallery view')
    table = workspace.get_by_role('table')
    gallery = workspace.get_by_role('list', name='Files gallery')

    table.get_by_role('button', name='Documents', exact=True).click()
    playwright.expect(table.get_by_text('photo & layout.png', exact=True)).to_be_visible()
    playwright.expect(list_view).to_have_attribute('aria-pressed', 'true')
    playwright.expect(gallery_view).to_have_attribute('aria-pressed', 'false')
    playwright.expect(gallery).to_have_count(0)
    assert requested_thumbnails == []

    gallery_view.press('Enter')

    playwright.expect(gallery_view).to_be_focused()
    playwright.expect(gallery_view).to_have_attribute('aria-pressed', 'true')
    playwright.expect(list_view).to_have_attribute('aria-pressed', 'false')
    playwright.expect(table).to_be_hidden()
    cards = gallery.get_by_role('listitem')
    playwright.expect(cards).to_have_count(4)
    first, second = cards.nth(0).bounding_box(), cards.nth(1).bounding_box()
    assert first['y'] == pytest.approx(second['y'], abs=1)
    assert first['x'] + first['width'] <= second['x']
    photo = gallery.get_by_role('listitem').filter(has_text='photo & layout.png')
    image = photo.locator('img')
    playwright.expect(image).to_be_visible()
    playwright.expect(image).to_have_attribute('alt', '')
    playwright.expect(image).to_have_attribute('loading', 'lazy')
    playwright.expect(photo.locator('.sf-gallery-art svg')).to_be_hidden()
    assert image.evaluate('(image) => image.naturalWidth') == 2

    pdf = gallery.get_by_role('listitem').filter(has_text='brief.pdf')
    playwright.expect(pdf.locator('img')).to_have_count(0)
    playwright.expect(pdf.locator('.sf-gallery-art svg')).to_be_visible()
    assert sorted(requested_thumbnails) == [pdf_path, photo_path]
    for card, path in ((photo, photo_path), (pdf, pdf_path)):
        download = card.get_by_role('link', name='Download')
        share = card.get_by_role('button', name='Share link')
        actions = card.locator('.sf-gallery-actions')
        open_cloud = card.get_by_role('link', name='Open in Nextcloud', exact=True)
        send = card.get_by_role('button', name='Send by email', exact=True)
        for control in (download, open_cloud, share, send):
            playwright.expect(control).to_have_text('')
            playwright.expect(control.locator('svg')).to_have_attribute('aria-hidden', 'true')
        assert parse_qs(urlsplit(download.get_attribute('href')).query)['path'] == [path]
        gallery_view.hover()
        playwright.expect(actions).to_have_css('opacity', '0')
        card.hover()
        playwright.expect(actions).to_have_css('opacity', '1')
        art_box = card.locator('.sf-gallery-art').bounding_box()
        download_box = download.bounding_box()
        boxes = [download_box, open_cloud.bounding_box(), share.bounding_box(), send.bounding_box()]
        left = min(box['x'] for box in boxes)
        right = max(box['x'] + box['width'] for box in boxes)
        assert (left + right) / 2 == pytest.approx(
            art_box['x'] + art_box['width'] / 2, abs=1
        )
        assert download_box['y'] + download_box['height'] / 2 == pytest.approx(
            art_box['y'] + art_box['height'] / 2, abs=1
        )
        gallery_view.hover()
        download.focus()
        playwright.expect(actions).to_have_css('opacity', '1')
        gallery_view.focus()
    assert queries == [(None, '/', None), (None, '/Documents', None)]

    archive = gallery.get_by_role('button', name='Archive', exact=True)
    archive.get_by_text('Archive', exact=True).click()
    playwright.expect(gallery.get_by_text('old.txt', exact=True)).to_be_visible()
    playwright.expect(gallery_view).to_have_attribute('aria-pressed', 'true')
    list_view.click()
    playwright.expect(table.get_by_text('old.txt', exact=True)).to_be_visible()
    playwright.expect(list_view).to_have_attribute('aria-pressed', 'true')
    playwright.expect(gallery).to_be_hidden()
    assert queries == [(None, '/', None), (None, '/Documents', None), (None, '/Documents/Archive', None)]


def test_gallery_preference_survives_the_tags_index(sidebar_page):
    """Use the Tags index normally and resume Gallery for tagged files."""
    page, queries = sidebar_page
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    layout = workspace.get_by_role('group', name='File layout')
    gallery_view = layout.get_by_role('button', name='Gallery view')
    gallery = workspace.get_by_role('list', name='Files gallery')
    gallery_view.click()
    playwright.expect(gallery.get_by_text('root.txt', exact=True)).to_be_visible()

    workspace.get_by_role('navigation', name='Files views').get_by_role('button', name='Tags', exact=True).click()
    tag = workspace.get_by_role('button', name='Customer work', exact=True)
    playwright.expect(tag).to_be_visible()
    playwright.expect(layout).to_be_hidden()
    playwright.expect(gallery).to_be_hidden()
    tag.click()

    playwright.expect(gallery.get_by_text('tagged.txt', exact=True)).to_be_visible()
    playwright.expect(gallery_view).to_have_attribute('aria-pressed', 'true')
    assert queries == [(None, '/', None), ('tags', '/', None), ('tags', '/', '42')]


@pytest.mark.parametrize('native_drop', [True, False], ids=['native-drop', 'file-input'])
def test_attachment_picker_gallery_attaches_original_file(sidebar_page, native_drop):
    """Keep attaching original Gallery files to one draft in either uploader."""
    page, queries = sidebar_page
    original = b'fixture proof'
    photo_path = '/Documents/photo & layout.png'

    def serve_attachment(route: 'playwright.Route') -> None:
        """Send the original bytes only for the selected file."""
        assert parse_qs(urlsplit(route.request.url).query)['path'] == [photo_path]
        route.fulfill(body=original, content_type='application/octet-stream')

    page.route(BASE + '/SOGo/files-api/attachment?*', serve_attachment)
    page.route(BASE + '/SOGo/files-api/thumbnail?*',
               lambda route: route.fulfill(body=THUMBNAIL_PNG, content_type='image/png'))
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("""(draft, nativeDrop) => {
      draft.style.display = 'block';
      if (nativeDrop) {
        draft.setAttribute('nv-file-drop', 'nv-file-drop');
        draft.setAttribute('uploader', 'editor.uploader');
      }
    }""", native_drop)
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    layout = picker.get_by_role('group', name='File layout')
    list_view = layout.get_by_role('button', name='List view')
    gallery_view = layout.get_by_role('button', name='Gallery view')
    playwright.expect(list_view).to_have_attribute('aria-pressed', 'true')
    gallery_view.click()
    gallery = picker.get_by_role('list', name='Files gallery')
    photo = gallery.get_by_role('listitem').filter(has_text='photo & layout.png')
    expected = []
    for selection in range(2):
        if selection:
            draft.get_by_role('button', name='Attach from Files').click()
        playwright.expect(gallery.get_by_text('root.txt', exact=True)).to_be_visible()
        playwright.expect(gallery_view).to_have_attribute('aria-pressed', 'true')
        gallery.get_by_role('button', name='Documents', exact=True).click()
        playwright.expect(photo.get_by_role('link', name='Download')).to_be_visible()
        playwright.expect(photo.get_by_role('button', name='Share link')).to_have_count(0)
        playwright.expect(photo.get_by_role('button', name='Send by email')).to_have_count(0)
        photo.get_by_role('button', name='Attach', exact=True).click()
        expected.append(f'photo & layout.png:{len(original)}')
        playwright.expect(picker).to_have_count(0)
        playwright.expect(draft.locator('#attached > div')).to_have_text(expected)

    assert queries == [(None, '/', None), (None, '/Documents', None)] * 2


def test_files_replaces_settings_header_below_the_module_row(sidebar_page):
    """Reopen Files from Settings without leaving the native account header exposed."""
    page, _ = sidebar_page
    page.goto(BASE + '/Mail')
    files_tab = page.get_by_role('button', name='Files', exact=True)
    workspace = page.get_by_role('region', name='Nextcloud files')
    native_sidebar = page.locator('md-sidenav.md-sidenav-left')
    files_tab.click()
    playwright.expect(native_sidebar).to_have_attribute('inert', '')
    workspace.get_by_role('link', name='Preferences').click()
    playwright.expect(page).to_have_url(BASE + '/Preferences')
    assert page.locator('.fixture-toolbar').bounding_box()['height'] == 128

    files_tab.click()

    playwright.expect(workspace.get_by_text('Alice', exact=True)).to_be_visible()
    playwright.expect(native_sidebar).to_have_attribute('inert', '')
    button_row = page.locator('.sg-toolbar-group-last').bounding_box()
    assert workspace.bounding_box()['y'] == button_row['y'] + button_row['height']

    playwright.expect(workspace.get_by_role('button', name='Close')).to_have_count(0)
    files_tab.click()
    playwright.expect(native_sidebar).not_to_have_attribute('inert', '')
    playwright.expect(workspace).to_have_count(0)


def test_files_takes_over_active_tab_from_mail(sidebar_page):
    """Use Files as the current tab and restore Mail with its existing view state."""
    page, _ = sidebar_page
    page.goto(BASE + '/Mail')
    page.evaluate("document.querySelector('main').dataset.mailState = 'preserved'")
    mail_tab = page.get_by_role('link', name='Mail')
    files_tab = page.get_by_role('button', name='Files', exact=True)
    playwright.expect(mail_tab).to_have_attribute('disabled', 'disabled')

    files_tab.click()

    playwright.expect(files_tab).to_have_attribute('aria-current', 'page')
    playwright.expect(files_tab).to_have_css('opacity', '0.3')
    playwright.expect(mail_tab).to_be_enabled()
    playwright.expect(mail_tab).to_have_css('color', 'rgb(240, 244, 244)')
    assert mail_tab.evaluate('(link) => link.tabIndex') == 0
    mail_tab.press('Enter')

    playwright.expect(page.get_by_role('region', name='Nextcloud files')).to_have_count(0)
    playwright.expect(page).to_have_url(BASE + '/Mail')
    playwright.expect(mail_tab).to_have_attribute('disabled', 'disabled')
    playwright.expect(mail_tab).to_have_attribute('tabindex', '-1')
    playwright.expect(files_tab).not_to_have_attribute('aria-current', 'page')
    playwright.expect(page.locator('main')).to_have_attribute('data-mail-state', 'preserved')


def test_files_sidebar_navigates_views(sidebar_page):
    """Browse every Files view, keep Personal filtering, and open a mounted team folder."""
    page, queries = sidebar_page
    page.goto(BASE + '/')
    page.add_style_tag(content='md-sidenav.md-sidenav-left { display: block; width: 332px; }')
    files_tab = page.get_by_role('button', name='Files', exact=True)
    playwright.expect(files_tab).to_have_text('')
    nextcloud_icon = files_tab.locator('svg.sf-nextcloud-icon')
    playwright.expect(nextcloud_icon).to_be_visible()
    playwright.expect(nextcloud_icon).to_have_attribute('aria-hidden', 'true')
    files_tab.click()
    views = page.get_by_role('navigation', name='Files views')
    table = page.get_by_role('table')
    playwright.expect(table.get_by_text('root.txt')).to_be_visible()
    playwright.expect(views.get_by_role('button')).to_have_text([
        'All files', 'Personal files', 'Recent', 'Favorites', 'Shares', 'Team folders', 'Tags', 'Folder tree',
    ])
    all_files = views.get_by_role('button', name='All files')
    playwright.expect(all_files).to_have_attribute('aria-current', 'page')
    sidebar = page.locator('.sf-sidebar')
    assert sidebar.bounding_box()['width'] == pytest.approx(332, abs=1)
    playwright.expect(sidebar).to_have_css('background-color', 'rgb(215, 218, 223)')
    account = sidebar.locator('.sf-sidebar-account')
    playwright.expect(account.get_by_text('alice@sogo.test', exact=True)).to_be_visible()
    playwright.expect(account).to_have_css('background-color', 'rgb(70, 127, 134)')
    playwright.expect(all_files).to_have_css('background-color', 'rgb(249, 251, 253)')

    personal = views.get_by_role('button', name='Personal files')
    personal.click()
    playwright.expect(personal).to_have_attribute('aria-current', 'page')
    table.get_by_role('button', name='Documents', exact=True).click()
    playwright.expect(table.get_by_text('personal.txt')).to_be_visible()
    assert queries[-1] == ('personal', '/Documents', None)

    for label, view, expected in (
        ('Recent', 'recent', 'recent.txt'),
        ('Favorites', 'favorites', 'favorite.txt'),
    ):
        view_button = views.get_by_role('button', name=label)
        view_button.click()
        playwright.expect(view_button).to_have_attribute('aria-current', 'page')
        playwright.expect(table.get_by_text(expected)).to_be_visible()
        assert queries[-1] == (view, '/', None)

    shares = views.get_by_role('button', name='Shares', exact=True)
    playwright.expect(shares).to_have_attribute('aria-expanded', 'false')
    shares.click()
    playwright.expect(shares).to_have_attribute('aria-expanded', 'true')
    for label, view, expected in (
        ('Shared with you', 'shared-with-you', 'received.txt'),
        ('Shared by you', 'shared-by-you', 'sent.txt'),
        ('Shared by link', 'shared-by-link', 'public.txt'),
    ):
        views.get_by_role('button', name=label, exact=True).click()
        playwright.expect(table.get_by_text(expected)).to_be_visible()
        assert queries[-1] == (view, '/', None)

    views.get_by_role('button', name='Team folders').click()
    team_folder = table.get_by_role('button', name='Team Space', exact=True)
    playwright.expect(team_folder).to_be_visible()
    assert queries[-1] == ('team-folders', '/', None)
    team_folder.click()
    playwright.expect(table.get_by_text('team-notes.txt')).to_be_visible()
    assert queries[-1] == (None, '/Team Space', None)

    views.get_by_role('button', name='Tags', exact=True).click()
    tag = page.get_by_role('button', name='Customer work', exact=True)
    playwright.expect(tag).to_be_visible()
    assert queries[-1] == ('tags', '/', None)
    tag.click()
    playwright.expect(table.get_by_text('tagged.txt')).to_be_visible()
    assert queries[-1] == ('tags', '/', '42')
    table.get_by_role('button', name='More actions for tagged.txt').click()
    download = page.get_by_role('menu', name='Actions for tagged.txt').get_by_role('menuitem', name='Download')
    assert parse_qs(urlsplit(download.get_attribute('href')).query)['path'] == ['/Documents/tagged.txt']


def test_files_sidebar_loads_tree_branches_on_demand(sidebar_page):
    """Fetch children only when a tree branch expands and open folders by canonical path."""
    page, queries = sidebar_page
    page.goto(BASE + '/')
    page.get_by_role('button', name='Files', exact=True).click()
    views = page.get_by_role('navigation', name='Files views')
    playwright.expect(page.get_by_role('table').get_by_text('root.txt')).to_be_visible()
    assert queries == [(None, '/', None)]

    tree = views.get_by_role('button', name='Folder tree')
    playwright.expect(tree).to_have_attribute('aria-expanded', 'false')
    tree.click()
    playwright.expect(tree).to_have_attribute('aria-expanded', 'true')
    expand = views.get_by_role('button', name='Expand Documents')
    playwright.expect(expand).to_be_visible()
    playwright.expect(views.get_by_text('root.txt')).to_have_count(0)
    assert (None, '/Documents', None) not in queries

    expand.click()
    archive = views.get_by_role('button', name='Archive', exact=True)
    playwright.expect(archive).to_be_visible()
    playwright.expect(views.get_by_text('notes.txt')).to_have_count(0)
    assert queries[-1] == (None, '/Documents', None)
    assert (None, '/Documents/Archive', None) not in queries

    archive.click()
    playwright.expect(page.get_by_role('table').get_by_text('old.txt')).to_be_visible()
    assert queries[-1] == (None, '/Documents/Archive', None)
    views.get_by_role('button', name='Collapse Documents').click()
    playwright.expect(archive).to_be_hidden()


def test_files_sidebar_can_be_toggled_on_mobile(sidebar_page):
    """Open the narrow sidebar, select a view, and return focus when Files closes."""
    page, _ = sidebar_page
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(BASE + '/')
    files = page.get_by_role('button', name='Files', exact=True)
    files.click()
    toggle = page.get_by_role('button', name='Browse file views')
    views = page.get_by_role('navigation', name='Files views')
    playwright.expect(toggle).to_have_attribute('aria-expanded', 'false')
    playwright.expect(views).to_be_hidden()
    toggle.click()
    playwright.expect(toggle).to_have_attribute('aria-expanded', 'true')
    views.get_by_role('button', name='Favorites').click()
    playwright.expect(page.get_by_role('table').get_by_text('favorite.txt')).to_be_visible()
    playwright.expect(toggle).to_have_attribute('aria-expanded', 'false')
    playwright.expect(views).to_be_hidden()
    page.keyboard.press('Escape')
    playwright.expect(files).to_be_focused()
    playwright.expect(files).to_have_attribute('aria-expanded', 'false')


def test_filename_search_scope_and_clear_restore_personal_folder(sidebar_page) -> None:
    """Distinguish duplicate names, narrow to the open folder and restore its filtered view."""
    page, queries = sidebar_page
    searches = []
    matches = ['/Documents/Archive/notes.txt', '/Team Space/notes.txt']

    def serve_search(route: 'playwright.Route') -> None:
        """Return the matching files under the requested subtree."""
        query = parse_qs(urlsplit(route.request.url).query)
        path = query['path'][0]
        searches.append((query['q'][0], path))
        items = [listing_item(name) for name in matches if name.startswith(path.rstrip('/') + '/')]
        route.fulfill(json={'path': path, 'items': items, 'page': 1, 'hasNext': False})

    page.route(BASE + '/SOGo/files-api/search?*', serve_search)
    page.goto(BASE + '/')
    page.get_by_role('button', name='Files', exact=True).click()
    workspace = page.get_by_role('region', name='Nextcloud files')
    personal = workspace.get_by_role('navigation', name='Files views').get_by_role(
        'button', name='Personal files', exact=True,
    )
    playwright.expect(workspace.get_by_text('root.txt', exact=True)).to_be_visible()
    personal.click()
    table = workspace.get_by_role('table')
    table.get_by_role('button', name='Documents', exact=True).click()
    playwright.expect(table.get_by_text('personal.txt')).to_be_visible()
    search = workspace.get_by_role('searchbox', name='Search files')
    toggle = workspace.get_by_role('button', name='Search files')
    playwright.expect(search).to_be_hidden()
    toggle.click()
    playwright.expect(search).to_be_focused()
    playwright.expect(workspace.get_by_role('navigation', name='File path')).to_be_hidden()
    search.press_sequentially('notes')
    rows = table.get_by_role('row').filter(has_text='notes.txt')
    playwright.expect(rows).to_have_count(2)
    playwright.expect(rows.filter(has_text='/Team Space')).to_have_count(1)
    workspace.get_by_role('combobox', name='Search scope').select_option('folder')
    playwright.expect(rows).to_have_count(1)
    playwright.expect(rows).to_contain_text('/Documents/Archive')
    assert searches == [('notes', '/'), ('notes', '/Documents')]
    playwright.expect(workspace.get_by_role('button', name='Upload files')).to_be_hidden()
    playwright.expect(workspace.get_by_role('button', name='New folder')).to_be_hidden()
    more = rows.get_by_role('button', name='More actions for notes.txt')
    more.press('Enter')
    menu = workspace.get_by_role('menu', name='Actions for notes.txt')
    download = menu.get_by_role('menuitem', name='Download').get_attribute('href')
    assert parse_qs(urlsplit(download).query)['path'] == [matches[0]]
    menu.get_by_role('menuitem', name='Share link').click()
    dialog = page.get_by_role('dialog', name='Share link', exact=True)
    playwright.expect(dialog).to_be_visible()
    page.keyboard.press('Escape')
    playwright.expect(more).to_be_focused()
    playwright.expect(search).to_have_value('notes')

    workspace.get_by_role('button', name='Back to browsing').click()
    playwright.expect(search).to_be_hidden()
    playwright.expect(toggle).to_be_focused()
    playwright.expect(table.get_by_text('personal.txt')).to_be_visible()
    playwright.expect(personal).to_have_attribute('aria-current', 'page')
    playwright.expect(workspace.get_by_role('button', name='Upload files')).to_be_enabled()
    playwright.expect(workspace.get_by_role('button', name='New folder')).to_be_enabled()
    assert queries[-1] == ('personal', '/Documents', None)


@pytest.mark.parametrize('gallery', [False, True], ids=['list', 'gallery'])
def test_attachment_picker_search_attaches_nested_result(sidebar_page, gallery: bool) -> None:
    """Keep the original file path through query encoding, layout changes and attachment."""
    page, _ = sidebar_page
    path = '/Documents/proof & layout.png'
    requests = []

    def serve_result(route: 'playwright.Route') -> None:
        """Record the query parameters for each stage of the picker workflow."""
        url = urlsplit(route.request.url)
        endpoint = url.path.rsplit('/', 1)[-1]
        params = parse_qs(url.query)
        requests.append((endpoint, params))
        if endpoint == 'search':
            route.fulfill(json={'path': '/', 'items': [listing_item(path)], 'page': 1, 'hasNext': False})
        else:
            route.fulfill(body=THUMBNAIL_PNG, content_type='image/png')

    page.route(BASE + '/SOGo/files-api/thumbnail?*',
               lambda route: route.fulfill(body=THUMBNAIL_PNG, content_type='image/png'))
    for endpoint in ('search', 'attachment'):
        page.route(f'{BASE}/SOGo/files-api/{endpoint}?*', serve_result)
    page.goto(BASE + '/Mail')
    draft = page.locator('#mailEditor')
    draft.evaluate("(draft) => draft.style.display = 'block'")
    draft.get_by_role('button', name='Attach from Files').click()
    picker = draft.get_by_role('dialog', name='Attach from Nextcloud')
    toggle = picker.get_by_role('button', name='Search files')
    search = picker.get_by_role('searchbox', name='Search files')
    playwright.expect(search).to_be_hidden()
    toggle.click()
    playwright.expect(search).to_be_focused()
    search.press('Escape')
    playwright.expect(toggle).to_be_focused()
    toggle.press('Enter')
    search.fill('proof & layout')
    row = picker.get_by_role('row').filter(has_text='proof & layout.png')
    playwright.expect(row).to_contain_text('/Documents')
    if gallery:
        picker.get_by_role('button', name='Gallery view').click()
        cards = picker.get_by_role('list', name='Files gallery')
        card = cards.get_by_role('listitem').filter(has_text='proof & layout.png')
        playwright.expect(card.get_by_text('/Documents', exact=True)).to_be_visible()
        card.get_by_role('button', name='Attach', exact=True).click()
    else:
        row.get_by_role('button', name='More actions for proof & layout.png').click()
        picker.get_by_role('menuitem', name='Attach', exact=True).click()
    playwright.expect(draft.locator('#attached > div')).to_have_text(f'proof & layout.png:{len(THUMBNAIL_PNG)}')
    playwright.expect(picker).to_have_count(0)
    assert requests == [
        ('search', {'q': ['proof & layout'], 'path': ['/']}),
        ('attachment', {'path': [path]}),
    ]


@pytest.mark.parametrize('clear', [False, True], ids=['new-query', 'clear'])
def test_obsolete_search_cannot_replace_current_listing(sidebar_page, clear: bool) -> None:
    """Ignore late search responses even when the transport disregards cancellation."""
    page, _ = sidebar_page
    page.add_init_script("""(() => {
      const request = window.fetch;
      window.fetch = (url, options) => {
        const target = new URL(url, location.href);
        if (target.pathname.endsWith('/search') && target.searchParams.get('q') === 'slow') {
          window.slowSearchSignal = options.signal;
          document.body.dataset.slowSearch = 'started';
          return new Promise(resolve => {
            window.finishSlowSearch = () => resolve(Response.json({path: '/', items: [], page: 1, hasNext: false}));
          });
        }
        return request(url, options);
      };
    })();""")
    page.route(BASE + '/SOGo/files-api/search?*',
               lambda route: route.fulfill(json={
                   'path': '/', 'items': [listing_item('/current.txt')], 'page': 1, 'hasNext': False,
               }))
    page.goto(BASE + '/')
    page.get_by_role('button', name='Files', exact=True).click()
    table = page.get_by_role('table')
    playwright.expect(table.get_by_text('root.txt')).to_be_visible()
    search = page.get_by_role('searchbox', name='Search files')
    page.get_by_role('button', name='Search files', exact=True).click()
    search.fill('slow')
    playwright.expect(page.locator('body')).to_have_attribute('data-slow-search', 'started')
    if clear:
        search.press('Escape')
        playwright.expect(search).to_be_hidden()
    else:
        search.fill('current')
    expected = table.get_by_text('root.txt' if clear else 'current.txt')
    playwright.expect(expected).to_be_visible()
    assert page.evaluate('window.slowSearchSignal.aborted')
    page.evaluate("""async () => {
      window.finishSlowSearch();
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }""")
    playwright.expect(expected).to_be_visible()


@pytest.mark.parametrize('picker', [False, True], ids=['workspace-list', 'picker-gallery'])
def test_search_pagination_preserves_layout_and_resets_on_filter_change(sidebar_page, picker: bool) -> None:
    """Page through results without changing layout or carrying an offset into a new search."""
    page, _ = sidebar_page
    searches = []

    def serve_page(route: 'playwright.Route') -> None:
        """Return 51 matches globally and a single match after narrowing the search."""
        params = parse_qs(urlsplit(route.request.url).query)
        query = params['q'][0]
        path = params['path'][0]
        number = int(params.get('page', ['1'])[0])
        searches.append((query, path, number))
        if path == '/Documents':
            files = ['/Documents/report-local.txt']
        elif query == 'report-final':
            files = ['/Team Space/report-final.txt']
        else:
            files = [f'/Team Space/report-{index:02}.txt' for index in range(1, 52)]
        end = number * 50
        route.fulfill(json={
            'path': path, 'page': number, 'hasNext': end < len(files),
            'items': [listing_item(name) for name in files[end - 50:end]],
        })

    page.route(BASE + '/SOGo/files-api/search?*', serve_page)
    page.route(BASE + '/SOGo/files-api/thumbnail?*',
               lambda route: route.fulfill(body=THUMBNAIL_PNG, content_type='image/png'))
    page.goto(BASE + '/Mail')
    if picker:
        draft = page.locator('#mailEditor')
        draft.evaluate("(draft) => draft.style.display = 'block'")
        draft.get_by_role('button', name='Attach from Files').click()
        files = draft.get_by_role('dialog', name='Attach from Nextcloud')
    else:
        page.get_by_role('button', name='Files', exact=True).click()
        files = page.get_by_role('region', name='Nextcloud files')
    files.get_by_role('button', name='Documents', exact=True).click()
    playwright.expect(files.get_by_text('notes.txt', exact=True)).to_be_visible()
    files.get_by_role('button', name='Search files', exact=True).click()
    search = files.get_by_role('searchbox', name='Search files')
    previous = files.get_by_role('button', name='Previous page', exact=True)
    following = files.get_by_role('button', name='Next page', exact=True)
    search.fill('report')
    playwright.expect(files.get_by_text('report-01.txt', exact=True)).to_be_visible()
    if picker:
        files.get_by_role('button', name='Gallery view').click()
        listing = files.get_by_role('list', name='Files gallery')
    else:
        listing = files.get_by_role('table')
    first = listing.get_by_text('report-01.txt', exact=True)
    last = listing.get_by_text('report-51.txt', exact=True)
    playwright.expect(first).to_be_visible()
    playwright.expect(listing.get_by_text('report-50.txt', exact=True)).to_have_count(1)
    playwright.expect(last).to_have_count(0)
    playwright.expect(files.get_by_text('Page 1', exact=True)).to_be_visible()
    playwright.expect(previous).to_be_disabled()
    following.click()
    playwright.expect(last).to_be_visible()
    playwright.expect(first).to_have_count(0)
    playwright.expect(files.get_by_text('Page 2', exact=True)).to_be_visible()
    playwright.expect(following).to_be_disabled()
    previous.click()
    playwright.expect(first).to_be_visible()
    playwright.expect(previous).to_be_disabled()
    following.click()
    playwright.expect(last).to_be_visible()
    if picker:
        search.fill('report-final')
        expected = 'report-final.txt'
        final_request = ('report-final', '/', 1)
    else:
        files.get_by_role('combobox', name='Search scope').select_option('folder')
        expected = 'report-local.txt'
        final_request = ('report', '/Documents', 1)
    playwright.expect(listing.get_by_text(expected, exact=True)).to_be_visible()
    playwright.expect(previous).to_be_hidden()
    playwright.expect(following).to_be_hidden()
    assert searches == [('report', '/', 1), ('report', '/', 2)] * 2 + [final_request]


def test_search_pagination_can_retry_a_failed_request(sidebar_page) -> None:
    """Keep the original results and page controls available when fetching the next page fails."""
    page, _ = sidebar_page
    requested = []

    def fail_second_page_once(route: 'playwright.Route') -> None:
        """Simulate a temporary upstream failure between two successful pages."""
        number = int(parse_qs(urlsplit(route.request.url).query).get('page', ['1'])[0])
        requested.append(number)
        if requested == [1, 2]:
            route.fulfill(status=503, json={'detail': 'Search temporarily unavailable'})
            return
        names = range(1, 51) if number == 1 else [51]
        route.fulfill(json={
            'path': '/', 'items': [listing_item(f'/note-{i}.txt') for i in names],
            'page': number, 'hasNext': number == 1,
        })

    page.route(BASE + '/SOGo/files-api/search?*', fail_second_page_once)
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    files = page.get_by_role('region', name='Nextcloud files')
    files.get_by_role('button', name='Search files', exact=True).click()
    files.get_by_role('searchbox', name='Search files').fill('note')
    following = files.get_by_role('button', name='Next page', exact=True)
    first = files.get_by_text('note-1.txt', exact=True)
    playwright.expect(first).to_be_visible()
    following.click()
    playwright.expect(files.get_by_text('Search temporarily unavailable')).to_be_visible()
    playwright.expect(first).to_be_visible()
    playwright.expect(files.get_by_text('Page 1', exact=True)).to_be_visible()
    playwright.expect(files.get_by_role('button', name='Previous page')).to_be_disabled()
    following.click()
    playwright.expect(files.get_by_text('note-51.txt', exact=True)).to_be_visible()
    playwright.expect(first).to_have_count(0)
    playwright.expect(following).to_be_disabled()
    assert requested == [1, 2, 2]


@pytest.mark.parametrize('picker', [False, True], ids=['workspace', 'picker'])
@pytest.mark.parametrize('gallery', [False, True], ids=['list', 'gallery'])
def test_open_in_nextcloud_preserves_listing_and_draft(sidebar_page, picker: bool, gallery: bool) -> None:
    """Open exact file and folder paths in an isolated tab without navigating the source."""
    page, queries = sidebar_page
    paths = ['/Documents/Budget #1 & 2 + 50%', '/Documents/Résumé & notes #2+.txt']
    items = [listing_item(paths[0], directory=True), listing_item(paths[1])]

    def serve_documents(route: 'playwright.Route') -> None:
        """Supply names with URL-sensitive characters only inside the selected folder."""
        if parse_qs(urlsplit(route.request.url).query).get('path') != ['/Documents']:
            route.fallback()
            return
        queries.append((None, '/Documents', None))
        route.fulfill(json={'path': '/Documents', 'items': items})

    page.route(BASE + '/SOGo/files-api/list?*', serve_documents)
    # A new tab's initial navigation is intercepted at context level.
    page.context.route(BASE + '/SOGo/files-api/open?*',
                       lambda route: route.fulfill(body='Opened in Nextcloud', content_type='text/html'))
    page.goto(BASE + '/Mail')
    if picker:
        draft = page.locator('#mailEditor')
        draft.evaluate("(draft) => draft.style.display = 'block'")
        draft.get_by_role('button', name='Attach from Files').click()
        files = draft.get_by_role('dialog', name='Attach from Nextcloud')
    else:
        page.get_by_role('button', name='Files', exact=True).click()
        files = page.get_by_role('region', name='Nextcloud files')
    files.get_by_role('table').get_by_role('button', name='Documents', exact=True).click()
    playwright.expect(files.get_by_text(items[0]['name'], exact=True)).to_be_visible()
    if gallery:
        files.get_by_role('button', name='Gallery view').click()
        listing = files.get_by_role('list', name='Files gallery')
    else:
        listing = files.get_by_role('table')

    for item in items:
        name = item['name']
        if gallery:
            card = listing.get_by_role('listitem').filter(has_text=name)
            card.hover()
            if item['type'] == 'directory':
                # The external link must leave the folder icon available for navigation.
                folder = card.get_by_role('button', name=name, exact=True)
                assert folder.evaluate("""button => {
                    const art = button.querySelector('.sf-gallery-art').getBoundingClientRect();
                    return button.contains(document.elementFromPoint(
                        art.left + art.width / 2, art.top + art.height / 2
                    ));
                }""")
            link = card.get_by_role('link', name='Open in Nextcloud', exact=True)
        else:
            listing.get_by_role('button', name=f'More actions for {name}', exact=True).press('Enter')
            link = files.get_by_role('menuitem', name='Open in Nextcloud', exact=True)
            if item['type'] == 'file':
                page.keyboard.press('ArrowDown')
            playwright.expect(link).to_be_focused()
        playwright.expect(link).to_have_attribute('target', '_blank')
        assert set(link.get_attribute('rel').split()) == {'noopener', 'noreferrer'}
        href = urlsplit(link.evaluate('node => node.href'))
        assert f'{href.scheme}://{href.netloc}{href.path}' == BASE + '/SOGo/files-api/open'
        assert not href.fragment
        assert parse_qs(href.query, keep_blank_values=True) == {'path': [item['path']]}
        with page.context.expect_page() as opened:
            if gallery:
                link.click()
            else:
                page.keyboard.press('Enter')
        tab = opened.value
        try:
            playwright.expect(tab.get_by_text('Opened in Nextcloud')).to_be_visible()
            assert tab.url == href.geturl()
            assert tab.evaluate('window.opener === null && document.referrer === ""')
        finally:
            tab.close()
        playwright.expect(listing.get_by_text(name, exact=True)).to_be_visible()
        if picker:
            playwright.expect(draft.locator('#attached > div')).to_have_count(0)
        assert queries == [(None, '/', None), (None, '/Documents', None)]


def open_send_dialog(page: 'playwright.Page', *, gallery: bool = False) -> 'playwright.Locator':
    """Choose a file in the workspace and open its native email options dialog."""
    page.goto(BASE + '/Mail')
    page.get_by_role('button', name='Files', exact=True).click()
    files = page.get_by_role('region', name='Nextcloud files')
    files.get_by_role('table').get_by_role('button', name='Documents', exact=True).click()
    name = 'photo & layout.png'
    playwright.expect(files.get_by_text(name, exact=True)).to_be_visible()
    if gallery:
        files.get_by_role('button', name='Gallery view').click()
        cards = files.get_by_role('list', name='Files gallery').get_by_role('listitem')
        folder = cards.filter(has_text='Archive')
        folder.hover()
        playwright.expect(folder.get_by_role('button', name='Send by email')).to_have_count(0)
        card = cards.filter(has_text=name)
        card.hover()
        card.get_by_role('button', name='Send by email', exact=True).click()
    else:
        files.get_by_role('button', name=f'More actions for {name}', exact=True).click()
        files.get_by_role('menuitem', name='Send by email', exact=True).click()
    dialog = page.get_by_role('dialog', name='Send by email', exact=True)
    playwright.expect(dialog).to_be_visible()
    return dialog


@pytest.mark.parametrize('mode', ['attachment', 'native-drop', 'link', 'oversize'])
def test_send_by_email_populates_a_new_unsent_draft(sidebar_page, mode: str) -> None:
    """Hand off original bytes or a public URL to the popup without exposing its password."""
    page, queries = sidebar_page
    path = '/Documents/photo & layout.png'
    share_url = 'https://cloud.example.test/s/share-123'
    password = 'private fixture password'
    attachments = []
    shares = []
    with_file = mode in ('attachment', 'native-drop')
    if mode == 'oversize':
        page.route(BASE + '/SOGo/files-api/status', lambda route: route.fulfill(
            json={'connected': True, 'account': 'alice', 'attachmentMaxBytes': 4}
        ))
    else:
        # The oversize case uses the native Mail toolbar link as a fallback.
        page.add_init_script("window.UserMailPath = '/Mail';")

    def serve_attachment(route: 'playwright.Route') -> None:
        """Return bytes distinguishable from the thumbnail shown in Gallery."""
        attachments.append(parse_qs(urlsplit(route.request.url).query)['path'][0])
        route.fulfill(body=b'example', content_type='application/octet-stream')

    def serve_share(route: 'playwright.Route') -> None:
        """Capture the requested expiration and password before returning the URL."""
        shares.append(route.request.post_data_json)
        route.fulfill(json={'url': share_url, 'id': '123'})

    page.route(BASE + '/SOGo/files-api/attachment?*', serve_attachment)
    page.route(BASE + '/SOGo/files-api/share', serve_share)
    page.route(BASE + '/SOGo/files-api/thumbnail?*',
               lambda route: route.fulfill(body=THUMBNAIL_PNG, content_type='image/png'))
    # Initial popup navigations bypass the original page's routes. Keep this
    # native composer separate from the hidden editor in the opener.
    popup_html = '''<!doctype html><meta charset="utf-8">
    <md-dialog id="mailEditor" style="display:block">
      <textarea class="plain-text" name="content"></textarea>
      <div class="sg-mail-editor-attachments">
        <input type="file" id="fileInput" nv-file-select="nv-file-select" uploader="editor.uploader" multiple>
      </div>
      <div id="attached"></div>
      <button type="button" id="send">Send</button>
    </md-dialog>
    <script>
      const editor = document.querySelector('#mailEditor');
      editor.querySelector('textarea').addEventListener('input', event => {
        editor.dataset.body = event.target.value;
      });
      async function recordFiles(files) {
        for (const file of files) {
          // Angular's uploader expects files created in the composer's own window.
          if (!(file instanceof File)) throw new Error('Foreign file object');
          const entry = document.createElement('div');
          entry.textContent = file.name + ':' + await file.text();
          editor.querySelector('#attached').append(entry);
        }
      }
      editor.querySelector('#fileInput').addEventListener('change', event => {
        if (!editor.hasAttribute('nv-file-drop')) recordFiles(event.target.files);
      });
      editor.addEventListener('drop', event => {
        if (event instanceof DragEvent) recordFiles(event.dataTransfer.files);
      });
      editor.querySelector('#send').addEventListener('click', () => { editor.dataset.sent = 'yes'; });
    </script>'''
    if mode == 'native-drop':
        popup_html = popup_html.replace('<md-dialog ', '<md-dialog nv-file-drop uploader="editor.uploader" ')
    page.context.route(BASE + '/Mail/UIxMailPopupView**',
                       lambda route: route.fulfill(body=popup_html, content_type='text/html'))
    dialog = open_send_dialog(page, gallery=mode == 'link')
    attachment = dialog.get_by_role('radio', name='Attachment')
    link = dialog.get_by_role('radio', name='Share link')
    if mode == 'oversize':
        playwright.expect(attachment).to_be_disabled()
        playwright.expect(link).to_be_checked()
    else:
        playwright.expect(attachment).to_be_checked()
        playwright.expect(dialog.get_by_label('Expires in days')).to_be_hidden()
        if mode == 'link':
            link.check()
    if not with_file:
        dialog.get_by_label('Expires in days').fill('12')
        dialog.get_by_label('Password (optional)').fill(password)
    assert not shares and not attachments
    with page.context.expect_page() as opened:
        dialog.get_by_role('button', name='Open draft', exact=True).click()
    popup = opened.value
    try:
        playwright.expect(popup).to_have_url(BASE + '/Mail/UIxMailPopupView#!/Mail/0/new')
        editor = popup.locator('#mailEditor')
        body = editor.locator('textarea')
        if with_file:
            playwright.expect(editor.locator('#attached > div')).to_have_text(['photo & layout.png:example'])
            playwright.expect(body).to_have_value('')
            assert attachments == [path]
            assert not shares
        else:
            playwright.expect(body).to_have_value(re.compile(re.escape(share_url)))
            value = body.input_value()
            assert password not in value
            assert value.count(share_url) == 1
            playwright.expect(editor).to_have_attribute('data-body', value)
            playwright.expect(editor.locator('#attached > div')).to_have_count(0)
            assert shares == [{'path': path, 'days': 12, 'password': password}]
            assert not attachments
        playwright.expect(dialog).to_be_hidden()
        assert editor.get_attribute('data-sent') is None
        playwright.expect(page.locator('#mailEditor #attached > div')).to_have_count(0)
        assert queries == [(None, '/', None), (None, '/Documents', None)]
    finally:
        if not popup.is_closed():
            popup.close()


@pytest.mark.parametrize('action', ['Cancel', 'Escape', 'blocked'])
def test_send_by_email_cancellation_and_blocked_popup_avoid_writes(sidebar_page, action: str) -> None:
    """Prevent orphaned shares when the user cancels or the browser refuses the popup."""
    page, _ = sidebar_page
    requests = []
    page.on('request', lambda request: requests.append(request.url)
            if urlsplit(request.url).path in ('/SOGo/files-api/share', '/SOGo/files-api/attachment') else None)
    page.add_init_script("""window.open = () => {
      document.body.dataset.popupAttempted = 'yes';
      return null;
    };""")
    dialog = open_send_dialog(page)
    dialog.get_by_role('radio', name='Share link').check()
    if action == 'blocked':
        dialog.get_by_role('button', name='Open draft', exact=True).click()
        playwright.expect(page.locator('body')).to_have_attribute('data-popup-attempted', 'yes')
        playwright.expect(dialog.get_by_text('Allow pop-ups for SOGo and try again.')).to_be_visible()
        playwright.expect(dialog.get_by_role('button', name='Open draft', exact=True)).to_be_enabled()
    else:
        if action == 'Escape':
            page.keyboard.press('Escape')
        else:
            dialog.get_by_role('button', name='Cancel', exact=True).click()
        playwright.expect(dialog).to_be_hidden()
        playwright.expect(page.get_by_role('button', name='More actions for photo & layout.png')).to_be_focused()
        assert page.locator('body').get_attribute('data-popup-attempted') is None
    assert requests == []


def test_send_by_email_retains_created_link_when_popup_closes(sidebar_page) -> None:
    """Keep the one successful share available when its intended draft disappears."""
    page, _ = sidebar_page
    page.context.route(BASE + '/Mail/UIxMailPopupView**', lambda route: route.fulfill(
        body='<div id="mailEditor"><textarea class="plain-text" name="content"></textarea></div>',
        content_type='text/html',
    ))
    dialog = open_send_dialog(page)
    page.evaluate("""() => {
      const request = window.fetch;
      window.fetch = (url, options) => {
        if (url !== '/SOGo/files-api/share') return request(url, options);
        document.body.dataset.creatingShare = 'yes';
        return new Promise(resolve => {
          window.completeShare = () => resolve(Response.json({url: 'https://cloud.example.test/s/ready'}));
        });
      };
    }""")
    dialog.get_by_role('radio', name='Share link').check()
    with page.context.expect_page() as opened:
        dialog.get_by_role('button', name='Open draft').click()
    playwright.expect(page.locator('body')).to_have_attribute('data-creating-share', 'yes')
    opened.value.close()
    page.evaluate('window.completeShare()')
    playwright.expect(dialog.get_by_label('Share URL')).to_have_value('https://cloud.example.test/s/ready')
    playwright.expect(dialog.get_by_role('button', name='Copy link')).to_be_visible()
    playwright.expect(dialog.get_by_role('button', name='Open draft')).to_have_count(0)
