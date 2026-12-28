"""Who has a book open, who is editing each chapter, and what changed.

Everything here is in memory. After a restart, open tabs announce themselves
again and load the full state once.
"""
import threading
import time
import uuid

IDLE_SECONDS = 180      # The same pause after which Stats stops counting time.
ONLINE_SECONDS = 90     # Background tabs may check in only once a minute.
DROPPED_SECONDS = 3     # Time to reconnect after a connection closes.
HANDOVER_SECONDS = 2.5  # Time for the current editor to save before a takeover.


class Room:
    def __init__(self, revision):
        self.changed = threading.Condition()
        self.boot = uuid.uuid4().hex[:8]
        self.count = 0
        self.sessions = {}
        self.left = []
        self.locks = {}
        self.parts = {}
        self.floor = self.revision = revision
        self.book_revision = 0

    # Callers of the methods below hold self.changed.
    @property
    def seq(self):
        return f'{self.boot}:{self.count}'

    def notify(self):
        self.count += 1
        self.changed.notify_all()

    def expire(self):
        now, before = time.monotonic(), (len(self.sessions), len(self.locks))
        self.sessions = {sid: s for sid, s in self.sessions.items() if now - s['seen'] < ONLINE_SECONDS}
        self.locks = {no: lock for no, lock in self.locks.items()
                      if lock['session'] in self.sessions and now - lock['at'] < IDLE_SECONDS}
        if before != (len(self.sessions), len(self.locks)):
            self.notify()

    def next_expiry(self):
        now = time.monotonic()
        return min([s['seen'] + ONLINE_SECONDS - now for s in self.sessions.values()]
                   + [lock['at'] + IDLE_SECONDS - now for lock in self.locks.values()], default=60)

    def enter(self, sid, email, name, chapter):
        old = self.sessions.get(sid)
        session = {'email': email, 'name': name, 'chapter': chapter,
                   'seen': time.monotonic(), 'turn': old['turn'] + 1 if old else 0}
        self.sessions[sid] = session
        # Leaving a chapter frees it.
        freed = [no for no, lock in self.locks.items() if lock['session'] == sid and no != chapter]
        for no in freed:
            del self.locks[no]
        self.changed.notify_all()  # Let this tab's previous request finish.
        if freed or not old or (old['name'], old['chapter']) != (name, chapter):
            self.notify()
        return session['turn']

    def view(self, sid):
        email = self.sessions.get(sid, {}).get('email')

        def person(other):
            session = self.sessions[other]
            return {'name': session['name'], 'chapter': session['chapter'],
                    'you': bool(email) and session['email'] == email}
        return {
            'seq': self.seq,
            'people': [person(other) for other in self.sessions if other != sid],
            'locks': {no: {'mine': lock['session'] == sid, 'wanted': bool(lock.get('wanted')),
                           **person(lock['session'])} for no, lock in self.locks.items()},
        }

    def missing(self, revision):
        """What a tab at this revision has not loaded: None, 'book', 'all', or parts."""
        if revision < self.book_revision:
            return 'book'
        if revision < self.floor:
            return 'all'
        return {part for part, changed in self.parts.items() if changed > revision} or None


class Live:
    def __init__(self):
        self.lock = threading.Lock()
        self.rooms = {}

    def room(self, id, revision=None):
        with self.lock:
            if id not in self.rooms and revision is not None:
                self.rooms[id] = Room(revision())
            return self.rooms.get(id)

    def wait(self, room, sid, person, seq, revision, timeout, closed=lambda: False):
        """Return when something changes for this tab, or after the timeout."""
        deadline = time.monotonic() + timeout
        with room.changed:
            if sid in room.left:  # A request that was overtaken by the tab closing.
                return {**room.view(sid), 'revision': room.revision}, None
            turn = room.enter(sid, *person)
            while True:
                room.expire()
                missing = room.missing(revision) if revision is not None else None
                left = deadline - time.monotonic()
                session = room.sessions.get(sid)
                if session and session['turn'] == turn and closed():
                    session['seen'] = time.monotonic() - ONLINE_SECONDS + DROPPED_SECONDS
                    room.changed.notify_all()
                    return {**room.view(sid), 'revision': room.revision}, None
                if room.seq != seq or missing or left <= 0 or not session or session['turn'] != turn:
                    if session:
                        session['seen'] = time.monotonic()
                    return {**room.view(sid), 'revision': room.revision}, missing
                room.changed.wait(max(0.01, min(left, 1, room.next_expiry())))

    def held(self, id, sid):
        """Chapters someone else is editing, with their names."""
        room = self.room(id)
        if not room:
            return {}
        with room.changed:
            room.expire()
            return {no: room.sessions[lock['session']]['name']
                    for no, lock in room.locks.items() if lock['session'] != sid}

    def saved(self, id, revision, parts, sid=None, chapter=None):
        """Record a save. Editing the open chapter also claims it."""
        room = self.room(id)
        if not room:
            return
        with room.changed:
            room.revision = max(room.revision, revision)
            for part in parts:
                room.parts[part] = revision
            session = room.sessions.get(sid)
            if session and chapter is not None and session['chapter'] == chapter:
                lock = room.locks.get(chapter)
                if not lock or lock['session'] == sid:
                    room.locks[chapter] = {**(lock or {}), 'session': sid, 'at': time.monotonic()}
                    if not lock:
                        room.notify()
            if parts:
                room.changed.notify_all()

    def replaced(self, id, revision, book=False):
        """The whole state or the book itself changed; tabs reload it."""
        room = self.room(id)
        if room:
            with room.changed:
                room.revision, room.floor = max(room.revision, revision), revision
                room.parts.clear()
                if book:
                    room.book_revision = revision
                room.notify()

    def take(self, room, sid, chapter):
        """Give a chapter to this tab after its editor has had time to save."""
        with room.changed:
            room.expire()
            if sid not in room.sessions:
                raise ValueError('Reconnect before editing this chapter.')
            holder = room.locks.get(chapter)
            if holder and holder['session'] != sid:
                holder['wanted'] = sid
                room.notify()
                room.changed.wait_for(lambda: room.locks.get(chapter) is not holder, HANDOVER_SECONDS)
                holder = room.locks.get(chapter)
                if holder and holder.get('wanted') != sid:
                    return False
            if sid not in room.sessions:
                return False
            room.locks[chapter] = {'session': sid, 'at': time.monotonic()}
            room.notify()
            return True

    def member_changed(self, id, email, editor, member):
        """Wake a person whose access changed, and free chapters they may not edit."""
        room = self.room(id)
        if not room:
            return
        with room.changed:
            theirs = [sid for sid, session in room.sessions.items() if session['email'] == email]
            if not editor:
                room.locks = {no: lock for no, lock in room.locks.items() if lock['session'] not in theirs}
            if not member:
                for sid in theirs:
                    del room.sessions[sid]
            room.notify()

    def release(self, id, sid, chapter=None):
        """Free one chapter, or leave the book when no chapter is given."""
        room = self.room(id)
        if not room:
            return
        with room.changed:
            for no in [no for no, lock in room.locks.items()
                       if lock['session'] == sid and chapter in (None, no)]:
                del room.locks[no]
            if chapter is None:
                room.sessions.pop(sid, None)
                room.left = [*room.left, sid][-200:]
            room.notify()
