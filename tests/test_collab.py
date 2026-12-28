"""Several people in one book: chapter locks, live updates, merges and kept text."""
from contextlib import contextmanager
import json
import re

import pytest
from playwright.sync_api import expect

from test_comments import add_comment, select

import reader_live

EDIT = {'drafts': 'The moon rose. The moon set.'}


@pytest.fixture
def book(page, reader_environment):
    base = reader_environment['base']
    created = page.request.post(base + '/api/import', data={'books': [{
        'book': {'title': 'Shared', 'chapters': reader_environment['chapters']},
        'state': {'drafts': {'1': EDIT['drafts']}, 'times': {'1': 60000}},
    }]}).json()[0]
    api = f"{base}/api/books/{created['id']}"
    return {'id': created['id'], 'url': f"{base}/books/{created['id']}/draft", 'api': api,
            'state': lambda: page.request.get(api + '/state').json()}


@pytest.fixture
def people(browser, book):
    contexts, errors = [], []

    def join(name):
        context = browser.new_context(extra_http_headers={
            'Cf-Access-Authenticated-User-Email': f'{name}@example.com'})
        contexts.append(context)
        person = context.new_page()
        person.on('pageerror', lambda error: errors.append(str(error)))
        person.goto(book['url'])
        synced(person)
        return person
    yield join
    for context in contexts:
        context.close()
    assert not errors, errors


def synced(page):
    expect(page.locator('#reader-server-status')).to_have_text('Synced to server', timeout=10000)


def write(page, text, at=10**6):
    page.locator('#ta').focus()
    page.evaluate('at => ta.setSelectionRange(at, at)', at)
    page.keyboard.type(text)


def value(page, text):
    expect(page.locator('#ta')).to_have_js_property('value', text)


def editable(page, yes=True):
    expect(page.locator('#ta')).to_have_attribute('contenteditable', str(yes).lower())


def chapter(page, no):
    page.locator('#sel').select_option(str(no))


@contextmanager
def offline(page):
    page.context.set_offline(True)
    try:
        yield
    finally:
        page.context.set_offline(False)


def test_lock_live_text_and_takeover(people, book):
    ann, ben = people('ann'), people('ben')
    expect(ann.locator('#reader-people')).to_have_text('ben 第1章')
    ben.evaluate('window.sameDocument = true')
    write(ann, ' It was late.')
    text = EDIT['drafts'] + ' It was late.'
    value(ben, text)
    editable(ben, False)
    expect(ben.locator('#chapter-bar')).to_contain_text('ann is editing')
    expect(ben.locator('#italic')).to_be_hidden()
    # Alignment belongs to the chapter's editor too.
    ben.locator('#c1p3').click(modifiers=['Alt'])
    assert ben.evaluate('offs[1] || 0') == 0
    # Another chapter is free at the same time.
    chapter(ben, 2)
    editable(ben)
    write(ben, 'Later.')
    write(ann, ' Dark.')
    synced(ben), synced(ann)
    chapter(ben, 1)
    value(ben, text + ' Dark.')

    # Text typed just before a takeover is saved, not lost.
    write(ann, ' Last words')
    ben.get_by_role('button', name='Take over').click()
    editable(ben)
    editable(ann, False)
    value(ben, text + ' Dark. Last words')
    expect(ann.locator('#chapter-bar')).to_contain_text('ben is editing')
    write(ben, '!')
    value(ann, text + ' Dark. Last words!')
    # Leaving the chapter frees it.
    chapter(ben, 2)
    editable(ann)
    ben.close()
    expect(ann.locator('#reader-people')).to_be_hidden()
    synced(ann)
    assert book['state']()['drafts'] == {'1': text + ' Dark. Last words!', '2': 'Later.'}


def test_reload_and_idle_free_the_chapter(people, monkeypatch):
    ann, ben = people('ann'), people('ben')
    write(ann, ' One.')
    editable(ben, False)
    for _ in range(3):
        ann.reload()
        editable(ann)
        write(ann, 'x')
        synced(ann)
        editable(ben, False)
    monkeypatch.setattr(reader_live, 'IDLE_SECONDS', 1)
    editable(ben)


def test_remote_edit_keeps_place_and_selection(people, book):
    ann, ben = people('ann'), people('ben')
    lines = [f'Paragraph {n} of the chapter.' for n in range(80)]
    ann.locator('#ta').fill('\n'.join(lines))
    value(ben, '\n'.join(lines))
    ben.evaluate('ta.scrollTop = 900')
    ben.wait_for_timeout(300)
    spot = "[...ta.children].find(row => row.textContent.startsWith('Paragraph 40 ')).getBoundingClientRect().top"
    start = '\n'.join(lines).index('Paragraph 42')
    ben.evaluate('at => ta.setSelectionRange(at, at + 9)', start)
    before = ben.evaluate(spot)
    write(ann, 'New first line\nand another\n', 0)
    value(ben, 'New first line\nand another\n' + '\n'.join(lines))
    ben.wait_for_timeout(300)
    assert abs(ben.evaluate(spot) - before) < 2
    assert ben.evaluate('getSelection().toString()') == 'Paragraph'


