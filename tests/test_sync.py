"""Lost save replies, real conflicts, and the server glossary."""
import json

import pytest
from playwright.sync_api import expect

CONFLICT = '第1章 changed elsewhere'


@pytest.fixture
def book(page, reader_environment):
    base = reader_environment['base']
    created = page.request.post(base + '/api/import', data={'books': [{
        'book': {'title': 'Sync test', 'chapters': reader_environment['chapters']}, 'state': {'drafts': {}},
    }]}).json()[0]
    return {'url': f"{base}/books/{created['id']}/draft", 'state': f"{base}/api/books/{created['id']}/state",
            'id': created['id'], 'base': base}


def status(page):
    return page.locator('#reader-server-status')


def lose_replies(page, count=1):
    """The server commits the save, but the browser never sees the reply."""
    lost = []

    def handle(route):
        if route.request.method == 'PUT' and len(lost) < count:
            route.fetch()
            lost.append(1)
            route.abort()
        else:
            route.continue_()
    page.route('**/api/books/*/changes', handle)
    return lost


def test_retry_after_lost_reply_is_not_a_conflict(page, book):
    page.goto(book['url'])
    expect(status(page)).to_have_text('Synced to server')
    lost = lose_replies(page)
    page.locator('#ta').fill('Written once.')
    expect(status(page)).to_contain_text('Connection lost')
    page.locator('#ta').press_sequentially(' More.')
    expect(status(page)).to_have_text('Synced to server', timeout=10000)
    assert lost and page.request.get(book['state']).json()['drafts']['1'] == page.evaluate('ta.value')


@pytest.mark.parametrize('other_device', [False, True])
def test_reopening_after_lost_reply(page, book, other_device):
    page.goto(book['url'])
    expect(status(page)).to_have_text('Synced to server')
    lose_replies(page, 100)
    page.locator('#ta').fill('Mine.')
    expect(status(page)).to_contain_text('Connection lost')
    key = 'original-reader-pending:' + book['id']
    # Text typed after the save reached the server exists only in this browser.
    page.evaluate("""key => { const saved = JSON.parse(localStorage.getItem(key));
        saved.state.drafts['1'] = 'Mine. And more.';
        saved.changes.chapters['1'].value.drafts = 'Mine. And more.';
        saved.inflight.after.chapters['1'] = {base: {...saved.changes.chapters['1'].value, drafts: 'Mine.'},
          value: saved.changes.chapters['1'].value}; window.pendingCopy = JSON.stringify(saved); }""", key)
    pending = page.evaluate('pendingCopy')
    page.goto(book['base'])
    page.unroute('**/api/books/*/changes')
    page.evaluate('([key, value]) => localStorage.setItem(key, value)', [key, pending])
    if other_device:
        remote = page.request.get(book['state']).json()
        remote['drafts']['1'] = 'Theirs.'  # An older release would copy lastSave forward.
        assert page.request.put(book['state'], data={'expectedRevision': remote['revision'], 'state': remote}).ok
    page.goto(book['url'])
    expect(page.locator('#ta')).to_have_js_property('value', 'Mine. And more.')
    if other_device:
        expect(status(page)).to_contain_text(CONFLICT)
        assert page.request.get(book['state']).json()['drafts']['1'] == 'Theirs.'
    else:
        expect(status(page)).to_have_text('Synced to server')
        assert page.request.get(book['state']).json()['drafts']['1'] == 'Mine. And more.'


def test_glossary_is_shared_through_the_server(page, book, browser):
    old = [{'chinese': '月光', 'english': 'moonlight', 'note': 'Keep'}]
    page.goto(book['base'])
    page.evaluate('([key, value]) => localStorage.setItem(key, value)',
                  ['reader-glossary-poc:' + book['id'], json.dumps(old)])
    page.goto(book['url'])
    expect(page.locator('#cn .glossary-term').first).to_have_text('月光')
    expect(status(page)).to_have_text('Synced to server')
    page.wait_for_function('key => localStorage.getItem(key)', arg='reader-glossary-uploaded:' + book['id'])
    page.locator('#open-glossary').click()
    page.get_by_role('button', name='Add shortcut').click()
    page.get_by_label('Shortcut for shortcut 1').fill('ML')
    page.get_by_label('English for shortcut 1').fill('moonlight')
    expect(page.locator('#glossary-status')).to_have_text('Synced to server')
    page.wait_for_timeout(600)
    expect(page.locator('#glossary-status')).to_have_text('Synced to server')
    assert page.request.get(book['state']).json()['glossary'] == [
        {'chinese': '月光', 'english': 'moonlight', 'note': 'Keep'},
        {'shortcut': 'ML', 'english': 'moonlight'}]

    with browser.new_context() as other:
        second = other.new_page()
        second.goto(book['url'])
        expect(status(second)).to_have_text('Synced to server')
        second.locator('#ta').press_sequentially('ML')
        expect(second.locator('#ta')).to_have_js_property('value', 'moonlight')

    # Removed terms must not return from the old browser copy.
    page.locator('#glossary-close').click()
    page.reload()
    page.locator('#open-glossary').click()
    page.get_by_role('button', name='Remove term 1').click()
    page.wait_for_timeout(600)
    expect(page.locator('#glossary-status')).to_have_text('Synced to server')
    page.reload()
    expect(status(page)).to_have_text('Synced to server')
    expect(page.locator('#cn .glossary-term')).to_have_count(0)

    page.evaluate("localStorage.setItem('kersimmy-read-only', '1')")
    page.reload()
    page.locator('#open-glossary').click()
    expect(page.locator('#glossary-add')).to_be_hidden()
    expect(page.locator('#shortcut-add')).to_be_hidden()


def test_combined_glossary_entries_split_into_terms_and_shortcuts(page, book):
    state = page.request.get(book['state']).json()
    state['glossary'] = [{'chinese': '月光', 'english': 'Moonlight', 'shortcut': 'ML', 'note': 'Keep'}]
    assert page.request.put(book['state'], data={'expectedRevision': 0, 'state': state}).ok
    page.goto(book['url'])
    expect(page.locator('#cn .glossary-term').first).to_have_text('月光')
    page.locator('#open-glossary').click()
    expect(page.get_by_label('Chinese for term 1')).to_have_value('月光')
    expect(page.get_by_label('Shortcut for shortcut 1')).to_have_value('ML')
    expect(page.get_by_label('English for shortcut 1')).to_have_value('Moonlight')
    page.get_by_role('button', name='Remove term 1').click()
    page.locator('#glossary-close').click()
    expect(page.locator('#cn .glossary-term')).to_have_count(0)
    page.locator('#ta').press_sequentially('ML')
    expect(page.locator('#ta')).to_have_js_property('value', 'Moonlight')
