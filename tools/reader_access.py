"""Who may open each book. On only when OWNER_EMAIL is set.

Cloudflare Access supplies the email, so this is only as safe as that sign-in and
the loopback port binding behind it.
"""
import json
import re

EDITOR, VIEWER = 'editor', 'viewer'
# Other people's places, settings and totals, which viewers do not receive.
PRIVATE = ('people', 'owner', 'saves', 'lastSave', 'legacyStorage', 'positions', 'times', 'days', 'current',
           'fontSize', 'sync', 'wordsPerPage', 'commentAuthor', 'reviewMode', 'reviewFontSize')


def for_viewer(state):
    return {key: value for key, value in state.items() if key not in PRIVATE}


class Access:
    def __init__(self, store=None, owner=''):
        self.owner = owner.strip().lower()
        self.enabled = bool(self.owner)
        if self.enabled:
            self.prepare(store)

    def prepare(self, store):
        """Give the owner every book that has nobody, such as all books at the first start.

        A book always keeps an editor, so only books from before this feature, or
        added while it was off, have nobody.
        """
        if not re.fullmatch(r'[^\s@]+@[^\s@]+', self.owner):
            raise SystemExit('OWNER_EMAIL is not an email address.')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS members (book_id TEXT NOT NULL, email TEXT NOT NULL, '
                       'role TEXT NOT NULL, protected INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (book_id, email))')
            db.execute('DELETE FROM members WHERE book_id NOT IN (SELECT id FROM books)')
            db.execute("INSERT INTO members SELECT id, ?, 'editor', 1 FROM books "
                       'WHERE id NOT IN (SELECT book_id FROM members)', (self.owner,))
            # Time and totals recorded before sign-ins existed are the owner's.
            for id, state in db.execute('SELECT id, state FROM books').fetchall():
                state = json.loads(state)
                if not state.get('owner'):
                    db.execute('UPDATE books SET state=? WHERE id=?', (json.dumps(dict(state, owner=self.owner)), id))

    def is_owner(self, email):
        return not self.enabled or email == self.owner

    def role(self, db, book_id, email):
        if not self.enabled:
            return EDITOR
        row = db.execute('SELECT role FROM members WHERE book_id=? AND email=?', (book_id, email)).fetchone()
        return row[0] if row else None

    def roles(self, db, email):
        """The books this person can open, or None when access control is off."""
        if not self.enabled:
            return None
        return dict(db.execute('SELECT book_id, role FROM members WHERE email=?', (email,)))

    def created(self, db, book_id, email):
        if self.enabled:
            db.execute('INSERT INTO members VALUES (?,?,?,?)', (book_id, email, EDITOR, email == self.owner))

    def deleted(self, db, book_id):
        if self.enabled:
            db.execute('DELETE FROM members WHERE book_id=?', (book_id,))

    def members(self, db, book_id):
        return [{'email': email, 'role': role, 'protected': bool(protected) and email == self.owner}
                for email, role, protected in db.execute(
                    'SELECT email, role, protected FROM members WHERE book_id=? ORDER BY rowid', (book_id,))]

    def change(self, db, book_id, email, role):
        """Add someone, change their role, or remove them when role is None."""
        email = email.strip().lower()
        if len(email) > 320 or not re.fullmatch(r'[^\s@]+@[^\s@]+', email):
            raise ValueError('Enter an email address.')
        if role not in (EDITOR, VIEWER, None):
            raise ValueError('Choose Editor or Viewer.')
        members = {member['email']: member for member in self.members(db, book_id)}
        if role != EDITOR and email in members:
            if members[email]['protected']:
                raise ValueError('The library owner stays an Editor of this book.')
            if not any(m['role'] == EDITOR for m in members.values() if m['email'] != email):
                raise ValueError('A book needs at least one Editor.')
        if role is None:
            db.execute('DELETE FROM members WHERE book_id=? AND email=?', (book_id, email))
        else:
            db.execute('INSERT INTO members(book_id, email, role) VALUES (?,?,?) '
                       'ON CONFLICT(book_id, email) DO UPDATE SET role=excluded.role', (book_id, email, role))
        return email