def test_comment_while_someone_else_types(people, book):
    ann, ben = people('ann'), people('ben')
    write(ann, ' ')
    editable(ben, False)
    synced(ann)
    # The second "moon" must keep its own comment as text before it grows.
    at = EDIT['drafts'].rindex('moon')
    select(ben, at, at + 4)
    ben.get_by_role('button', name='Add comment', exact=True).click()
    ben.locator('#comment-text').fill('Which moon?')
    write(ann, 'Yes: ', 0)
    expect(ben.locator('#ta')).to_have_js_property('value', 'Yes: ' + EDIT['drafts'] + ' ')
    ben.get_by_role('button', name='save comment', exact=True).click()
    synced(ben)
    write(ann, 'Oh. ', 0)
    synced(ann)
    note, = book['state']()['comments']['1']
    assert (note['text'], note['start'], note['detached']) == ('Which moon?', at + 9, False)
    ann.wait_for_function("(comments[1] || []).length === 1 && !comments[1][0].detached")


def comment(book, page, text='Original'):
    select(page, 4, 8)
    add_comment(page, text)
    synced(page)


def open_comment(page):
    page.evaluate('openComments([comments[1][0].id])')
    return page.locator('#comments-dialog')


def reword(page, text):
    open_comment(page).get_by_role('button', name='edit').click()
    page.locator('#comment-text').fill(text)
    page.get_by_role('button', name='save comment', exact=True).click()


def remove(page):
    open_comment(page).get_by_role('button', name='delete').click()
    page.locator('.app-confirm').get_by_role('button', name='Delete comment').click()


def texts(book):
    return sorted(note['text'] for note in book['state']()['comments'].get('1', []))


def settle(*pages):
    for page in pages:
        synced(page)


@pytest.mark.parametrize('ann_does,ben_does,kept', [
    (lambda page: reword(page, 'From Ann'), lambda page: reword(page, 'From Ben'), ['From Ann', 'From Ben']),
    (remove, lambda page: reword(page, 'From Ben'), ['From Ben']),
    (lambda page: reword(page, 'From Ann'), remove, ['From Ann']),
    (remove, remove, []),
])
def test_two_people_change_the_same_comment(people, book, ann_does, ben_does, kept):
    ann, ben = people('ann'), people('ben')
    comment(book, ann)
    ben.wait_for_function("(comments[1] || []).length === 1")
    with offline(ben):
        ben_does(ben)
        ann_does(ann)
        synced(ann)
        ben.wait_for_timeout(300)
    settle(ben)
    assert texts(book) == kept
    for page in (ann, ben):
        page.wait_for_function('texts => JSON.stringify((comments[1] || []).map(n => n.text).sort()) === texts',
                               arg=json.dumps(kept, separators=(',', ':')))
    # The same holds when the work comes back after closing the tab.
    ben.reload()
    synced(ben)
    assert texts(book) == kept


@pytest.mark.parametrize('ann_does,kept', [
    (lambda page: reword(page, 'From Ann'), ['From Ann', 'Still typing']), (remove, ['Still typing'])])
def test_open_comment_form_survives_a_remote_change(people, book, ann_does, kept):
    ann, ben = people('ann'), people('ben')
    comment(book, ann)
    ben.wait_for_function("(comments[1] || []).length === 1")
    open_comment(ben).get_by_role('button', name='edit').click()
    ben.locator('#comment-text').fill('Still typing')
    ann_does(ann)
    synced(ann)
    ben.wait_for_function("(comments[1] || [])[0]?.text !== 'Original'")
    expect(ben.locator('#comment-text')).to_have_value('Still typing')
    ben.get_by_role('button', name='save comment', exact=True).click()
    settle(ben)
    assert texts(book) == kept


@pytest.mark.parametrize('keep_mine', [True, False])
def test_offline_chapter_conflict_keeps_both_until_decided(people, book, keep_mine):
    ann, ben = people('ann'), people('ben')
    with offline(ben):
        write(ben, ' Ben offline.')
        comment(book, ann, 'From Ann')
        select(ben, 4, 8)
        add_comment(ben, 'From Ben')
        chapter(ben, 2)
        write(ben, 'Chapter two is mine alone.')
        write(ann, ' Ann online.')
        synced(ann)
        ben.wait_for_timeout(300)
        chapter(ben, 1)
    expect(ben.locator('#chapter-bar')).to_contain_text('第1章 changed elsewhere')
    value(ben, EDIT['drafts'] + ' Ben offline.')
    # Only the chapter that changed on both sides waits.
    state = book['state']()
    assert state['drafts'] == {'1': EDIT['drafts'] + ' Ann online.', '2': 'Chapter two is mine alone.'}
    chapter(ann, 2)  # Nobody holds the chapter, so only the pending decision protects it.
    for _ in range(3):
        ben.reload()
        expect(ben.locator('#chapter-bar')).to_contain_text('第1章 changed elsewhere')
        value(ben, EDIT['drafts'] + ' Ben offline.')
        ben.wait_for_timeout(600)
        assert book['state']()['drafts']['1'] == EDIT['drafts'] + ' Ann online.'
    chapter(ann, 1)
    if keep_mine:
        ben.get_by_role('button', name='Keep mine').click()
        final = EDIT['drafts'] + ' Ben offline.'
    else:
        ben.get_by_role('button', name='Use other version').click()
        ben.locator('.app-confirm').get_by_role('button', name='Discard my version').click()
        final = EDIT['drafts'] + ' Ann online.'
    settle(ben)
    value(ben, final)
    value(ann, final)
    assert texts(book) == ['From Ann', 'From Ben']
    assert not any(note.get('detached') for note in book['state']()['comments']['1'])


