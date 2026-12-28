"""Per-book access by Cloudflare email: roles on every route, sharing and removal."""
from functools import partial
from http.server import ThreadingHTTPServer
import json
import sqlite3
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from playwright.sync_api import expect

from build_web import build
from reader_access import Access
from reader_live import Live
from reader_server import Handler
from reader_store import Store

OWNER, EDITOR, VIEWER, STRANGER = (f'{name}@example.com' for name in ('owner', 'editor', 'viewer', 'stranger'))
CHAPTERS = [{'no': 1, 'title': '开始', 'paras': ['第一段月光', '第二段月光']}, {'no': 2, 'title': '后来', 'paras': ['后来']}]
PHRASE = 'I am an idiot sandwich'


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    return build(tmp_path_factory.mktemp('access') / 'site', include_current=False)


@pytest.fixture
def app(tmp_path, site):
    """One book from before the upgrade, then access control turned on."""
    store = Store(tmp_path / 'data')
    book = store.import_entries([{'book': {'title': 'Shared', 'chapters': CHAPTERS}, 'state': {
        'drafts': {'1': 'The moon rose.'}, 'times': {'1': 60000}, 'commentAuthor': 'Private Name'}}])[0]
    access = Access(store, ' Owner@Example.com ')
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(
        Handler, store=store, live=Live(), access=access, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'

    def call(method, path, email=None, data=None):
        headers = {'Content-Type': 'application/json'}
        if email:
            headers['Cf-Access-Authenticated-User-Email'] = email
        request = Request(base + path, method=method, headers=headers,
                          data=None if data is None else json.dumps(data).encode())
        try:
            with urlopen(request, timeout=30) as response:
                body = response.read()
                status = response.status
        except HTTPError as error:
            body, status = error.read(), error.code
        try:
            return status, json.loads(body)
        except ValueError:
            return status, body.decode('utf-8', 'replace')

    app = type('App', (), {})()
    app.store, app.base, app.call, app.id = store, base, call, book['id']
    app.api = f'/api/books/{app.id}'
    app.share = lambda email, role, by=OWNER, id=app.id: call('PUT', f'/api/books/{id}/members', by, {'email': email, 'role': role})
    app.people = lambda id=app.id: {m['email']: m['role'] for m in call('GET', f'/api/books/{id}/members', OWNER)[1]}
    assert app.share(EDITOR, 'editor')[0] == app.share(VIEWER, 'viewer')[0] == 200
    yield app
    server.shutdown()
    server.server_close()


def change(text, base='The moon rose.', id='save', chapter='1'):
    part = lambda drafts: {'drafts': drafts, 'italics': [], 'offsets': 0, 'alignmentGroups': {}}
    return {'id': id, 'session': 's', 'chapter': chapter, 'asOwner': False,
            'changes': {'chapters': {chapter: {'base': part(base), 'value': part(text)}}}}


def test_every_route_for_every_role(app):
    state = app.call('GET', app.api + '/state', OWNER)[1]
    volumes = {'volumes': {'1': '', '2': ''}, 'expectedRevision': -1}
    live = app.api + '/live?session=x&wait=0'
    # 409 and 400 mean the request got past the role check.
    routes = [
        # method, path, body, editor, viewer
        ('GET', f'/books/{app.id}/draft', None, 200, 200),
        ('GET', f'/books/{app.id}/review', None, 200, 200),
        ('GET', app.api, None, 200, 200),
        ('GET', app.api + '/state', None, 200, 200),
        ('GET', app.api + '/bundle', None, 200, 200),
        ('GET', live, None, 200, 200),
        ('GET', app.api + '/members', None, 200, 403),
        ('PUT', app.api + '/members', {'email': 'bad', 'role': 'viewer'}, 400, 403),
        ('PUT', app.api + '/changes', change('The moon rose!'), 200, 403),
        ('PUT', app.api + '/state', {'state': state, 'expectedRevision': -1}, 409, 403),
        ('PUT', app.api + '/volumes', volumes, 409, 403),
        ('PUT', app.api + '/chapter-import', {'preview': {'chapters': CHAPTERS}, 'expectedRevision': -1}, 409, 403),
        ('PUT', app.api + '/illustration', {'illustration': None}, 200, 403),
        ('PUT', app.api + '/icon', {'icon': None}, 200, 403),
        ('PUT', app.api + '/take', {'session': 'x', 'chapter': '1', 'revision': 0}, 200, 403),
        ('PUT', app.api + '/release', {'session': 'x', 'chapter': '1'}, 200, 403),
        ('DELETE', app.api, {'confirmation': PHRASE, 'expectedRevision': -1}, 409, 403),
        ('POST', app.api + '/leave', {'session': 'left'}, 200, 200),
    ]
    before = app.store.entries()
    for method, path, body, editor, viewer in routes:
        assert app.call(method, path, VIEWER, body)[0] == viewer, (method, path)
        assert app.call(method, path, STRANGER, body)[0] == 404, (method, path)
        assert app.call(method, path, None, body)[0] == 403, (method, path)
    assert app.store.entries() == before
    for method, path, body, editor, viewer in routes:
        assert app.call(method, path, EDITOR, body)[0] == editor, (method, path)


def test_library_routes_and_sign_in(app):
    titles = lambda email: [(book['title'], book['role']) for book in app.call('GET', '/api/books', email)[1]]
    assert titles(OWNER) == titles(EDITOR) == [('Shared', 'editor')]
    assert titles(VIEWER) == [('Shared', 'viewer')]
    assert titles(STRANGER) == []
    for method, path, body in (('GET', '/api/export', None), ('POST', '/api/backup', {})):
        assert app.call(method, path, OWNER, body)[0] == 200
        assert app.call(method, path, EDITOR, body)[0] == 403
    assert app.call('GET', '/api/status')[0] == 200
    for path in ('/', '/index.html', '/library.js', '/api/books', '/api/me', '/api/export', '/nothing'):
        assert app.call('GET', path)[0] == 403, path
        assert app.call('HEAD', path)[0] == 403, path
    for body, path in (({'books': []}, '/api/import'), ({}, '/api/preview'), ({}, '/api/backup')):
        assert app.call('POST', path, None, body)[0] == 403
    for path in ('/current-book.json', '/%63urrent-book.json', '/legacy/index.html'):
        assert app.call('GET', path, OWNER)[0] == 404
    assert app.call('GET', '/api/me', ' EDITOR@example.com')[1] == {'access': True, 'email': EDITOR, 'owner': False}


def test_viewers_do_not_receive_other_peoples_details(app):
    live = lambda session: app.call('GET', f'{app.api}/live?wait=0&session={session}&revision=0', VIEWER)[1]
    live('a')
    app.call('PUT', app.api + '/changes', EDITOR, {**change('The moon rose!'), 'changes': {
        **change('The moon rose!')['changes'], 'personal': {'times': {'1': 5}, 'commentAuthor': 'Secret'}}})
    assert EDITOR in json.dumps(app.call('GET', app.api + '/state', OWNER)[1])
    replies = [app.call('GET', app.api + part, VIEWER)[1] for part in ('/state', '/bundle')] + [live('b')]
    state = app.call('GET', app.api + '/state', OWNER)[1]
    app.call('PUT', app.api + '/state', OWNER, {'state': state, 'expectedRevision': state['revision']})
    replies.append(live('c'))
    assert replies[2]['updates']['chapters'] and replies[3]['state']['drafts']
    for reply in replies:
        text = json.dumps({key: value for key, value in reply.items() if key != 'email'})
        assert not any(secret in text for secret in (OWNER, EDITOR, 'Private Name', 'Secret', '60000')), text


def test_sharing_rules(app):
    status, error = app.share(OWNER, None, by=EDITOR)
    assert status == 400 and 'owner' in error['error']
    assert app.share(OWNER, 'viewer', by=EDITOR)[0] == 400
    assert app.share(' New@Example.com ', 'viewer', by=EDITOR)[0] == 200
    assert app.people() == {OWNER: 'editor', EDITOR: 'editor', VIEWER: 'viewer', 'new@example.com': 'viewer'}
    assert app.share(EDITOR, None, by=EDITOR)[0] == 200  # Leaving is allowed.
    assert app.call('GET', app.api, EDITOR)[0] == 404
    for body in ({'email': EDITOR}, {'email': EDITOR, 'role': 'admin'}, {'email': '', 'role': 'viewer'}):
        assert app.call('PUT', app.api + '/members', OWNER, body)[0] == 400

    # Whoever adds a book is its first Editor, and its last one stays.
    status, (book,) = app.call('POST', '/api/import', STRANGER, {'books': [
        {'book': {'title': 'Theirs', 'chapters': CHAPTERS}}]})
    path = f"/api/books/{book['id']}"
    assert status == 201
    assert app.call('GET', path, OWNER)[0] == 404
    assert app.call('GET', path + '/state', STRANGER)[1]['owner'] == STRANGER
    for role in (None, 'viewer'):
        assert app.share(STRANGER, role, by=STRANGER, id=book['id'])[0] == 400
    # The library owner is protected only on their own and older books.
    assert app.share(OWNER, 'editor', by=STRANGER, id=book['id'])[0] == 200
    assert app.share(OWNER, None, by=STRANGER, id=book['id'])[0] == 200
    assert [entry['book']['title'] for entry in app.call('GET', '/api/export', OWNER)[1]['books']] == ['Shared', 'Theirs']

    assert app.call('DELETE', path, STRANGER, {'confirmation': PHRASE, 'expectedRevision': 0})[0] == 200
    with app.store.connect() as db:
        assert db.execute('SELECT count(*) FROM members WHERE book_id=?', (book['id'],)).fetchone() == (0,)


def test_existing_totals_stay_with_the_library_owner(app):
    # An editor saving first must not receive the time recorded before sign-ins.
    save = change('The moon rose!')
    save['changes']['personal'] = {'times': {'1': 5}}
    assert app.call('PUT', app.api + '/changes', EDITOR, save)[0] == 200
    state = app.call('GET', app.api + '/state', OWNER)[1]
    assert (state['owner'], state['times'], state['people'][EDITOR]['times']) == (OWNER, {'1': 60000}, {'1': 5})


@pytest.mark.parametrize('role,status', [(None, 404), ('viewer', 200)])
def test_losing_access_ends_an_open_request_and_frees_the_chapter(app, role, status):
    live = lambda email, session, seq='', wait=0: app.call(
        'GET', f'{app.api}/live?session={session}&chapter=1&seq={seq}&wait={wait}', email)
    live(EDITOR, 's')
    assert app.call('PUT', app.api + '/changes', EDITOR, change('The moon rose!'))[0] == 200
    held = live(EDITOR, 's')[1]
    assert held['locks']['1']['mine']
    replies, started = [], time.monotonic()
    waiting = threading.Thread(target=lambda: replies.append(live(EDITOR, 's', held['seq'], 1)))
    waiting.start()
    time.sleep(0.3)
    assert app.share(EDITOR, role)[0] == 200
    waiting.join(5)
    assert time.monotonic() - started < 3
    assert replies[0][0] == status and replies[0][1].get('role') == role
    assert live(OWNER, 'o')[1]['locks'] == {}
    assert app.call('PUT', app.api + '/changes', EDITOR, change('Late', 'The moon rose!', 'late'))[0] in (403, 404)
    assert app.call('GET', app.api + '/state', OWNER)[1]['drafts']['1'] == 'The moon rose!'


def test_restart_adoption_and_changed_owner(app, tmp_path):
    app.share(EDITOR, 'viewer')
    # Another release ran meanwhile: it added one book and deleted nothing's members.
    added = app.store.import_entries([{'book': {'title': 'During rollback', 'chapters': CHAPTERS}}])[0]
    with app.store.connect() as db:
        db.execute("INSERT INTO members VALUES ('gone', 'x@example.com', 'editor', 0)")
    Access(app.store, OWNER)
    assert app.people() == {OWNER: 'editor', EDITOR: 'viewer', VIEWER: 'viewer'}
    assert app.people(added['id']) == {OWNER: 'editor'}
    access = Access(app.store, 'next@example.com')
    with app.store.connect() as db:
        assert access.role(db, app.id, 'next@example.com') is None
        assert db.execute("SELECT count(*) FROM members WHERE book_id='gone'").fetchone() == (0,)
        assert not any(member['protected'] for member in access.members(db, app.id))
    with sqlite3.connect(app.store.backups / app.store.backup()) as db:
        assert db.execute('SELECT count(*) FROM members').fetchone() == (4,)
    with pytest.raises(SystemExit):
        Access(app.store, 'not an email')


# ---------- screens ----------
@pytest.fixture
def person(browser, app):
    contexts, errors = [], []

    def join(email):
        context = browser.new_context(extra_http_headers={'Cf-Access-Authenticated-User-Email': email})
        contexts.append(context)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        return page
    yield join
    for context in contexts:
        context.close()
    assert not errors, errors


def draft(page, app):
    page.goto(f'{app.base}/books/{app.id}/draft')
    expect(page.locator('#ta')).not_to_have_js_property('value', '')


def test_viewer_screen(app, person):
    page = person(VIEWER)
    page.goto(app.base)
    card = page.locator('.book-card')
    expect(card.locator('.book-link')).to_have_text('Read')
    expect(card.get_by_role('button', name='Settings')).to_be_hidden()
    expect(page.locator('#backup-library')).to_be_hidden()
    expect(page.locator('#snapshot-library')).to_be_hidden()
    expect(page.locator('#add-book')).to_be_visible()
    writes = []
    page.on('request', lambda r: writes.append(r.url) if r.method != 'GET' else None)
    draft(page, app)
    expect(page.locator('#reader-server-status')).to_have_text('View only')
    expect(page.locator('#ta')).to_have_attribute('contenteditable', 'false')
    page.locator('#exports-trigger').click()
    expect(page.get_by_role('button', name='Word', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='Copy for Google Docs')).to_be_visible()
    expect(page.locator('[onclick="window.readerBackup()"]')).to_be_hidden()
    expect(page.locator('#snapshot-options')).to_be_hidden()
    page.keyboard.press('Escape')
    editor = person(EDITOR)
    draft(editor, app)
    editor.locator('#ta').fill('The moon rose slowly.')
    expect(page.locator('#ta')).to_have_js_property('value', 'The moon rose slowly.')
    expect(page.locator('#chapter-bar')).to_contain_text('editor is editing')
    expect(page.get_by_role('button', name='Take over')).to_be_hidden()
    assert writes == []


def test_share_section(app, person):
    page = person(OWNER)
    page.goto(app.base)
    expect(page.locator('#backup-library')).to_be_visible()
    page.get_by_role('button', name='Settings').click()
    share = page.locator('#share')
    expect(share.locator('li')).to_have_count(3)
    expect(share.get_by_label(f'Role for {OWNER}')).to_be_disabled()
    expect(share.get_by_label(f'Remove {OWNER}')).to_be_disabled()
    share.get_by_label('Email', exact=True).fill('New@Example.com')
    share.get_by_label('Role', exact=True).select_option('viewer')
    share.get_by_label('Email', exact=True).press('Enter')
    expect(share.get_by_label('Role for new@example.com')).to_have_value('viewer')
    expect(share.get_by_label('Email', exact=True)).to_have_value('')
    expect(page.locator('#volumes-dialog')).to_be_visible()
    share.get_by_label('Role for new@example.com').select_option('editor')
    share.get_by_label(f'Remove {VIEWER}').click()
    expect(share.locator('li')).to_have_count(3)
    assert app.people() == {OWNER: 'editor', EDITOR: 'editor', 'new@example.com': 'editor'}
    share.get_by_label('Email', exact=True).fill('nobody')
    share.get_by_role('button', name='Add').click()
    expect(page.locator('#share-error')).to_have_text('Enter an email address.')


def test_open_draft_when_access_changes(app, person):
    page = person(EDITOR)
    draft(page, app)
    page.locator('#ta').fill('Saved text.')
    expect(page.locator('#reader-server-status')).to_have_text('Synced to server')
    app.share(EDITOR, 'viewer')
    expect(page.locator('#reader-server-status')).to_have_text('View only', timeout=10000)
    app.share(EDITOR, 'editor')
    expect(page.locator('#ta')).to_have_attribute('contenteditable', 'true', timeout=10000)
    expect(page.locator('#reader-server-status')).to_have_text('Synced to server')
    # Work that could not be sent before removal stays in this browser.
    page.route('**/changes', lambda route: route.abort())
    page.locator('#ta').fill('Unsent text.')
    expect(page.locator('#reader-server-status')).to_contain_text('Connection lost')
    app.share(EDITOR, None)
    expect(page.locator('#reader-server-status')).to_contain_text('no longer open', timeout=10000)
    expect(page.locator('#ta')).to_have_js_property('value', 'Unsent text.')
    saved = page.evaluate("id => localStorage.getItem('original-reader-pending:' + id)", app.id)
    assert 'Unsent text.' in saved
    app.share(EDITOR, 'editor')
    page.unroute('**/changes')
    page.reload()
    expect(page.locator('#ta')).to_have_js_property('value', 'Unsent text.')
    expect(page.locator('#reader-server-status')).to_have_text('Synced to server')
    app.share(EDITOR, None)
    page.wait_for_url(app.base + '/', timeout=10000)
    expect(page.locator('.book-card')).to_have_count(0)


def test_access_is_off_without_an_owner(page, reader_environment):
    base = reader_environment['base']
    created = page.request.post(base + '/api/import', data={'books': [
        {'book': {'title': 'Open', 'chapters': CHAPTERS}}]}).json()[0]
    assert page.request.get(base + '/api/me').json() == {'access': False, 'email': '', 'owner': True}
    assert page.request.get(f"{base}/api/books/{created['id']}/members").status == 404
    page.goto(base)
    page.locator('.book-card').filter(has_text='Open').get_by_role('button', name='Settings').first.click()
    expect(page.locator('#volumes-dialog')).to_be_visible()
    expect(page.locator('#share')).to_be_hidden()
