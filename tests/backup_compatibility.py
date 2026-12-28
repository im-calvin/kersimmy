"""Take a real book backup through upgrade, shared editing, rollback and upgrade.

The backup is only read. It is imported into disposable servers, and reports name
fields and chapters, never their text. Keep backups outside this repository.
"""
import argparse
import copy
import io
import json
from pathlib import Path
import socket
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from release_compatibility import ROOT, build_site, serve

SHARED = ('drafts', 'italics', 'comments', 'offsets', 'alignmentGroups', 'reviewEnglish', 'glossary', 'legacyStorage')
OWNER = ('times', 'days', 'positions', 'fontSize', 'wordsPerPage', 'commentAuthor', 'sync')


def tidy(value):
    """Empty entries and missing entries mean the same thing."""
    if isinstance(value, dict):
        return {key: tidy(item) for key, item in value.items() if item not in ('', [], {}, 0, None)}
    return value


def check(step, before, after, fields, skip=()):
    for field in fields:
        old, new = tidy(before.get(field)) or {}, tidy(after.get(field)) or {}
        if isinstance(old, dict) and isinstance(new, dict):
            wrong = [key for key in {**old, **new} if key not in skip and old.get(key) != new.get(key)]
        else:
            wrong = [] if old == new else ['value']
        assert not wrong, f'{step}: {field} differs in {sorted(wrong)}'
    print('PASS:', step)


def run(backup, previous_ref):
    entry = json.loads(Path(backup).read_text())['books'][0]
    original = entry['state']
    drafted = [no for no, text in original['drafts'].items() if text.strip()]
    first, second = drafted[-1], drafted[-2]
    with TemporaryDirectory(prefix='kersimmy-backup-check-') as directory, sync_playwright() as playwright:
        scratch = Path(directory)
        previous = scratch / 'previous'
        previous.mkdir()
        archive = subprocess.check_output(['git', 'archive', '--format=tar', previous_ref, 'tools', 'web'], cwd=ROOT)
        with tarfile.open(fileobj=io.BytesIO(archive)) as packed:
            packed.extractall(previous, filter='data')
        old_site, new_site = scratch / 'old-site', scratch / 'new-site'
        build_site(previous, old_site)
        build_site(ROOT, new_site)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        base, data, log = f'http://127.0.0.1:{port}', scratch / 'db', scratch / 'log'
        old = lambda: serve(previous, old_site, data, port, 'a' * 40, log)
        new = lambda: serve(ROOT, new_site, data, port, 'b' * 40, log)
        browser = playwright.chromium.launch()
        errors = []

        def person(name):
            context = browser.new_context(extra_http_headers={
                'Cf-Access-Authenticated-User-Email': f'{name}@example.com'})
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            return page

        def synced(page):
            expect(page.locator('#reader-server-status')).to_have_text('Synced to server', timeout=20000)

        def write(page, no, text):
            if page.locator('#sel').input_value() != no:
                page.locator('#sel').select_option(no)
            page.locator('#ta').focus()
            page.evaluate('ta.setSelectionRange(ta.value.length, ta.value.length)')
            page.keyboard.type(text)

        owner, guest = person('owner'), person('guest')
        with old():
            created = owner.request.post(base + '/api/import', data={'books': [entry]})
            assert created.ok, 'The previous release refused the backup'
            id = created.json()[0]['id']
            url, api = f'{base}/books/{id}/draft', f'{base}/api/books/{id}'
            state = lambda: owner.request.get(api + '/state').json()
            check('old release restores the backup', original, state(), SHARED + OWNER)
            owner.goto(url)
            synced(owner)
            owner.context.set_offline(True)
            write(owner, first, ' Typed offline.')
            expect(owner.locator('#reader-server-status')).to_contain_text('Connection lost')
            text = owner.evaluate('ta.value')
            owner.route('**/api/**', lambda route: route.abort())  # Closing the tab must not send it.
            owner.close()
            before = state()
            assert before['drafts'][first] != text, 'the offline edit was already sent'

        owner.context.set_offline(False)
        owner = owner.context.new_page()
        with new():
            owner.goto(url)
            synced(owner)
            expected = copy.deepcopy(before)
            expected['drafts'][first] = text
            check('upgrade keeps everything and sends the offline edit', expected, state(), SHARED)
            check('upgrade keeps the owner\'s totals', before, state(), ('times', 'days', 'commentAuthor'),
                  skip={first, *list(state()['days'])[-1:]})
            # The first signed-in person to save keeps the book's existing totals.
            write(owner, first, ' From the owner.')
            synced(owner)
            assert state()['owner'] == 'owner@example.com'
            guest.goto(url)
            synced(guest)
            write(guest, second, ' From a guest.')
            synced(guest), synced(owner)
            expected['drafts'][first] += ' From the owner.'
            expected['drafts'][second] += ' From a guest.'
            both = state()
            check('two people edit; nothing else changes', expected, both, SHARED)
            check('the guest does not touch the owner\'s totals', {'times': {second: before['times'].get(second)}},
                  {'times': {second: both['times'].get(second)}}, ('times',))
            guest.wait_for_function('([no, text]) => store[no] === text', arg=[first, expected['drafts'][first]])
            exported = owner.request.get(base + '/api/export').json()['books'][0]

        with old():
            check('rollback reads the same book', both, state(), SHARED + OWNER)
            owner.goto(url)
            synced(owner)
            write(owner, first, ' After rollback.')
            synced(owner)
            expected['drafts'][first] += ' After rollback.'
            check('the old release edits without losing work', expected, state(), SHARED)
            kept = state().get('people', {}).get('guest@example.com', {}).get('times')
            assert kept == both['people']['guest@example.com']['times'], 'rollback lost the guest\'s time'
            assert owner.request.post(base + '/api/import', data={'books': [exported]}).ok
            restored = owner.request.get(base + '/api/export').json()['books'][-1]['state']
            check('the old release restores a new backup', both, restored, SHARED + OWNER)

        with new():
            owner.goto(url)
            guest.goto(url)
            synced(owner), synced(guest)
            write(guest, second, ' Again.')
            synced(guest)
            expected['drafts'][second] += ' Again.'
            check('a second upgrade keeps everything', expected, state(), SHARED)
        browser.close()
        assert not errors, f'{len(errors)} page errors: {errors[0][:200]}'
        print('PASS: no page errors')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup', required=True, help='Version-1 JSON book backup, kept outside the repository')
    parser.add_argument('--previous-ref', required=True, help='Git tag or commit for the deployed release')
    args = parser.parse_args()
    run(args.backup, args.previous_ref)
