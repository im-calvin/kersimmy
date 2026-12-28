
const dialog = document.getElementById('glossary-dialog');
window.readerDialogs.attach(dialog);
const status = document.getElementById('glossary-status');
const bookId = location.pathname.split('/')[2];
// Terms are part of the book's saved state, with the same sync and recovery as drafts.
const storageKey = 'book-' + bookId + ':draft:glossary';
// Earlier releases kept terms only in this browser.
const browserKey = 'reader-glossary-poc:' + bookId;
const uploadedKey = 'reader-glossary-uploaded:' + bookId;
const readOnly = document.documentElement.hasAttribute('data-read-only');
// Terms underline the Chinese source. Shortcuts only expand while typing English.
const lists = [
  {
    name: 'term', table: document.getElementById('glossary-terms'), add: document.getElementById('glossary-add'),
    empty: 'No terms yet.',
    fields: [['chinese', 'Chinese', 200], ['english', 'English', 400], ['note', 'Usage note', 1000]],
  },
  {
    name: 'shortcut', table: document.getElementById('glossary-shortcuts'), add: document.getElementById('shortcut-add'),
    empty: 'No shortcuts yet.',
    fields: [['shortcut', 'Shortcut', 40], ['english', 'English', 400]],
  },
];
const [termList, shortcutList] = lists;
let terms = [];

function read() {
  try {
    const saved = JSON.parse(window.readerStorage.getItem(storageKey) ?? '[]');
    return Array.isArray(saved) ? saved.flatMap(split) : [];
  } catch { return []; }
}

function save(next) {
  terms = next;
  window.readerStorage.setItem(storageKey, JSON.stringify(next));
}

function entry(list, values) {
  return Object.fromEntries(list.fields.map(([field, , maxLength]) =>
    [field, typeof values?.[field] === 'string' ? values[field].slice(0, maxLength) : '']));
}

// Saved entries share one array: only shortcuts have a shortcut field.
// An entry holding both kinds of field becomes one of each.
function split(saved) {
  if (!saved || typeof saved !== 'object') return [];
  if (!Object.hasOwn(saved, 'shortcut')) return [entry(termList, saved)];
  if (!Object.hasOwn(saved, 'chinese')) return [entry(shortcutList, saved)];
  const result = [];
  if (saved.chinese || saved.note || !saved.shortcut) result.push(entry(termList, saved));
  if (saved.shortcut) result.push(entry(shortcutList, saved));
  return result;
}

function uploadBrowserTerms() {
  if (readOnly) return;
  try {
    if (window.localStorage.getItem(uploadedKey)) return;
    const local = JSON.parse(window.localStorage.getItem(browserKey) ?? '[]');
    if (!Array.isArray(local)) return;
    const saved = read(), known = new Set(saved.map(term => JSON.stringify(term)));
    const missing = local.flatMap(split).filter(term => Object.values(term).some(Boolean) && !known.has(JSON.stringify(term)));
    const finish = () => { try { window.localStorage.setItem(uploadedKey, '1'); } catch {} };
    if (!missing.length) return local.length ? finish() : undefined;
    // Keep the browser copy, and mark it uploaded only after the server confirms.
    window.addEventListener('reader-synced', finish, {once: true});
    save([...saved, ...missing]);
  } catch { /* Browser terms remain available for the next visit. */ }
}

function render() {
  for (const list of lists) {
    const {name, table, fields, empty} = list;
    table.replaceChildren();
    const entries = terms.filter(term => Object.hasOwn(term, 'shortcut') === (list === shortcutList));
    if (!entries.length) {
      const cell = table.insertRow().insertCell();
      cell.colSpan = fields.length + 1;
      cell.textContent = empty;
    }
    entries.forEach((term, index) => {
      const row = table.insertRow();
      for (const [field, label, maxLength] of fields) {
        const input = document.createElement('input');
        input.maxLength = maxLength;
        input.setAttribute('aria-label', label + ' for ' + name + ' ' + (index + 1));
        input.value = term[field];
        input.readOnly = readOnly;
        input.addEventListener('input', () => {
          term[field] = input.value;
          save(terms);
        });
        row.insertCell().append(input);
      }
      if (readOnly) { row.insertCell(); return; }
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove ' + name + ' ' + (index + 1));
      remove.addEventListener('click', () => {
        save(terms.filter(saved => saved !== term));
        render();
        (table.rows[index]?.querySelector('input') || list.add).focus();
      });
      row.insertCell().append(remove);
    });
  }
}

// Mirror the book's save status, which the open dialog covers.
const saveStatus = document.getElementById('reader-server-status');
function showSaveStatus() { status.textContent = saveStatus?.textContent ?? ''; }
if (saveStatus) new MutationObserver(showSaveStatus).observe(saveStatus, {childList: true, characterData: true, subtree: true});

document.getElementById('open-glossary').addEventListener('click', () => {
  terms = read();
  render();
  showSaveStatus();
  dialog.showModal();
});
for (const list of lists) {
  list.add.hidden = readOnly;
  list.add.addEventListener('click', () => {
    save([...terms, entry(list, {})]);
    render();
    list.table.lastElementChild.querySelector('input').focus();
  });
}
document.getElementById('glossary-close').addEventListener('click', () => dialog.close());
dialog.addEventListener('keydown', event => event.stopPropagation());

