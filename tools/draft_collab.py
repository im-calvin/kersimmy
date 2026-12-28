"""Hosted drafts only: the chapter lock bar and other people's changes in place."""

CSS = """
#chapter-bar{display:flex;flex-wrap:wrap;align-items:center;gap:.6rem;padding:.4rem 1.7rem;
  font-size:13px;color:var(--ink);background:var(--accent-soft);border-bottom:1px solid var(--line)}
#chapter-bar button{border:1px solid var(--line);background:var(--control);color:var(--ink)}
#reader-people{max-width:18rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--heading)}
:root[data-chapter-locked] :is(#italic,[onclick="resetAlign()"]){visibility:hidden}
:root[data-chapter-locked] #ta{outline:0}
"""

JS = r"""
/* Storage already holds the merged copy. Keep this reader's place, selection
   and open comment while the open chapter's text changes underneath. */
window.readerRefresh=changed=>{
  store=read();offs=readOffs();comments=readComments();italics=readItalics();times=readTimes();days=readDays();
  try{alignmentGroups=JSON.parse(localStorage.getItem(GKEY)||'{}')||{}}catch{alignmentGroups={}}
  if(document.getElementById('stats').classList.contains('on'))renderStats();
  if(!changed.includes(String(cur)))return;
  const before=ta.value, after=store[cur]||'';
  const {start,oldEnd,newEnd}=editedSpan(before,after), shift=newEnd-oldEnd;
  const selection=hasEditorSelection()?[ta.selectionStart,ta.selectionEnd]:null, caret=editorSelection;
  // Hold the first visible line still, even when lines above it change.
  const pane=ta.getBoundingClientRect(), rows=[...ta.children];
  let row=rows.findIndex(line=>line.getBoundingClientRect().bottom>pane.top);
  const top=row<0?0:rows[row].getBoundingClientRect().top, scrollTop=ta.scrollTop;
  const lines=text=>text.split('\n').length;
  if(row>=lines(before.slice(0,oldEnd)))row+=lines(after)-lines(before);
  clearReadingHighlight();clearFound();
  ta.value=after;
  ta.scrollTop=scrollTop;
  const line=ta.children[row];
  if(scrollTop&&line)ta.scrollTop+=line.getBoundingClientRect().top-top;
  englishScrollTop=ta.scrollTop;foundInSource=true;
  const move=offset=>offset<=start?offset:offset>=oldEnd?offset+shift:Math.min(offset,newEnd);
  editorSelection=caret.map(move);
  if(selection)ta.setSelectionRange(...selection.map(move));
  if(commentDialog.open&&commentSelection&&oldEnd<=commentSelection.start){
    commentSelection.start+=shift;commentSelection.end+=shift;
  }
  annotationText=after;
  drawCommentHighlights();
  chapterCharacters=translatedCharacters();count();
  if(ind.textContent==='empty'&&after)ind.textContent='saved';
  if(commentDialog.open)renderComments();
};
"""
