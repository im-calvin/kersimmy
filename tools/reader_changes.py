"""Apply one reader's changes to a book without replacing anyone else's work.

A save carries only the parts that changed, each with the value it started
from. web/reader-changes.js builds these changes and mirrors the merge rules.
"""
from array import array

CHAPTER_FIELDS = {'drafts': '', 'italics': [], 'offsets': 0, 'alignmentGroups': {}}
PERSONAL_MAPS = ('positions', 'times', 'days')
PERSONAL_FIELDS = ('current', 'fontSize', 'sync', 'wordsPerPage', 'commentAuthor', 'reviewMode', 'reviewFontSize')
ANCHOR = ('start', 'end', 'quote', 'detached')
WORDING = ('text', 'replies')
SAVES_KEPT = 200


def chapter_part(state, no):
    return {field: (state.get(field) or {}).get(no) or empty for field, empty in CHAPTER_FIELDS.items()}


def set_chapter(state, no, part):
    for field, empty in CHAPTER_FIELDS.items():
        values = dict(state.get(field) or {})
        if part.get(field):
            values[no] = part[field]
        else:
            values.pop(no, None)
        if values or field in state:
            state[field] = values


def is_owner(state, email):
    """Personal fields at the top level of a state belong to the book's owner."""
    return not email or state.get('owner') in (None, email)


def personal(state, email):
    return state if is_owner(state, email) else (state.get('people') or {}).get(email, {})


def units(text):
    """One character per UTF-16 code unit, matching browser offsets."""
    return ''.join(map(chr, array('H', text.encode('utf-16-le', 'surrogatepass'))))


def anchor(text, note, before, after):
    """Attach a note to its quoted passage, or mark it for reattaching."""
    quote = units(note['quote'])
    if note.get('detached') or not quote:
        return note
    before, after = units(before), units(after)

    def score(at):
        left = right = 0
        while left < len(before) and at > left and before[-1 - left] == text[at - left - 1]:
            left += 1
        end = at + len(quote)
        while right < len(after) and end + right < len(text) and after[right] == text[end + right]:
            right += 1
        return left, right

    found, at = [], text.find(quote)
    while at >= 0:
        found.append((at, *score(at)))
        at = text.find(quote, at + 1)
    exact = [hit for hit in found if hit[0] == note['start'] and hit[1:] == (len(before), len(after))]
    near = [hit for hit in found if (hit[1] and hit[1] == len(before)) or (hit[2] and hit[2] == len(after))]
    if exact:
        at = exact[0][0]
    elif near:
        at = max(near, key=lambda hit: (hit[1] + hit[2], -abs(hit[0] - note['start'])))[0]
    elif len(found) == 1:
        at = found[0][0]
    else:
        return dict(note, detached=True)
    if at == note['start']:
        return note
    return dict(note, start=at, end=at + len(quote), detached=False)


def carry_notes(notes, old, new, skip):
    """Move notes the writer had not seen yet along with the writer's edit."""
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    old_end, new_end = len(old), len(new)
    while old_end > start and new_end > start and old[old_end - 1] == new[new_end - 1]:
        old_end, new_end = old_end - 1, new_end - 1
    shift, result = new_end - old_end, []
    for note in notes:
        if note['id'] not in skip and not note.get('detached'):
            if old_end <= note['start']:
                note = dict(note, start=note['start'] + shift, end=note['end'] + shift)
            elif start < note['end'] and new[note['start']:note['end']] != units(note['quote']):
                note = anchor(new, note, old[max(0, note['start'] - 32):note['start']],
                              old[note['end']:note['end'] + 32])
        result.append(note)
    return result


def wording(note):
    return [(note or {}).get(key) or None for key in WORDING]


def apply_note(notes, text, change, save_id):
    """Comment text is never lost: two edits keep both, and an edit beats a delete."""
    base, value = change.get('base'), change.get('value')
    index = next((i for i, note in enumerate(notes) if note['id'] == change['id']), None)
    if value is None:
        if index is not None and wording(notes[index]) == wording(base):
            notes.pop(index)
        return
    if value.get('id') != change['id']:
        raise ValueError('Invalid comment')
    base = base or {}
    changed = [key for key in {**base, **value} if value.get(key) != base.get(key)]
    placed = anchor(text, value, change.get('before', ''), change.get('after', ''))
    if index is None:
        # Someone deleted this note. Keep it only if its wording changed here.
        if not base or wording(value) != wording(base):
            notes.append(placed)
        return
    note = dict(notes[index])
    if wording(value) != wording(base) and wording(note) not in (wording(base), wording(value)):
        # Both people reworded it, so this version becomes a comment of its own.
        notes.insert(index + 1, dict(placed, id=f"{change['id']}:{save_id}"))
        return
    for key in changed:
        if key not in ANCHOR:
            note[key] = value.get(key)
    if set(changed) & set(ANCHOR):
        note.update({key: placed[key] for key in ANCHOR if key in placed})
    notes[index] = {key: item for key, item in note.items() if item is not None}


