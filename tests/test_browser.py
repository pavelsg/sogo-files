"""Run Chromium integration tests with an offline SOGo host fixture."""
from pathlib import Path
import json
import os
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
<div class="sg-mail-editor-attachments"><input type="file" id="fileInput" nv-file-select="nv-file-select" uploader="editor.uploader"></div>
<div id="attached"></div></md-dialog>
<script src="/fixture.js"></script><script src="/static/files.js"></script></body></html>'''
FIXTURE = '''document.querySelector('#fileInput').addEventListener('change', e => {
  document.querySelector('#attached').textContent = e.target.files[0].name + ':' + e.target.files[0].size;
});'''
CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'"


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
        route.fulfill(body=document, content_type='text/html', headers={'Content-Security-Policy': CSP})
    elif path == '/fixture.js':
        route.fulfill(body=FIXTURE, content_type='application/javascript')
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
    state = {'connected': False, 'share': None, 'path': None}
    errors = []
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1200, 'height': 850})
        page.on('pageerror', lambda e: errors.append(str(e)))
        def route(r):
            """Respond to browser calls for connection, download, sharing and attachments."""
            u = urlsplit(r.request.url)
            if fulfill_host(r, u.path):
                return
            ep = u.path.removeprefix('/SOGo/files-api')
            path = parse_qs(u.query).get('path', ['/'])[0]
            if ep == '/status':
                data = {'connected':state['connected'],'account':'alice','attachmentMaxBytes':1024}
            elif ep == '/connect':
                data = {'loginUrl':'https://cloud.example.test/login/v2/flow/123','expiresIn':30}
            elif ep == '/connect/poll':
                state['connected'] = True
                data = {'connected':True}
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
        page.get_by_role('button',name='Connect Nextcloud').click()
        page.get_by_text('Open Nextcloud authorization').wait_for()
        # Mock poll completion (no actual remote authorization in this harness).
        page.get_by_role('button',name='Documents').click(timeout=10000)
        page.get_by_text('hello & world.txt', exact=True).wait_for()
        assert state['path'] == '/Documents'
        with page.expect_download() as downloaded:
            page.get_by_role('link',name='Download').click()
        assert downloaded.value.suggested_filename
        page.get_by_role('button',name='Share link').click()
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
        playwright.expect(page.get_by_role('button',name='Documents')).to_have_count(1)
        page.get_by_role('button',name='Close').click()
        page.locator('#mailEditor').evaluate("el => el.style.display='block'")
        page.get_by_role('button',name='Attach from Files').click()
        picker = page.get_by_role('dialog', name='Attach from Nextcloud')
        playwright.expect(picker).to_be_visible()
        playwright.expect(picker.get_by_role('navigation', name='Files views')).to_have_count(0)
        page.get_by_role('button',name='Documents').click()
        page.get_by_role('button',name='Attach',exact=True).click()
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
        (None, '/Documents'): [listing_item('/Documents/Archive', directory=True), listing_item('/Documents/notes.txt')],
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

    workspace.get_by_role('button', name='Close').click()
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
    table.get_by_role('button', name='Documents').click()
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
    team_folder = table.get_by_role('button', name='Team Space')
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
    download = table.get_by_role('link', name='Download')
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
