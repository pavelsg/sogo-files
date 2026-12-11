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
        def fail_share_once(route):
            """Simulate a lost confirmation after the browser submits a share."""
            if share_failure == 'connection-reset':
                route.abort('connectionreset')
            else:
                route.fulfill(status=502, content_type='text/html', body='<h1>Bad Gateway</h1>')

        page.route(BASE + '/SOGo/files-api/share', fail_share_once, times=1)
        page.get_by_role('button',name='Create link').click()
        playwright.expect(page.get_by_role('status')).to_have_text(
            'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.'
        )
        page.get_by_role('button',name='Create link').click()
        playwright.expect(page.locator('.sf-share input[type=text]')).to_have_value('https://cloud.example.test/s/share')
        assert state['share']['days'] == 7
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
            route.fulfill(json={'connected': True, 'account': 'alice', 'attachmentMaxBytes': 1024})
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
    share = actions.get_by_role('menuitem', name='Share link')
    for action in (download, share):
        icon = action.locator('svg')
        playwright.expect(icon).to_be_visible()
        playwright.expect(icon).to_have_attribute('aria-hidden', 'true')
    playwright.expect(download).to_be_focused()
    page.keyboard.press('ArrowDown')
    playwright.expect(share).to_be_focused()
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
    playwright.expect(folder_actions.get_by_role('menuitem')).to_have_text(['Share link'])


@pytest.mark.parametrize('over_limit', [False, True], ids=['attachable', 'over-limit'])
def test_picker_list_places_download_and_attach_in_overflow(sidebar_page, over_limit):
    """Keep both actions in the row menu and enforce the attachment limit."""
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
    playwright.expect(table.get_by_role('button', name='More actions for Documents')).to_have_count(0)
    more.click()
    playwright.expect(actions.get_by_role('menuitem')).to_have_text(['Download', 'Attach'])
    download = actions.get_by_role('menuitem', name='Download')
    attach = actions.get_by_role('menuitem', name='Attach')
    assert parse_qs(urlsplit(download.get_attribute('href')).query)['path'] == ['/root.txt']
    playwright.expect(download).to_be_focused()
    page.keyboard.press('ArrowDown')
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
        for control in (download, share):
            playwright.expect(control).to_have_text('')
            playwright.expect(control.locator('svg')).to_have_attribute('aria-hidden', 'true')
        assert parse_qs(urlsplit(download.get_attribute('href')).query)['path'] == [path]
        gallery_view.hover()
        playwright.expect(actions).to_have_css('opacity', '0')
        card.hover()
        playwright.expect(actions).to_have_css('opacity', '1')
        art_box = card.locator('.sf-gallery-art').bounding_box()
        download_box, share_box = download.bounding_box(), share.bounding_box()
        assert (download_box['x'] + share_box['x'] + share_box['width']) / 2 == pytest.approx(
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