def apply_glossary(glossary, changes):
    glossary = list(glossary)
    for old, new in changes:
        index = glossary.index(old) if old in glossary else None
        if new is not None and new in glossary:
            new = None
        if index is not None:
            glossary[index:index + 1] = [new] if new is not None else []
        elif new is not None:
            glossary.append(new)
    return glossary


def apply_personal(state, email, changes):
    record = state if is_owner(state, email) else dict((state.get('people') or {}).get(email, {}))
    for field in PERSONAL_FIELDS:
        if field in changes:
            record[field] = changes[field]
    for field in PERSONAL_MAPS:
        if field in changes:
            values = dict(record.get(field) or {})
            for key, value in changes[field].items():
                # Time only grows, so another tab's longer total is kept.
                if field == 'times':
                    value = max(value, values.get(key, 0))
                elif field == 'days':
                    value = dict(value, time=max(value['time'], values.get(key, {}).get('time', 0)))
                values[key] = value
            record[field] = values
    if record is not state:
        state['people'] = {**(state.get('people') or {}), email: record}


def apply_changes(state, data, email, held):
    """Return the new state, the refused parts, and the parts others must reload.

    held maps chapters another person is editing to that person's name.
    """
    state = dict(state)
    state.pop('lastSave', None)
    save_id = data['id']
    if not isinstance(save_id, str) or not 0 < len(save_id) <= 100:
        raise ValueError('A save ID is required.')
    saves = list(state.get('saves') or [])
    # This save arrived earlier and only its reply was lost.
    repeated = next((entry for entry in saves if entry[0] == save_id), None)
    if repeated:
        conflicts = {'chapters': {}, 'review': {}}
        for no in repeated[1]:
            conflicts['chapters'][no] = {**chapter_part(state, no), 'comments': (state.get('comments') or {}).get(no, [])}
        for no in repeated[2]:
            conflicts['review'][no] = (state.get('reviewEnglish') or {}).get(no, '')
        return None, conflicts, set(), False
    if email and not state.get('owner'):
        state['owner'] = email

    conflicts, touched, adjusted = {'chapters': {}, 'review': {}}, set(), False
    changes = data['changes']
    comments = {no: list(notes) for no, notes in (state.get('comments') or {}).items()}
    note_changes = changes.get('notes', {})
    for no, change in changes.get('chapters', {}).items():
        current, value = chapter_part(state, no), {**CHAPTER_FIELDS, **change['value']}
        if current == value:
            continue
        if no in held or change.get('base') is None or current != {**CHAPTER_FIELDS, **change['base']}:
            conflicts['chapters'][no] = {**current, 'comments': comments.get(no, []), 'heldBy': held.get(no)}
            continue
        set_chapter(state, no, value)
        touched.add(('chapter', no))
        if comments.get(no) and current['drafts'] != value['drafts']:
            known = {note['id'] for note in note_changes.get(no, [])}
            comments[no] = carry_notes(comments[no], units(current['drafts']), units(value['drafts']), known)
    for no, notes in note_changes.items():
        if no in conflicts['chapters']:
            continue
        text = units(chapter_part(state, no)['drafts'])
        current = comments.setdefault(no, [])
        for change in notes:
            apply_note(current, text, change, save_id)
            value = change.get('value')
            if value not in current if value else any(note['id'] == change['id'] for note in current):
                adjusted = True
        if notes:
            touched.add(('chapter', no))
    if comments or 'comments' in state:
        state['comments'] = comments
    if changes.get('glossary'):
        state['glossary'] = apply_glossary(state.get('glossary') or [], changes['glossary'])
        touched.add(('glossary', ''))
    review = dict(state.get('reviewEnglish') or {})
    for no, change in changes.get('review', {}).items():
        current = review.get(no, '')
        if current == change['value']:
            continue
        if current != change.get('base'):
            conflicts['review'][no] = current
            continue
        review[no] = change['value']
        touched.add(('review', no))
    if review or 'reviewEnglish' in state:
        state['reviewEnglish'] = review
    # Someone else became the owner after this tab loaded the owner's totals.
    if changes.get('personal') and bool(data.get('asOwner')) == is_owner(state, email):
        apply_personal(state, email, changes['personal'])
    elif changes.get('personal'):
        adjusted = True
    state['saves'] = [*saves, [save_id, list(conflicts['chapters']), list(conflicts['review'])]][-SAVES_KEPT:]
    return state, conflicts, touched, adjusted


def updates(state, email, parts):
    """The parts of a book a reader is missing, with their own totals."""
    result = {'owner': state.get('owner'), 'chapters': {}, 'review': {}}
    for kind, no in parts:
        if kind == 'chapter':
            result['chapters'][no] = {**chapter_part(state, no), 'comments': (state.get('comments') or {}).get(no, [])}
        elif kind == 'review':
            result['review'][no] = (state.get('reviewEnglish') or {}).get(no, '')
        else:
            result['glossary'] = state.get('glossary') or []
    record = personal(state, email)
    result['personal'] = {field: record.get(field) or {} for field in ('times', 'days')}
    return result