const source = document.getElementById('cn');
const tooltip = document.getElementById('glossary-tooltip');
const tooltipEnglish = document.getElementById('glossary-tooltip-english');
const tooltipNote = document.getElementById('glossary-tooltip-note');
const termDetails = new WeakMap();
let activeTerm;
let shortcuts = new Map();
// The draft editor replaces these as the writer types.
window.readerShortcuts = () => shortcuts;

function hideGlossaryTooltip() {
  activeTerm?.removeAttribute('aria-describedby');
  activeTerm = null;
  tooltip.hidden = true;
}

function showGlossaryTooltip(event) {
  const mark = event.target.closest('.glossary-term');
  if (!mark || mark === activeTerm || dialog.open) return;
  const definition = termDetails.get(mark);
  hideGlossaryTooltip();
  activeTerm = mark;
  tooltipEnglish.textContent = definition.english;
  tooltipNote.textContent = definition.note;
  tooltip.hidden = false;
  mark.setAttribute('aria-describedby', tooltip.id);
  const {clientX, clientY} = event;
  const anchor = [...mark.getClientRects()].find(rect => clientX >= rect.left && clientX <= rect.right
    && clientY >= rect.top && clientY <= rect.bottom) || mark.getBoundingClientRect();
  const {offsetWidth, offsetHeight} = tooltip;
  const gap = 8, edge = 12;
  const below = anchor.bottom + gap;
  const top = below + offsetHeight <= innerHeight - edge ? below : anchor.top - gap - offsetHeight;
  tooltip.style.left = Math.max(edge, Math.min(anchor.left, innerWidth - offsetWidth - edge)) + 'px';
  tooltip.style.top = Math.max(edge, top) + 'px';
}

source.addEventListener('pointerover', showGlossaryTooltip);
source.addEventListener('focusin', showGlossaryTooltip);
source.addEventListener('pointerout', event => {
  if (activeTerm?.contains(event.target) && !activeTerm.contains(event.relatedTarget)) hideGlossaryTooltip();
});
source.addEventListener('focusout', event => {
  if (event.target === activeTerm) hideGlossaryTooltip();
});
source.addEventListener('scroll', hideGlossaryTooltip, {passive: true});
window.addEventListener('resize', hideGlossaryTooltip);
document.addEventListener('pointerdown', event => {
  if (activeTerm && !activeTerm.contains(event.target)) hideGlossaryTooltip();
}, {capture: true});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') hideGlossaryTooltip();
});

function markGlossaryTerms() {
  hideGlossaryTooltip();
  const saved = read();
  shortcuts = new Map();
  for (const term of saved) {
    const shortcut = typeof term?.shortcut === 'string' ? term.shortcut.trim() : '';
    const english = typeof term?.english === 'string' ? term.english.trim() : '';
    if (shortcut && english && !shortcuts.has(shortcut)) shortcuts.set(shortcut, english);
  }
  const definitions = new Map();
  for (const term of saved) {
    if (typeof term?.chinese !== 'string') continue;
    const key = term.chinese.trim();
    const english = typeof term.english === 'string' ? term.english.trim() : '';
    const note = typeof term.note === 'string' ? term.note.trim() : '';
    if (key && (english || note)) definitions.set(key, {english, note});
  }
  const keys = [...definitions.keys()].sort((a, b) => b.length - a.length);
  for (const paragraph of source.querySelectorAll('p')) {
    const text = paragraph.textContent;
    const parts = document.createDocumentFragment();
    let written = 0;
    for (let index = 0; keys.length && index < text.length;) {
      const key = keys.find(candidate => text.startsWith(candidate, index));
      if (!key) { index++; continue; }
      parts.append(text.slice(written, index));
      const mark = document.createElement('span');
      mark.className = 'glossary-term';
      mark.textContent = key;
      mark.tabIndex = 0;
      termDetails.set(mark, definitions.get(key));
      parts.append(mark);
      index += key.length;
      written = index;
    }
    if (written || paragraph.querySelector('.glossary-term')) {
      parts.append(text.slice(written));
      paragraph.replaceChildren(parts);
    }
  }
}
new MutationObserver(markGlossaryTerms).observe(source, {childList:true});
dialog.addEventListener('close', markGlossaryTerms);
// Someone else changed the glossary. Keep the field being filled in focused.
window.addEventListener('reader-glossary', () => {
  terms = read();
  markGlossaryTerms();
  if (!dialog.open) return;
  const field = dialog.contains(document.activeElement) ? document.activeElement : null;
  const label = field?.getAttribute('aria-label'), caret = field?.selectionStart;
  render();
  const again = label && [...dialog.querySelectorAll('input')].find(input => input.getAttribute('aria-label') === label);
  if (again) { again.focus(); again.setSelectionRange(caret, caret); }
});
function start() {
  uploadBrowserTerms();
  markGlossaryTerms();
}
if (window.readerLoaded) start();
else window.addEventListener('reader-loaded', start, {once: true});
