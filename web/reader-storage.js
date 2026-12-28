// Storage adapter only. Editing, statistics, search and review are implemented
// by the original Python templates in tools/build_draft.py/build_sync.py.
// Saves send only what changed (reader-changes.js). A live request reports other
// people's changes, who is here, and which chapters are being edited.
window.readerStart = async function(config, startOriginal) {
  const enableEditors=enabled=>{document.querySelectorAll('textarea').forEach(el=>el.disabled=!enabled);document.querySelectorAll('[contenteditable]').forEach(el=>el.contentEditable=String(enabled))};
  enableEditors(false);
  // Read-only mode is a per-browser choice made in the library. It never sends
  // state to the server; only this reader's place is kept, in this browser.
  // Viewers of a shared book always get the same page.
  const readOnly=config.viewer||(()=>{try{return window.localStorage.getItem('kersimmy-read-only')==='1'}catch{return false}})();
  if(readOnly)document.documentElement.dataset.readOnly='';
  if(config.viewer)document.documentElement.dataset.viewer='';
  const viewKey='kersimmy-read-only-view:'+config.id;
  const viewSuffixes=['draft:cur','draft:pos','draft:off','draft:fs','draft:wpp','draft:sync','sync:mode','sync:fs'];
  function rememberView(){
    const view=Object.fromEntries(viewSuffixes.map(suffix=>[suffix,memory[config.prefix+suffix]]).filter(([,value])=>value!==undefined));
    try{window.localStorage.setItem(viewKey,JSON.stringify(view))}catch{}
  }
  function restoreView(){
    let view;
    try{view=JSON.parse(window.localStorage.getItem(viewKey)||'null')}catch{}
    if(!view||typeof view!=='object')return;
    for(const suffix of viewSuffixes)if(typeof view[suffix]==='string')memory[config.prefix+suffix]=view[suffix];
    if(!book.chapters.some(c=>String(c.no)===memory[config.prefix+'draft:cur']))memory[config.prefix+'draft:cur']=String(book.chapters[0].no);
  }
  // Block editing shortcuts and alignment gestures before the template sees them.
  document.addEventListener('keydown',e=>{
    const key=e.key.toLowerCase();
    if((e.metaKey||e.ctrlKey)&&(key==='i'&&(readOnly||locked())||(readOnly&&e.shiftKey&&e.code==='KeyM'))){e.preventDefault();e.stopImmediatePropagation()}
  },true);
  for(const type of ['mousedown','click'])document.addEventListener(type,e=>{
    if((readOnly||locked())&&(e.altKey||e.shiftKey)&&e.target.closest?.('#cn'))e.stopImmediatePropagation();
  },true);
  const status=document.createElement('div');status.id='reader-server-status';status.setAttribute('role','status');
  const toolbar=document.querySelector('header');
  const draft=config.mode==='draft';
  const compactStatus=toolbar.hasAttribute('data-save-state');
  const recovery=document.createElement('button');recovery.textContent='Download recovery backup';
  recovery.hidden=draft;
  const key='original-reader-pending:'+config.id;
  const offlineCopy=config.mode==='draft'?window.readerOffline?.(config.id):null;
  const {part,setPart,setNotes,isOwner,personal,setPersonal,diff,isEmpty,reapply,same}=window.readerChanges;
  // state is the copy last agreed with the server; memory holds the reader's own.
  let state,book,email='',memory={},pending=false,blocked=false,saving=false,timer,generation=0,suppress=false,batchDepth=0,batchChanged=false;
  let offline=false,recoveryValue=null,inflight=null,savedRevision=0,behind=false;
  // Text with two versions stays out of saves until the reader picks one.
  const conflicts={chapters:[],review:[]}, theirs={chapters:{},review:{}};
  let session=Date.now().toString(36)+Math.random().toString(36).slice(2);
  let room={people:[],locks:{}}, seq='', wake=()=>{}, started=false, closing=false;
  const defaults={italics:{},comments:{},drafts:{},positions:{},offsets:{},alignmentGroups:{},times:{},days:{},current:null,fontSize:19,smart:false,sync:true,wordsPerPage:null,reviewEnglish:{},reviewMode:'chapter',reviewFontSize:19,legacyStorage:{},glossary:[],commentAuthor:''};
  const shared=[['italics','draft:italics'],['comments','draft:comments'],['drafts','draft:en'],['offsets','draft:off'],['alignmentGroups','draft:alignment-groups'],['reviewEnglish','sync:en']];
  const totals=[['positions','draft:pos'],['times','draft:time'],['days','draft:days']];
  const saveLabels={saved:'Saved',saving:'Saving',offline:'Offline',error:'Save error',readonly:'Read-only'};
  const show=(text,error=false,phase='saved')=>{
    status.textContent=text;
    status.classList.toggle('error',error);
    if(draft)recovery.hidden=!error||!book;
    if(compactStatus){
      toolbar.dataset.saveState=error&&(!offline||blocked||!book)?'error':offline?'offline':phase;
      summary.setAttribute('aria-label',`${saveLabels[toolbar.dataset.saveState]} · Save status`);
      detail.textContent=summary.title=text;
      retry.hidden=!error||!pending||blocked;
      if(error&&(blocked||!book))menu.open=true;
    }
  };
  async function request(path,method='GET',body,withRelease=false) {
    let response;
    try {response=await fetch('/api/'+path,{method,headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined,cache:'no-store'});}
    catch {const e=new Error('Connection lost. Work is saved on this device and will retry.');e.retry=true;throw e;}
    if(!response.ok){
      const data=await response.json().catch(()=>({}));
      const e=new Error(data.error||'Server request failed');e.conflict=response.status===409;e.retry=response.status>=500;throw e;
    }
    const data=await response.json();
    return withRelease?{data,release:response.headers.get('X-Kersimmy-Release')}:data;
  }
  function populate(source) {
    const p=config.prefix, own={...source,...(isOwner(source,email)?{}:Object.fromEntries([...window.readerChanges.personalFields,...window.readerChanges.personalMaps].map(field=>[field,defaults[field]]))),...personal(source,email)};
    memory={};
    for(const [field,suffix] of shared)memory[p+suffix]=JSON.stringify(source[field]||{});
    for(const [field,suffix] of totals)memory[p+suffix]=JSON.stringify(own[field]||{});
    memory[p+'draft:glossary']=JSON.stringify(source.glossary||[]);
    memory[p+'draft:comment-author']=typeof own.commentAuthor==='string'?own.commentAuthor:'';
    memory[p+'draft:cur']=String(own.current ?? book.chapters[0].no);
    memory[p+'draft:fs']=(own.fontSize||19)+'px';memory[p+'draft:smart']='0';
    memory[p+'draft:sync']=own.sync===false?'0':'1';memory[p+'draft:wpp']=String(own.wordsPerPage||book.wordsPerPage||250);
    memory[p+'sync:mode']=own.reviewMode||'chapter';memory[p+'sync:fs']=(own.reviewFontSize||19)+'px';
  }
  function snapshot() {
    const p=config.prefix, result={...state}, own={};
    for(const [field,suffix] of shared)result[field]=JSON.parse(memory[p+suffix]||'{}');
    for(const [field,suffix] of totals)own[field]=JSON.parse(memory[p+suffix]||'{}');
    result.glossary=JSON.parse(memory[p+'draft:glossary']||'[]');
    own.commentAuthor=memory[p+'draft:comment-author']||'';
    own.current=Number(memory[p+'draft:cur']);own.fontSize=parseFloat(memory[p+'draft:fs']);
    own.sync=memory[p+'draft:sync']!=='0';own.wordsPerPage=Number(memory[p+'draft:wpp']);
    own.reviewMode=memory[p+'sync:mode'];own.reviewFontSize=parseFloat(memory[p+'sync:fs']);
    result.smart=false;
    setPersonal(result,email,own);
    return result;
  }
  const chapter=()=>String(memory[config.prefix+'draft:cur']);
  // Copy a chapter's text and comments from one state to another.
  function copyChapter(target,no,source){setPart(target,no,part(source,no));setNotes(target,no,source.comments?.[no]||[])}
  // Work saved by a release that sent the whole book: find what it had changed.
  async function legacyChanges(saved,remote){
    const local={...defaults,...saved.state};
    const base=Math.min(saved.revision,Number.isSafeInteger(saved.state.revision)?saved.state.revision:saved.revision);
    const own=remote.lastSave&&remote.lastSave.revision===remote.revision&&saved.sent?.includes(remote.lastSave.id);
    if(own||base===(remote.revision||0))return diff(remote,local,'');
    const copy=(await offlineCopy?.load().catch(()=>null))?.state;
    if(copy&&(copy.revision||0)===base)return diff({...defaults,...copy},local,'');
    // The original is gone. Both versions of anything different are kept.
    const changes=diff(remote,local,'');
    for(const change of [...Object.values(changes.chapters),...Object.values(changes.review)])change.base=null;
    for(const no of Object.keys(changes.notes))changes.notes[no]=changes.notes[no].filter(change=>change.value).map(change=>({...change,base:null}));
    changes.glossary=changes.glossary.filter(([,next])=>next).map(([,next])=>[null,next]);
    return changes;
  }
  // Which unsaved changes remain, given whether the last request arrived.
  function savedChanges(saved,remote){
    const landed=saved.inflight&&(remote.saves||[]).find(entry=>entry[0]===saved.inflight.id);
    if(!landed)return saved.changes;
    const rest=saved.inflight.after;
    for(const no of [...landed[1],...saved.conflicts.chapters]){
      if(saved.changes.chapters[no])rest.chapters[no]=saved.changes.chapters[no];
      if(saved.changes.notes[no])rest.notes[no]=saved.changes.notes[no];
    }
    for(const no of [...landed[2],...saved.conflicts.review])if(saved.changes.review[no])rest.review[no]=saved.changes.review[no];
    return rest;
  }
  function recover() {
    try {
      const local=snapshot();
      // An earlier release reads state and revision; this one reads the changes.
      // With a decision waiting, no revision matches, so it cannot save over the other version.
      const revision=conflicts.chapters.length||conflicts.review.length?-1:state.revision||0;
      const value=JSON.stringify({state:{...local,revision},revision,sent:[],changes:diff(state,local,email),
        asOwner:isOwner(state,email),conflicts,
        inflight:inflight&&{id:inflight.id,changes:inflight.changes,chapter:inflight.chapter,asOwner:inflight.asOwner,after:diff(inflight.local,local,email)}});
      localStorage.setItem(key,value);
      recoveryValue=value;
      return true;
    } catch {show('Local recovery is full. Download a recovery backup; keep this page open.',true);return false;}
  }
  function clearRecovery() {
    if(recoveryValue!==null&&localStorage.getItem(key)===recoveryValue)localStorage.removeItem(key);
  }
  function queue() {
    if(readOnly){rememberView();return}
    if(batchDepth){batchChanged=true;return}
    pending=true;generation++;
    if(!blocked)show(offline?'Offline. Saving on this device.':'Saving to server…',false,'saving');
    recover();
    clearTimeout(timer);timer=setTimeout(save,400);
  }
  window.readerStorage={get length(){return Object.keys(memory).length},key:i=>Object.keys(memory)[i]??null,
    getItem:name=>memory[name]??null,setItem(name,value){value=String(value);if(memory[name]===value)return;memory[name]=value;if(!suppress)queue();if(started&&name===config.prefix+'draft:cur'){renderRoom();wake()}},
    removeItem(name){delete memory[name];if(!suppress)queue()},
    batch(write){
      batchDepth++;
      try{write()}
      finally{
        batchDepth--;
        if(!batchDepth&&batchChanged){batchChanged=false;queue()}
      }
    }};
  function settled(){
    pending=false;
    const waiting=[...conflicts.chapters,...conflicts.review];
    if(waiting.length){
      recover();
      show(waiting.map(chapterName).join(', ')+' changed elsewhere. Your version is kept on this device.',true);
    }else{clearRecovery();show('Synced to server')}
    window.dispatchEvent(new Event('reader-synced'));
    if(behind){behind=false;wake()}
  }
  const chapterName=no=>{const c=book.chapters.find(c=>String(c.no)===String(no));return (c?.volume?c.volume+' · ':'')+'第'+(c?.number??no)+'章'};
  // The server has these changes. Parts it refused keep the other version aside.
  function accept(result){
    const before=state, local=snapshot();
    state={...inflight.local,revision:before.revision};
    if(email&&!before.owner)state.owner=email;
    for(const no of conflicts.chapters)copyChapter(state,no,before);
    for(const no of conflicts.review)state.reviewEnglish={...state.reviewEnglish,[no]:before.reviewEnglish?.[no]||''};
    for(const [no,other] of Object.entries(result.conflicts.chapters)){
      copyChapter(state,no,before);
      if(same(part({drafts:{[no]:other.drafts},italics:{[no]:other.italics},offsets:{[no]:other.offsets},alignmentGroups:{[no]:other.alignmentGroups}},no),part(local,no)))continue;
      setPart(state,no,other);
      theirs.chapters[no]=other;
      if(!conflicts.chapters.includes(no))conflicts.chapters.push(no);
    }
    for(const [no,text] of Object.entries(result.conflicts.review)){
      state.reviewEnglish={...state.reviewEnglish,[no]:text};theirs.review[no]=text;
      if(!conflicts.review.includes(no))conflicts.review.push(no);
    }
    if(result.previous===before.revision&&!result.adjusted)state.revision=result.revision;
    else behind=true;
    savedRevision=Math.max(savedRevision,result.revision);
    renderRoom();
  }
  async function save() {
    clearTimeout(timer);
    if(saving||blocked||!pending)return;
    if(!inflight){
      const local=snapshot(), changes=diff(state,local,email,conflicts);
      if(isEmpty(changes)){settled();return}
      inflight={id:Date.now().toString(36)+Math.random().toString(36).slice(2),changes,local,chapter:chapter(),asOwner:isOwner(state,email),version:generation};
    }
    saving=true;recover();
    try {
      // After a lost reply, the same request goes again so it applies only once.
      const {id,changes,asOwner,version}=inflight;
      const result=await request('books/'+config.id+'/changes','PUT',{id,session,chapter:config.mode==='draft'?inflight.chapter:null,asOwner,changes});
      accept(result);
      inflight=null;offline=false;
      let cached=true;
      if(offlineCopy){
        recover();
        cached=await offlineCopy.remember(state).then(()=>true,()=>false);
      }
      if(version===generation){settled();if(!cached)recover()}
      else recover();
    } catch(e) {
      blocked=!e.retry;offline=!!e.retry;
      show(e.message,true);recover();
    } finally {
      saving=false;
      if(pending&&!blocked)timer=setTimeout(save,offline?1500:0);
    }
  }
  // Save everything typed so far, waiting only briefly.
  async function flush(ms){
    window.readerCommit?.();
    const end=Date.now()+ms;
    while((pending||saving)&&!blocked&&Date.now()<end){save();await new Promise(resolve=>setTimeout(resolve,50))}
    return !pending&&!saving;
  }

  // ---------- other people ----------
  function applyRemote(message){
    const local=snapshot(), mine=personal(state,email), before=state;
    let next, totalsNow;
    if(message.state){
      next={...defaults,...message.state};
      totalsNow=personal(next,email);
    }else{
      const {owner,chapters,review,glossary,personal:record}=message.updates;
      next={...state,owner};
      for(const [no,value] of Object.entries(chapters)){setPart(next,no,value);setNotes(next,no,value.comments)}
      next.reviewEnglish={...next.reviewEnglish,...review};
      if(glossary)next.glossary=glossary;
      totalsNow=record;
    }
    // This tab keeps its own place and settings; only the totals are shared.
    const own={...Object.fromEntries([...window.readerChanges.personalFields,'positions'].map(field=>[field,mine[field]])),times:totalsNow.times||{},days:totalsNow.days||{}};
    setPersonal(next,email,own);
    next.revision=message.revision;
    const merged={...next};
    for(const no of [...conflicts.chapters]){
      theirs.chapters[no]={...part(next,no),comments:next.comments?.[no]||[]};
      setNotes(next,no,before.comments?.[no]||[]);
      copyChapter(merged,no,local);
      if(same(part(next,no),part(merged,no)))dropConflict('chapters',no);
    }
    for(const no of conflicts.review){theirs.review[no]=next.reviewEnglish?.[no]||'';merged.reviewEnglish={...merged.reviewEnglish,[no]:local.reviewEnglish[no]}}
    const numbers=book.chapters.map(c=>String(c.no));
    const changed=numbers.filter(no=>!same(part(local,no),part(merged,no))||!same(local.comments?.[no]||[],merged.comments?.[no]||[]));
    const glossaryChanged=!same(local.glossary,merged.glossary);
    const reviewChanged=!same(local.reviewEnglish,merged.reviewEnglish);
    state=next;populate(merged);
    if(conflicts.chapters.length||conflicts.review.length)recover();
    offlineCopy?.remember(state).catch(()=>{});
    if(draft){
      suppress=true;try{window.readerRefresh(changed)}finally{suppress=false}
      if(glossaryChanged)window.dispatchEvent(new Event('reader-glossary'));
    }else if(reviewChanged)location.reload();
  }
  function dropConflict(kind,no){conflicts[kind]=conflicts[kind].filter(other=>other!==no);delete theirs[kind][no]}
  const clean=()=>!pending&&!saving&&!blocked&&!document.querySelector('.app-confirm[open]')&&!window.readerHasUnsaved?.();
  // Returns false while unsaved work here has to be sent first.
  function receive(data){
    room=data;seq=data.seq;
    renderRoom();
    if(!data.state&&!data.updates)return true;
    if(draft)window.readerCommit?.();
    if(pending||saving||blocked||data.revision<savedRevision||(!draft&&window.readerHasUnsaved?.())){behind=true;return false}
    applyRemote(data);
    return true;
  }
  let handing=false;
  async function handOver(){
    // Someone is taking this chapter. Send the last edits, then let go of it.
    if(handing)return;
    handing=true;
    const no=Object.keys(room.locks).find(no=>room.locks[no].mine&&room.locks[no].wanted);
    try{if(await flush(2000))await request('books/'+config.id+'/release','PUT',{session,chapter:no})}
    catch{/* The server hands it over after a short wait. */}
    finally{handing=false}
  }
  // Closing notices can be lost, so a reloaded tab also reports its earlier self.
  const leftKey='reader-left:'+config.id;
  // Deleted, no longer shared, or signed out. Unsent work stays on this device.
  async function lostAccess(){
    window.readerCommit?.();
    if(!pending&&!saving&&!conflicts.chapters.length&&!conflicts.review.length&&!window.readerHasUnsaved?.()){location.href='/';return}
    recover();blocked=true;clearTimeout(timer);room={people:[],locks:{}};renderRoom();
    show('You can no longer open this book. Your unsaved work is on this device.',true);
  }
  async function live(){
    let failures=0, left=null;
    try{left=window.sessionStorage.getItem(leftKey);window.sessionStorage.removeItem(leftKey)}catch{}
    for(;;){
      const controller=new AbortController();
      if(closing)await new Promise(resolve=>{wake=resolve});
      let woken=false, wakeSleep;
      const sleep=ms=>woken?null:new Promise(resolve=>{wakeSleep=resolve;setTimeout(resolve,ms)});
      wake=()=>{woken=true;controller.abort();wakeSleep?.()};
      const pull=!pending&&!saving&&!blocked, hidden=document.hidden;
      const query=new URLSearchParams({session,seq,name:memory[config.prefix+'draft:comment-author']||'',wait:hidden?'0':'1'});
      if(draft)query.set('chapter',chapter());
      if(left)query.set('left',left);
      if(pull)query.set('revision',state.revision||0);
      try{
        const response=await fetch('/api/books/'+config.id+'/live?'+query,{cache:'no-store',signal:controller.signal});
        if(response.status===404||response.status===403){await lostAccess();return}
        if(!response.ok)throw Error('Live updates unavailable');
        const data=await response.json();
        if(data.role&&(data.role==='viewer')!==!!config.viewer){window.readerCommit?.();if(pending)recover();location.reload();return}
        failures=0;left=null;
        if(offline&&!pending){offline=false;settled()}
        const release=response.headers.get('X-Kersimmy-Release');
        const outdated=data.reload||(config.release&&release!==config.release);
        if(outdated&&!hidden&&clean()){location.reload();return}
        const applied=receive(data);
        if(applied&&pull&&!pending&&!saving&&data.revision>=savedRevision&&!data.reload)state.revision=Math.max(state.revision||0,data.revision);
        if(Object.values(room.locks).some(lock=>lock.mine&&lock.wanted))handOver();
        if(hidden)await sleep(10000);
        else if(outdated)await sleep(3000);
        else if(!applied)await sleep(200);
      }catch{
        if(woken)continue;
        // Offline, nobody else's lock can be known.
        if(++failures>1&&(room.people.length||Object.keys(room.locks).length)){room={people:[],locks:{}};renderRoom()}
        await sleep(failures>1?3000:500);
      }
    }
  }
  function locked(){
    const lock=started&&draft?room.locks[chapter()]:null;
    return !!lock&&(!lock.mine||lock.wanted);
  }
  const chapterBar=document.createElement('div'), barText=document.createElement('span');
  chapterBar.id='chapter-bar';chapterBar.hidden=true;barText.setAttribute('role','status');
  const action=(label,run)=>{const button=document.createElement('button');button.type='button';button.textContent=label;button.onclick=async()=>{button.disabled=true;try{await run()}catch(e){show(e.message,true)}finally{button.disabled=false}};return button};
  const takeButton=action('Take over',async()=>{if(await take(chapter()))window.readerFocus()});
  const mineButton=action('Keep mine',()=>decide(true)), theirsButton=action('Use other version',()=>decide(false));
  chapterBar.append(barText,takeButton,mineButton,theirsButton);
  const people=document.createElement('span');people.id='reader-people';people.hidden=true;
  function openConflict(){
    if(draft&&conflicts.chapters.includes(chapter()))return ['chapters',chapter()];
    return conflicts.review.length&&!draft?['review',conflicts.review[0]]:null;
  }
  const personName=person=>person.you?'You (another window)':person.name||'Another window';
  function renderRoom(){
    if(!started)return;
    const conflict=openConflict(), lock=draft?room.locks[chapter()]:null, wasHidden=chapterBar.hidden;
    const away=!!lock&&!lock.mine;
    chapterBar.hidden=!conflict&&!away||readOnly&&!away;
    const words=conflict?chapterName(conflict[1])+' changed elsewhere':away?personName(lock)+(lock.you?': editing here':' is editing'):'';
    if(barText.textContent!==words)barText.textContent=words;
    takeButton.hidden=!!conflict||!away||readOnly;
    mineButton.hidden=theirsButton.hidden=!conflict;
    const others=[...new Set(room.people.map(person=>personName(person)+(person.chapter?' '+chapterName(person.chapter):'')))];
    people.hidden=!others.length;
    people.textContent=people.title=others.join(', ');
    if(!draft)return;
    const editor=document.getElementById('ta'), editable=String(!readOnly&&!locked());
    document.documentElement.toggleAttribute('data-chapter-locked',locked());
    editor.tabIndex=0;
    if(editor.contentEditable!==editable)editor.contentEditable=editable;
    if(wasHidden!==chapterBar.hidden)window.dispatchEvent(new Event('resize'));
  }
  async function take(no){
    for(let attempt=0;attempt<3;attempt++){
      if(!await flush(5000))throw Error('Your last changes are not saved yet. Try again when they are.');
      const data=await request('books/'+config.id+'/take','PUT',{session,chapter:no,revision:state.revision||0,name:memory[config.prefix+'draft:comment-author']||''});
      if(data.reload){location.reload();return false}
      if(receive(data))return data.taken;
    }
    return false;
  }
  async function decide(keepMine){
    const [kind,no]=openConflict();
    if(keepMine){
      if(kind==='chapters'&&room.locks[no]&&!room.locks[no].mine&&!await take(no))return;
      window.readerCommit?.();
      dropConflict(kind,no);
    }else{
      if(!await window.readerDialogs.confirm('Discard your version of '+chapterName(no)+'? Your comments are kept.','Discard my version'))return;
      window.readerCommit?.();
      const local=snapshot(), other=theirs[kind][no];
      if(kind==='chapters'){
        const notes=diff(state,local,email).notes[no]||[];
        setPart(state,no,other);setNotes(state,no,other.comments||[]);
        const {local:kept}=reapply(state,{chapters:{},notes:{[no]:notes},glossary:[],review:{},personal:{}},email);
        copyChapter(local,no,kept);
      }else{
        state.reviewEnglish={...state.reviewEnglish,[no]:other};
        local.reviewEnglish={...local.reviewEnglish,[no]:other};
      }
      dropConflict(kind,no);
      populate(local);
      if(draft){suppress=true;try{window.readerRefresh([no])}finally{suppress=false}}
    }
    renderRoom();
    queue();
    if(!draft&&!keepMine&&await flush(5000))location.reload();
  }
  const download=(name,data)=>{const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000)};
  const backupData=()=>{
    window.readerCommit?.();
    return {format:'translation-reader',version:1,exportedAt:new Date().toISOString(),books:[{book,state:snapshot()}]};
  };
  const backup=()=>{
    const data=backupData();
    const d=new Date(data.exportedAt), pad=x=>String(x).padStart(2,'0');
    const title=String(book.title||'').replace(/[^\p{L}\p{N}_-]+/gu,'-').replace(/^-+|-+$/g,'').slice(0,70)||'book';
    download(title+'_'+d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())+'_'+pad(d.getHours())+'-'+pad(d.getMinutes())+'-'+pad(d.getSeconds())+'.json',data);
  };
  window.readerBackup=backup;
  if(draft)window.readerSnapshot=backupData;
  recovery.onclick=backup;
  const retry=document.createElement('button');retry.textContent='Retry save';retry.onclick=()=>{if(!blocked)save();else show('Download a recovery backup to keep your edits.',true)};
  const offlineStatus=document.createElement('span');offlineStatus.id='reader-offline-status';
  offlineStatus.textContent='Available offline';offlineStatus.hidden=true;
  const bar=document.createElement('div');
  const menu=document.createElement('details');
  const summary=document.createElement('summary');
  const detail=document.createElement('p');
  if(compactStatus){
    menu.id='reader-save-menu';
    menu.className='reader-menu';
    menu.append(summary,bar);
    bar.append(detail);
    toolbar.append(people,menu,status);
    document.getElementById('ta').before(chapterBar);
  }else{
    document.body.prepend(status);
    bar.style.cssText='padding:4px 12px;display:flex;flex-wrap:wrap;align-items:center;gap:8px';
    status.after(bar);
    bar.append(people,chapterBar);
  }
  bar.append(recovery,retry,offlineStatus);
  if(config.version){
    const versionLabel=document.createElement('small');
    versionLabel.textContent='v'+config.version;
    if(compactStatus){
      versionLabel.className='reader-version';
      toolbar.append(versionLabel);
    }else{
      versionLabel.style.marginInlineStart='auto';
      bar.append(versionLabel);
    }
  }
  if(compactStatus)show('Opening reader…',false,'saving');
  try {
    let data;
    try {data=await request('books/'+config.id+'/bundle');}
    catch(e) {
      if(!e.retry||!offlineCopy)throw e;
      data=await offlineCopy.load();
      if(!data)throw new Error('Open this draft online once before using it offline.');
      offline=true;
    }
    book=data.book;email=data.email||'';state={...defaults,...data.state};
    // Read-only pages leave any earlier pending edits untouched for edit mode.
    if(!readOnly)recoveryValue=localStorage.getItem(key);
    const saved=JSON.parse(recoveryValue||'null');
    const changes=saved&&(saved.changes?savedChanges(saved,state):await legacyChanges(saved,state));
    if(offlineCopy&&!offline){
      Promise.all([offlineCopy.remember({...state},book),offlineCopy.prepare()])
        .then(()=>{offlineStatus.hidden=false;})
        .catch(()=>{offlineStatus.textContent='Offline copy unavailable';offlineStatus.hidden=false;});
    }
    populate(state);
    if(readOnly)restoreView();
    state=snapshot();
    if(saved){
      const asOwner=saved.changes?saved.asOwner:true, merged=reapply(state,changes,email,asOwner);
      // A decision that was already waiting still waits, whatever the base is now.
      for(const no of saved.conflicts?.chapters||[])if(!merged.conflicts.chapters.includes(no)&&!same(part(state,no),part(merged.local,no)))merged.conflicts.chapters.push(no);
      for(const no of saved.conflicts?.review||[])if(!merged.conflicts.review.includes(no)&&(state.reviewEnglish?.[no]||'')!==merged.local.reviewEnglish[no])merged.conflicts.review.push(no);
      for(const no of merged.conflicts.chapters){conflicts.chapters.push(no);theirs.chapters[no]={...part(state,no),comments:state.comments?.[no]||[]}}
      for(const no of merged.conflicts.review){conflicts.review.push(no);theirs.review[no]=state.reviewEnglish?.[no]||''}
      if(offline&&saved.inflight){
        // It may have arrived before the connection dropped, so send it again as is.
        const {id,changes,chapter,asOwner}=saved.inflight;
        inflight={id,changes,chapter,asOwner,local:reapply(state,changes,email,asOwner).local,version:-1};
      }
      populate(merged.local);pending=true;
    }
    window.CORPUS=book.chapters.map(c=>[c.no,c.title,c.paras,{...(c.volume?{volume:c.volume}:{}),...('number' in c?{number:c.number}:{})}]);
    suppress=true;await startOriginal();suppress=false;
    enableEditors(!readOnly);started=true;renderRoom();
    document.title=book.title+' · '+(readOnly?'Read-only':config.mode==='review'?'Review':'Draft');
    if(config.viewer)show('View only',false,'readonly');
    else if(readOnly)show('Read-only. Nothing on this page is saved to the server. Turn off read-only mode in the Library to edit.',false,'readonly');
    else if(offline){if(pending)timer=setTimeout(save,1500);offlineStatus.hidden=false;show('Offline. Changes are saved on this device.');}
    else if(saved)save();
    else show('Synced to server');
    window.readerLoaded=true;window.dispatchEvent(new Event('reader-loaded'));
    // Original commit writes through the adapter; input recovery closes the
    // original 400 ms debounce window without replacing original editor logic.
    const editor=document.getElementById('ta');
    if(config.mode==='draft')editor.addEventListener('input',()=>{window.readerCommit?.()});
    if(config.mode==='review'&&!readOnly) {
      const use=document.createElement('button');use.textContent='use current drafts';
      use.onclick=async()=>{
        if(Object.values(snapshot().reviewEnglish||{}).some(t=>t.trim())){if(!await window.readerDialogs.confirm('Replace review text with current drafts? A recovery backup will be downloaded first.','Replace review text'))return;backup();}
        const text=book.chapters.filter(c=>snapshot().drafts[c.no]?.trim()).map(c=>'Chapter '+c.no+'\n'+snapshot().drafts[c.no].replace(/^\s*(?:Chapter|Ch\.?)\s+\d+[^\n]*\n/i,'')).join('\n\n');
        window.readerUseDrafts(text);
      };
      document.querySelector('header').append(use);
    }
    const file=document.getElementById('gif-file');
    function renderGIF(){const image=document.getElementById('project-gif');if(!image)return;image.hidden=!book.illustration;if(book.illustration)image.src=book.illustration.dataUrl;else image.removeAttribute('src');document.getElementById('remove-gif').disabled=!book.illustration;}
    if(file){
      renderGIF();
      document.getElementById('choose-gif').onclick=()=>file.click();
      const update=async image=>{if(readOnly)return;book=await request('books/'+config.id+'/illustration','PUT',{illustration:image});renderGIF();document.getElementById('gif-status').textContent=image?'GIF saved with this book.':'GIF removed.';};
      file.onchange=async()=>{try{const {readIllustration}=await import('/illustration.js');await update(await readIllustration(file.files[0]));}catch(e){document.getElementById('gif-status').textContent=e.message;}finally{file.value=''}};
      document.getElementById('remove-gif').onclick=()=>update(null).catch(e=>{document.getElementById('gif-status').textContent=e.message});
    }
    window.readerImportDrafts=()=>{
      if(readOnly)return;
      const input=document.createElement('input');input.type='file';input.accept='.txt';
      input.onchange=async()=>{
        try {
          const file=input.files[0];if(!file)return;if(file.size>30*1024*1024)throw Error('Draft backup exceeds 30 MB.');
          const text=await file.text(),drafts={};let no=null,lines=[];
          const flush=()=>{if(no===null)return;if(!book.chapters.some(c=>c.no===no)||Object.hasOwn(drafts,no))throw Error('Unknown or duplicate chapter '+no);drafts[no]=lines.join('\n').trim()};
          for(const line of text.replace(/\r/g,'').split('\n')){const m=line.match(/^Chapter (\d+)\s*$/);if(m){flush();no=Number(m[1]);lines=[]}else if(no!==null)lines.push(line)}flush();
          if(!Object.keys(drafts).length)throw Error('No Chapter N headings found.');
          let replace=false;
          if(Object.keys(drafts).some(n=>snapshot().drafts[n]?.trim()))replace=await window.readerDialogs.confirm('Replace matching existing drafts?','Replace drafts','Import into empty chapters');
          if(replace)backup();const existing=snapshot().drafts;
          window.readerInstallDrafts(Object.fromEntries(Object.entries(drafts).filter(([n])=>replace||!existing[n]?.trim())));
          show('Draft text imported; syncing…',false,'saving');
        }catch(e){show(e.message,true)}
      };input.click();
    };
    live();
    window.addEventListener('online',()=>{if(!blocked)save();wake()});
    document.addEventListener('visibilitychange',()=>{if(document.hidden){window.readerCommit?.();save()}else wake()});
    window.addEventListener('pagehide',()=>{
      closing=true;
      try{window.sessionStorage.setItem(leftKey,session)}catch{}
      fetch('/api/books/'+config.id+'/leave',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session}),keepalive:true}).catch(()=>{});
    });
    window.addEventListener('pageshow',e=>{if(e.persisted){closing=false;session+='-';wake()}});
    window.addEventListener('beforeunload',e=>{if(pending&&!recover()){e.preventDefault();e.returnValue=''}});
  }catch(e){show('Could not open reader: '+e.message,true);enableEditors(false);}
};
