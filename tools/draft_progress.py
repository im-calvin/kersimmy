"""Daily tracking and glossary shortcuts embedded in the draft template."""

CSS = """
#days-title{font-size:14px;margin:0 0 .6rem;color:var(--ink)}
#days{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(14,minmax(0,1fr));gap:4px}
#days li{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:10.5px;color:var(--heading);
  font-variant-numeric:tabular-nums;white-space:nowrap}
#days .amount{min-height:1.3em;line-height:1.3}
#days .column{height:72px;width:100%;display:flex;align-items:flex-end;border-bottom:1px solid var(--line)}
#days .column i{display:block;width:100%;background:var(--accent-line);border-radius:3px 3px 0 0}
#days .date{white-space:normal;text-align:center}
#days li.today{color:var(--ink);font-weight:600}
@media(max-width:560px){#days .amount{display:none}}
"""

JS = r"""
/* ---------- daily tracking ---------- */
const DKEY='__PFX__draft:days';
let days=readDays();
function readDays(){
  try{const value=JSON.parse(localStorage.getItem(DKEY)||'{}');return value&&typeof value==='object'?value:{}}
  catch{return{}}
}
function dayKey(date=new Date()){
  return date.getFullYear()+'-'+String(date.getMonth()+1).padStart(2,'0')+'-'+String(date.getDate()).padStart(2,'0');
}
function daysAgo(n){const date=new Date();date.setHours(12,0,0,0);date.setDate(date.getDate()-n);return date}
/* Source characters up to the last paragraph the translation reaches, using
   the same offsets and ranges as sync. */
function translatedCharacters(){
  const english=bodyText().split('\n').filter(line=>line.trim()).length;
  if(!english)return 0;
  return chap(cur).paras.slice(0,Math.max(0,sourceRange(english)[1])).reduce((total,p)=>total+p.length,0);
}
/* Net characters: deleting text lowers the day's total. Chapter loads and draft
   imports reset the baseline in load(), so they never count as writing. */
function recordDay(elapsed){
  const day=days[dayKey()]||={characters:0,time:0}, characters=translatedCharacters();
  day.characters=(day.characters||0)+characters-chapterCharacters;
  day.time+=elapsed;
  chapterCharacters=characters;
}
function renderDays(){
  const today=dayKey();
  const recent=Array.from({length:14},(_,i)=>daysAgo(13-i));
  const most=Math.max(1,...recent.map(date=>days[dayKey(date)]?.characters||0));
  document.getElementById('days').innerHTML=recent.map(date=>{
    const key=dayKey(date), {characters:amount=0,time=0}=days[key]||{};
    const shown=date.toLocaleDateString([],{month:'short',day:'numeric'});
    const label=shown+': '+amount.toLocaleString()+' Chinese characters, '+fmtDur(time);
    return '<li title="'+esc(label)+'" aria-label="'+esc(label)+'"'+(key===today?' class="today"':'')+'>'
      +'<span class="amount">'+(amount?amount.toLocaleString():'')+'</span>'
      +'<span class="column"><i style="height:'+(Math.max(0,amount)/most*100).toFixed(1)+'%"></i></span>'
      +'<span class="date">'+esc(shown)+'</span></li>';
  }).join('');
}

/* ---------- glossary shortcuts ---------- */
/* Typing a glossary shortcut replaces it with its English term. The typed text
   lands first, so one undo restores it. A shortcut that could still grow into
   another word (lowercase letters, or the start of a longer shortcut) waits
   for the space, punctuation or line break after it. */
let expandingShortcut=false;
function expandShortcut(event){
  if(event.inputType==='historyUndo'){
    // Undo reselects the shortcut; the next key must not overwrite it.
    const [start,end]=editorOffsets();
    if(start<end&&window.readerShortcuts?.().has(ta.value.slice(start,end)))ta.setSelectionRange(end,end);
    return;
  }
  if(expandingShortcut||event.isComposing||!['insertText','insertParagraph','insertLineBreak'].includes(event.inputType))return;
  const shortcuts=window.readerShortcuts?.();
  if(!shortcuts?.size)return;
  const [caret,selectionEnd]=editorOffsets();
  if(caret!==selectionEnd)return;
  const text=ta.value, wordCharacter=/[\p{L}\p{N}]/u;
  if(wordCharacter.test(text[caret]||''))return;
  const keys=[...shortcuts.keys()].sort((a,b)=>b.length-a.length);
  const waits=key=>/\p{Ll}/u.test(key)||keys.some(other=>other!==key&&other.startsWith(key));
  for(const key of keys){
    const end=waits(key)?caret-1:caret, start=end-key.length;
    if(start<0||text.slice(start,end)!==key||wordCharacter.test(text[start-1]||''))continue;
    if(end<caret&&wordCharacter.test(text[end]))continue;
    const english=shortcuts.get(key);
    expandingShortcut=true;
    try{ta.setRangeText(english,start,end,'end')}finally{expandingShortcut=false}
    if(end<caret)ta.setSelectionRange(start+english.length+caret-end,start+english.length+caret-end);
    return;
  }
}
ta.addEventListener('input',expandShortcut);
"""