def test_glossary_merges_and_updates_live(people, book):
    ann, ben = people('ann'), people('ben')
    for page, words in ((ann, '月光'), (ben, '第三段')):
        page.locator('#open-glossary').click()
        page.get_by_role('button', name='Add term').click()
        page.locator('#glossary-terms tr').last.get_by_label('Chinese for term').fill(words)
        page.locator('#glossary-terms tr').last.get_by_label('English for term').fill('x')
        synced(page)
    expect(ann.get_by_label('Chinese for term 2')).to_have_value('第三段')
    ben.locator('#glossary-close').click()
    expect(ben.locator('#cn .glossary-term')).to_have_count(3)
    assert [term['chinese'] for term in book['state']()['glossary']] == ['月光', '第三段']


def test_time_place_and_settings_are_per_person(people, book):
    ann, ben = people('ann'), people('ben')
    write(ann, ' Ann.')
    synced(ann)
    state = book['state']()
    assert state['owner'] == 'ann@example.com'
    assert state['times']['1'] >= 60000
    chapter(ben, 2)
    write(ben, 'Ben.')
    ben.evaluate('fs(3)')
    synced(ben)
    state = book['state']()
    assert state.get('current', 1) == 1 and state.get('fontSize', 19) == 19
    mine = state['people']['ben@example.com']
    assert mine['current'] == 2 and mine['fontSize'] == 22
    assert mine['times'].get('1', 0) < 60000
    assert [day['characters'] for day in mine['days'].values()] == [4]
    ann.reload(), ben.reload()
    expect(ann.locator('#sel')).to_have_value('1')
    expect(ben.locator('#sel')).to_have_value('2')


def test_repeated_and_whole_book_saves(page, book):
    part = {'drafts': EDIT['drafts'], 'italics': [], 'offsets': 0, 'alignmentGroups': {}}
    save = {'id': 'one', 'session': 's', 'chapter': '1', 'asOwner': True, 'changes': {'chapters': {
        '1': {'base': part, 'value': dict(part, drafts='Ann.')}}}}
    put = lambda data, path='/changes': page.request.put(book['api'] + path, data=data)
    assert put(save).json()['revision'] == 1
    # A repeat after a lost reply must not undo newer work.
    state = dict(book['state'](), drafts={'1': 'Newer.'})
    assert put({'state': state, 'expectedRevision': 1}, '/state').ok
    assert put(save).json()['conflicts'] == {'chapters': {}, 'review': {}}
    assert book['state']()['drafts']['1'] == 'Newer.'
    refused = put(dict(save, id='two')).json()['conflicts']['chapters']['1']
    assert refused['drafts'] == 'Newer.'
    # An older release's stale whole-book save is still refused.
    assert put({'state': state, 'expectedRevision': 1}, '/state').status == 409
    assert put(dict(save, changes={'chapters': {'9': {'base': part, 'value': part | {'drafts': 'x'}}}}, id='x')).status in (200, 400)
    assert '9' not in book['state']()['drafts']


def test_whole_book_save_from_an_older_tab_appears_live(people, book, page):
    ann = people('ann')
    ann.evaluate('window.sameDocument = true')
    state = book['state']()
    state['drafts']['1'] = 'From an older tab.'
    assert page.request.put(book['api'] + '/state', data={'state': state, 'expectedRevision': state['revision']}).ok
    value(ann, 'From an older tab.')
    assert ann.evaluate('window.sameDocument')


def test_page_stays_open_while_another_chapter_is_edited(people, book):
    ann, ben = people('ann'), people('ben')
    loads = []
    ben.on('framenavigated', lambda frame: loads.append(frame.url))
    chapter(ann, 2)
    ben.locator('#ta').fill('\n'.join(f'Line {n}.' for n in range(80)))
    ben.evaluate('ta.setSelectionRange(700, 700); ta.scrollTop = 500')
    ben.wait_for_timeout(500)
    synced(ben)
    place = '[ta.scrollTop, cn.scrollTop, ta.selectionStart, document.activeElement === ta]'
    before = ben.evaluate(place)
    for word in ('One.', ' Two.', ' Three.'):
        write(ann, word)
        synced(ann)
        ben.wait_for_timeout(700)
    ben.wait_for_function("store[2] === 'One. Two. Three.'")
    ben.wait_for_timeout(6000)  # Longer than the old five-second refresh check.
    assert loads == []
    assert ben.evaluate(place) == before
    ben.keyboard.type('Still here. ')
    synced(ben)
    assert 'Still here. ' in book['state']()['drafts']['1']
