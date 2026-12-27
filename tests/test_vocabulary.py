"""Whole-book grep shows earlier/current context and translated vocabulary too."""
from playwright.sync_api import expect

from test_reader_behavior import saved


def test_chinese_search_prefers_source_and_includes_earlier_chapters(reader):
    page = reader['page']
    page.locator('#sel').select_option('2')
    page.locator('#ta').fill('Draft with 月光 and 残稿.')
    saved(reader)
    page.get_by_role('button', name='find', exact=True).click()
    page.locator('#q').fill('月光')
    expect(page.locator('#find').get_by_role('combobox')).to_have_count(0)
    expect(page.locator('#verdict')).to_have_text('3 matches in 3 source paragraphs across 2 chapters.')
    expect(page.locator('#hits')).to_contain_text('第一段月光')
    expect(page.locator('#hits')).to_contain_text('第二段月光')
    expect(page.locator('#hits')).to_contain_text('后来月光')
    page.locator('#q').fill('残稿')
    expect(page.locator('#verdict')).to_have_text('1 match in 1 translation paragraph across 1 chapter.')
    expect(page.locator('#hits')).to_contain_text('Draft with 月光 and 残稿.')
    page.locator('#q').fill('不存在')
    expect(page.locator('#verdict')).to_have_text('No matches in the source or translation.')
    expect(page.locator('#hits')).to_be_empty()


def test_translation_search_uses_drafts_without_changing_them(reader):
    page = reader['page']
    page.locator('#ta').fill('Chapter 1\nMoonlight over the lake.\nMoonlight again. Moonlight returns.')
    saved(reader)
    page.locator('#sel').select_option('2')
    page.locator('#ta').fill('The lake <script> & stars.')
    saved(reader)
    page.get_by_role('button', name='find', exact=True).click()
    page.locator('#q').fill('lake')
    expect(page.locator('#verdict')).to_have_text('2 matches in 2 translation paragraphs across 2 chapters.')
    expect(page.locator('#hits')).to_contain_text('Moonlight over the lake.')
    expect(page.locator('#hits')).to_contain_text('The lake <script> & stars.')
    assert page.locator('#hits script').count() == 0
    page.locator('#q').fill('Moonlight')
    expect(page.locator('#verdict')).to_have_text('3 matches in 2 translation paragraphs across 1 chapter.')
    page.locator('#find').get_by_role('button', name='close', exact=True).click()
    expect(page.locator('#ta')).to_have_js_property('value', 'The lake <script> & stars.')


def test_all_vocabulary_context_can_be_expanded(reader):
    page = reader['page']
    page.locator('#ta').fill('\n'.join(f'Moonlight passage {n}.' for n in range(85)))
    saved(reader)
    page.get_by_role('button', name='find', exact=True).click()
    page.locator('#q').fill('Moonlight')
    expect(page.locator('#hits .h')).to_have_count(40)
    page.get_by_role('button', name='show more', exact=True).click()
    expect(page.locator('#hits .h')).to_have_count(80)
    page.get_by_role('button', name='show more', exact=True).click()
    expect(page.locator('#hits .h')).to_have_count(85)
    expect(page.locator('#hits')).to_contain_text('Moonlight passage 84.')


FOUND = """() => {
  const range = [...(CSS.highlights.get('find-match') || [])][0];
  if (!range) return null;
  const box = range.getBoundingClientRect();
  const pane = (cn.contains(range.startContainer) ? cn : ta).getBoundingClientRect();
  return {text: range.toString(), visible: box.top >= pane.top && box.bottom <= pane.bottom,
    source: cn.contains(range.startContainer), paragraph: range.startContainer.parentElement.closest('p')?.id};
}"""


def search(page, query):
    page.get_by_role('button', name='find', exact=True).click()
    page.locator('#q').fill(query)


def test_translation_result_opens_the_exact_match(reader):
    page = reader['page']
    page.locator('#ta').fill('Chapter 1\n\n' + '\n\n'.join(f'Passage {n}.' for n in range(80))
                             + '\n\nMoonlight, then moonlight, then moonlight again.\n' + 'Tail.\n' * 60)
    saved(reader)
    text = page.locator('#ta').evaluate('node => node.value')
    page.locator('#sel').select_option('2')
    search(page, 'moonlight')
    page.locator('#hits mark').nth(1).click()
    expect(page.locator('#find')).to_be_hidden()
    expect(page.locator('#sel')).to_have_value('1')
    page.wait_for_timeout(500)
    assert page.evaluate(FOUND) | {'paragraph': None} == {
        'text': 'moonlight', 'visible': True, 'source': False, 'paragraph': None}
    assert page.evaluate("CSS.highlights.get('find-match').priority") == 1
    expected = text.index('moonlight', text.index('moonlight') + 1)
    assert page.locator('#ta').evaluate('node => [node.selectionStart, node.selectionEnd]') == [expected, expected]
    assert page.locator('#ta').evaluate('node => document.activeElement === node')

    # Typing goes in at the match, and nothing else in the draft changes.
    page.keyboard.type('pale ')
    expect(page.locator('#ta')).to_have_js_property('value', text[:expected] + 'pale ' + text[expected:])
    assert page.evaluate(FOUND) is None


def test_source_result_opens_another_chapter_from_the_keyboard(reader):
    page = reader['page']
    page.evaluate("chap(2).paras.splice(0, 0, ...Array(80).fill('填充'))")
    page.evaluate("CORPUS[1][2] = chap(2).paras")
    search(page, '月光')
    page.locator('#hits mark').last.focus()
    page.keyboard.press('Enter')
    expect(page.locator('#find')).to_be_hidden()
    expect(page.locator('#sel')).to_have_value('2')
    page.wait_for_timeout(700)
    assert page.evaluate(FOUND) == {'text': '月光', 'visible': True, 'source': True, 'paragraph': 'c2p81'}
    expect(page.locator('#c2p81')).to_have_class('hit')
    expect(page.locator('#ta')).to_have_js_property('value', '')


def test_source_result_survives_glossary_underlines(page, reader_environment):
    base = reader_environment['base']
    response = page.request.post(base + '/api/import', data={'books': [{
        'book': {'title': 'Find', 'chapters': reader_environment['chapters']},
        'state': {'drafts': {'2': 'Later moonlight.\nLast.'},
                  'glossary': [{'chinese': '月光', 'english': 'moonlight', 'note': ''}]},
    }]})
    page.goto(f"{base}/books/{response.json()[0]['id']}/draft")
    expect(page.locator('#cn .glossary-term')).to_have_count(2)
    search(page, '来月')
    page.locator('#hits .ref').click()
    expect(page.locator('#sel')).to_have_value('2')
    page.wait_for_timeout(300)
    assert page.evaluate(FOUND) == {'text': '来月', 'visible': True, 'source': True, 'paragraph': 'c2p1'}
    expect(page.locator('#al')).to_have_text('中文 1 ↔ EN 1')
