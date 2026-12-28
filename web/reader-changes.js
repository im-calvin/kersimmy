// Work out what changed in a book, and merge changes onto a newer copy.
// tools/reader_changes.py applies the same rules on the server.
window.readerChanges = (() => {
  const chapterFields = {drafts:'', italics:[], offsets:0, alignmentGroups:{}};
  const personalMaps = ['positions', 'times', 'days'];
  const personalFields = ['current', 'fontSize', 'sync', 'wordsPerPage', 'commentAuthor', 'reviewMode', 'reviewFontSize'];
  const anchorFields = ['start', 'end', 'quote', 'detached'];
  const wording = note => JSON.stringify([note?.text || null, note?.replies?.length ? note.replies : null]);
  const sorted = value => Array.isArray(value) ? value.map(sorted) : value && typeof value === 'object'
    ? Object.fromEntries(Object.keys(value).sort().map(name => [name, sorted(value[name])])) : value;
  const same = (a, b) => a === b || JSON.stringify(sorted(a)) === JSON.stringify(sorted(b));
  const keys = (...maps) => [...new Set(maps.flatMap(map => Object.keys(map || {})))];

  const part = (state, no) => Object.fromEntries(Object.entries(chapterFields)
    .map(([field, empty]) => [field, state[field]?.[no] || empty]));
  function setPart(state, no, value) {
    for (const [field, empty] of Object.entries(chapterFields)) {
      state[field] = {...state[field]};
      if (value[field]) state[field][no] = value[field];
      else delete state[field][no];
      if (typeof empty === 'object' && !Object.keys(value[field] || {}).length) delete state[field][no];
    }
  }
  function setNotes(state, no, notes) {
    state.comments = {...state.comments, [no]: notes};
    if (!notes.length) delete state.comments[no];
  }

  // The owner's place, settings and totals sit at the top level of the state.
  const isOwner = (state, email) => !email || !state.owner || state.owner === email;
  const personal = (state, email) => isOwner(state, email) ? state : state.people?.[email] || {};
  function setPersonal(state, email, values) {
    if (isOwner(state, email)) Object.assign(state, values);
    else state.people = {...state.people, [email]: {...state.people?.[email], ...values}};
  }

  // skip lists chapters whose two versions are waiting for a decision.
  function diff(base, local, email, skip = {chapters:[], review:[]}) {
    const changes = {chapters:{}, notes:{}, glossary:[], review:{}, personal:{}};
    for (const no of keys(...[base, local].flatMap(state => Object.keys(chapterFields).map(field => state[field])))) {
      if (skip.chapters.includes(no)) continue;
      const before = part(base, no), after = part(local, no);
      if (!same(before, after)) changes.chapters[no] = {base:before, value:after};
    }
    for (const no of keys(base.comments, local.comments)) {
      if (skip.chapters.includes(no)) continue;
      const before = base.comments?.[no] || [], after = local.comments?.[no] || [];
      if (same(before, after)) continue;
      const text = local.drafts?.[no] || '', notes = [];
      for (const note of after) {
        const old = before.find(other => other.id === note.id) || null;
        if (!same(old, note)) notes.push({id:note.id, base:old, value:note,
          before:text.slice(Math.max(0, note.start - 32), note.start), after:text.slice(note.end, note.end + 32)});
      }
      for (const old of before) if (!after.some(note => note.id === old.id)) notes.push({id:old.id, base:old, value:null});
      if (notes.length) changes.notes[no] = notes;
    }
    if (!same(base.glossary || [], local.glossary || [])) {
      const without = (list, others) => {
        const left = others.map(entry => JSON.stringify(sorted(entry)));
        return list.filter(entry => {
          const index = left.indexOf(JSON.stringify(sorted(entry)));
          if (index >= 0) left.splice(index, 1);
          return index < 0;
        });
      };
      const removed = without(base.glossary || [], local.glossary || []);
      const added = without(local.glossary || [], base.glossary || []);
      for (let i = 0; i < Math.max(removed.length, added.length); i++)
        changes.glossary.push([removed[i] ?? null, added[i] ?? null]);
    }
    for (const no of keys(base.reviewEnglish, local.reviewEnglish)) {
      const before = base.reviewEnglish?.[no] || '', after = local.reviewEnglish?.[no] || '';
      if (before !== after && !skip.review.includes(no)) changes.review[no] = {base:before, value:after};
    }
    const mine = personal(base, email), now = personal(local, email);
    for (const field of personalFields) if (!same(mine[field], now[field]) && now[field] !== undefined) changes.personal[field] = now[field];
    for (const field of personalMaps) {
      const changed = Object.entries(now[field] || {}).filter(([key, value]) => !same(mine[field]?.[key], value));
      if (changed.length) changes.personal[field] = Object.fromEntries(changed);
    }
    return changes;
  }
  const isEmpty = changes => Object.values(changes).every(group => !Object.keys(group).length);

  function anchor(text, note, before, after) {
    const {quote} = note;
    if (note.detached || !quote) return note;
    const found = [];
    for (let at = text.indexOf(quote); at >= 0; at = text.indexOf(quote, at + 1)) {
      const end = at + quote.length;
      let left = 0, right = 0;
      while (left < before.length && at > left && before[before.length - 1 - left] === text[at - left - 1]) left++;
      while (right < after.length && end + right < text.length && after[right] === text[end + right]) right++;
      found.push({at, left, right});
    }
    const exact = found.find(hit => hit.at === note.start && hit.left === before.length && hit.right === after.length);
    const near = found.filter(hit => hit.left && hit.left === before.length || hit.right && hit.right === after.length)
      .sort((a, b) => b.left + b.right - a.left - a.right || Math.abs(a.at - note.start) - Math.abs(b.at - note.start));
    const hit = exact || near[0] || (found.length === 1 ? found[0] : null);
    if (hit?.at === note.start) return note;
    return hit ? {...note, start:hit.at, end:hit.at + quote.length, detached:false} : {...note, detached:true};
  }

  // Put unsaved changes back on top of the copy the server has now. Only text
  // that also changed there needs a decision; this browser's version stays.
  function reapply(remote, changes, email, asOwner) {
    const local = {...remote}, conflicts = {chapters:[], review:[]};
    for (const [no, {base, value}] of Object.entries(changes.chapters)) {
      const current = part(remote, no);
      if (!same(current, part({}, no)) || base) {
        if (!same(current, value) && !(base && same(current, base))) conflicts.chapters.push(no);
      }
      setPart(local, no, value);
      if (current.drafts !== value.drafts) setNotes(local, no, (remote.comments?.[no] || []).map(note =>
        anchor(value.drafts, note, current.drafts.slice(Math.max(0, note.start - 32), note.start), current.drafts.slice(note.end, note.end + 32))));
    }
    for (const [no, list] of Object.entries(changes.notes)) {
      const notes = [...(local.comments?.[no] || [])], text = local.drafts?.[no] || '';
      for (const {id, base, value, before = '', after = ''} of list) {
        const index = notes.findIndex(note => note.id === id);
        // Comment text is never lost: two edits keep both, and an edit beats a delete.
        if (!value) { if (index >= 0 && wording(notes[index]) === wording(base)) notes.splice(index, 1); continue; }
        const changed = keys(base, value).filter(key => !same(base?.[key], value[key]));
        const placed = anchor(text, value, before, after);
        if (index < 0) { if (!base || wording(value) !== wording(base)) notes.push(placed); continue; }
        if (wording(value) !== wording(base) && ![wording(base), wording(value)].includes(wording(notes[index]))) {
          notes.splice(index + 1, 0, {...placed, id:crypto.randomUUID?.() || String(Date.now()) + Math.random()});
          continue;
        }
        notes[index] = {...notes[index]};
        for (const key of changed) notes[index][key] = anchorFields.includes(key) ? placed[key] : value[key];
        if (changed.some(key => anchorFields.includes(key))) for (const key of anchorFields) if (key in placed) notes[index][key] = placed[key];
      }
      setNotes(local, no, notes);
    }
    const glossary = [...(remote.glossary || [])];
    for (const [old, next] of changes.glossary) {
      const index = glossary.findIndex(entry => same(entry, old));
      const wanted = next && !glossary.some(entry => same(entry, next)) ? [next] : [];
      if (index >= 0) glossary.splice(index, 1, ...wanted);
      else glossary.push(...wanted);
    }
    local.glossary = glossary;
    local.reviewEnglish = {...remote.reviewEnglish};
    for (const [no, {base, value}] of Object.entries(changes.review)) {
      const current = remote.reviewEnglish?.[no] || '';
      if (current !== value && current !== base) conflicts.review.push(no);
      local.reviewEnglish[no] = value;
    }
    if (asOwner === undefined || asOwner === isOwner(remote, email)) {
      const record = personal(remote, email), values = {...changes.personal};
      for (const field of personalMaps) if (values[field]) values[field] = {...record[field], ...values[field]};
      setPersonal(local, email, values);
    }
    return {local, conflicts};
  }
  return {part, setPart, setNotes, isOwner, personal, setPersonal, diff, isEmpty, reapply, same, personalFields, personalMaps};
})();
