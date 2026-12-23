"""Daily character and time tracking and autocomplete."""
import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from test_reader_behavior import open_exports, saved


def write(page, text):
    page.locator('#ta').focus()
    page.evaluate('ta.setSelectionRange(ta.value.length, ta.value.length)')
    page.keyboard.type(text)


def open_stats(page):
    page.get_by_role('button', name='stats', exact=True).click()


def test_days_track_chinese_characters_and_time_across_reloads(reader):
    page = reader['page']
    today = lambda: page.evaluate('days[dayKey()]')
    lengths = page.evaluate('chap(1).paras.map(p => p.length)')
    page.clock.install()
    write(page, 'First.')
    assert today()['characters'] == lengths[0]
    page.clock.fast_forward(120000)
    page.keyboard.press('Enter')
    page.keyboard.type('S')
    assert today()['characters'] == sum(lengths[:2])
    page.keyboard.press('Backspace')
    page.clock.run_for(3000)
    saved(reader)
    assert today()['characters'] == lengths[0]
    assert 120000 <= today()['time'] < 180000
    page.reload()
    # Loading existing text must not count it as newly translated.
    page.locator('#sel').select_option('2')
    page.locator('#sel').select_option('1')
    write(page, 'Second.')
    total = sum(lengths[:2])
    assert today()['characters'] == total
    open_stats(page)
    expect(page.locator('.card').filter(has_text='time today')).to_contain_text('2m')
    bars = page.locator('#days li')
    expect(bars).to_have_count(14)
    expect(bars.last).to_have_attribute('aria-label', re.compile(f'{total} Chinese characters, 2m'))
    page.locator('#stats').get_by_role('button', name='close').click()

    with page.expect_download() as download:
        open_exports(page).get_by_role('button', name='Back up book', exact=True).click()
    state = json.loads(Path(download.value.path()).read_text())['books'][0]['state']
    assert [day['characters'] for day in state['days'].values()] == [total]
    if reader['mode'] == 'hosted':
        base = reader['urls']['draft'].split('/books/')[0]
        page.goto(base)
        page.locator('#restore-file').set_input_files(download.value.path())
        expect(page.locator('#message')).to_contain_text('Restored 1 book')
        restored = page.request.get(base + '/api/export').json()['books'][-1]['state']
        assert restored['days'] == state['days']


def add_shortcut(page, shortcut, english):
    page.get_by_role('button', name='Add shortcut').click()
    row = page.locator('#glossary-shortcuts tr').last
    row.get_by_label('Shortcut for shortcut').fill(shortcut)
    row.get_by_label('English for shortcut').fill(english)


def test_glossary_shortcuts_replace_as_you_type(reader):
    if reader['mode'] != 'hosted':
        pytest.skip('The glossary is available in hosted drafts')
    page = reader['page']
    editor = page.locator('#ta')
    page.locator('#open-glossary').click()
    add_shortcut(page, 'TTJ', 'Tantai Jin')
    add_shortcut(page, 'LS', 'Li Susu')
    add_shortcut(page, 'LSH', 'Li Susu of Hengyang')
    add_shortcut(page, 'he', 'Heavenly Emperor')
    expect(page.locator('#glossary-terms')).to_have_text('No terms yet.')
    page.locator('#glossary-close').click()
    expect(page.locator('#cn .glossary-term')).to_have_count(0)

    write(page, 'TTJ')
    expect(editor).to_have_js_property('value', 'Tantai Jin')
    page.keyboard.press('ControlOrMeta+z')
    expect(editor).to_have_js_property('value', 'TTJ')
    page.keyboard.type(' ')
    expect(editor).to_have_js_property('value', 'TTJ ')
    editor.fill('')
    page.keyboard.type("TTJ's friend LS, LSH. hello he said ATTJ ttj LS")
    page.keyboard.press('Enter')
    page.keyboard.type('Next')
    text = ("Tantai Jin's friend Li Susu, Li Susu of Hengyang. hello Heavenly Emperor said ATTJ ttj "
            'Li Susu\nNext')
    expect(editor).to_have_js_property('value', text)
    saved(reader)
    page.reload()
    expect(editor).to_have_js_property('value', text)
    page.keyboard.press('Escape')
    write(page, ' TTJ')
    expect(editor).to_have_js_property('value', text + ' Tantai Jin')


def test_chinese_source_cannot_be_edited(reader):
    page = reader['page']
    source = page.locator('#cn')
    before = source.inner_text()
    source.locator('p').first.dblclick()
    page.keyboard.type('typed')
    for key in ('Backspace', 'Delete', 'Enter', 'ControlOrMeta+x', 'ControlOrMeta+v'):
        page.keyboard.press(key)
    assert source.inner_text() == before
    assert source.evaluate('e => !e.isContentEditable && !e.querySelector("[contenteditable], input, textarea")')
