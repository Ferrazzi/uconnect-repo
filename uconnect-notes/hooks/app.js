'use strict';
const $=id=>document.getElementById(id);
let language=localStorage.getItem('notes-language')||(navigator.language.startsWith('it')?'it':'en');
const t=value=>language==='it'?(tr[value]||value):value;
const texts=Array.from(document.querySelectorAll('[data-t]'),node=>[node,node.textContent]);
const placeholders=Array.from(document.querySelectorAll('[data-placeholder]'),node=>[node,node.placeholder]);
const formats={bold:['**','**'],italic:['*','*'],heading:['\n# ',''],bullet:['\n- ','']};
const names={invalid_note:'The note could not be saved. Check the title, content and attachments.',
  invalid_attachment:'This file is unsupported or exceeds 16 MB.',invalid_size:'This file is unsupported or exceeds 16 MB.'};
const form=$('editor'), body=$('body'), status=$('status'), dialog=$('entry'), notebook=$('notebook');
const notes=new Map(), taskLists=new Map(), narrow=matchMedia('(max-width:710px)'), darkSystem=matchMedia('(prefers-color-scheme:dark)');
let workspace='', current=null, draft=null, dirty=false, editing=false, initial=true;
let saving=false, loading=false, recorder=null, recordingPending=false, uploading=false, generation=0;
let cardView=localStorage.getItem('notes-view')!=='list';
const searchLabel=$('query').closest('label'),searchHome=searchLabel.parentElement,wideHeader=matchMedia('(min-width:1101px)');
function placeSearch(){
  if(wideHeader.matches)$('header-search').append(searchLabel);
  else searchHome.insertBefore(searchLabel,searchHome.querySelector('.list-controls'));
}
wideHeader.addEventListener('change',placeSearch);placeSearch();
let selectedList=null,view='all', filter='', connection='connecting', lastSync=null, refreshTimer, noticeTimer, settingsSection='storage';
const storage=new URL('/?dialog=app-settings&app=uconnect-notes&view=storage',location.origin);
storage.port='';
$('storage').href=storage.href;

const paths={
  menu:'M4 6h16M4 12h16M4 18h16', note:'M6 3h8l4 4v14H6zM14 3v5h5M9 12h6m-6 4h6',
  plus:'M12 5v14M5 12h14', search:'M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14zm5-2 4 4',
  star:'m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z',
  folder:'M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  tag:'M4 4h7l9 9-7 7-9-9zm4 4h.01', tasks:'M9 6h11M9 12h11M9 18h11M3 5l1 1 2-2M3 11l1 1 2-2m-3 7 1 1 2-2',
  trash:'M4 6h16M9 6V3h6v3m3 0-1 15H7L6 6m4 4v7m4-7v7',
  sync:'M20 5v5h-5m5 0A8 8 0 0 0 6 6m-2 13v-5h5m-5 0a8 8 0 0 0 14 4',
  settings:'M11 2h2l.7 3 2 .8 2.7-1.6 1.4 1.4-1.6 2.7.8 2 3 .7v2l-3 .7-.8 2 1.6 2.7-1.4 1.4-2.7-1.6-2 .8-.7 3h-2l-.7-3-2-.8-2.7 1.6-1.4-1.4 1.6-2.7-.8-2-3-.7v-2l3-.7.8-2L4.2 5.6l1.4-1.4 2.7 1.6 2-.8zM15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0',
  back:'M19 12H5m7-7-7 7 7 7', edit:'m4 20 1-5L16 4l4 4L9 19zm10-14 4 4',
  check:'m4 12 5 5L20 6', link:'M10 14l4-4m-5 6-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4 0m3-1 1-1a3 3 0 0 1 4 4l-4 4a3 3 0 0 1-4 0',
  person:'M16 8a4 4 0 1 0-8 0 4 4 0 0 0 8 0M5 21v-2a7 7 0 0 1 14 0v2',
  image:'M3 4h18v16H3zm0 12 6-6 5 5 2-2 5 5M16 8h.01', audio:'M4 10v4m4-7v10m4-14v18m4-14v10m4-7v4',
  drive:'M4 5h16l2 9v5H2v-5zM2 14h20M6 17h1',
  appearance:'M20 15a9 9 0 0 1-11-11 9 9 0 1 0 11 11z',
  globe:'M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0M3 12h18m-9-9a14 14 0 0 1 0 18m0-18a14 14 0 0 0 0 18',
  external:'M13 4h7v7m0-7-9 9m7-1v8H4V6h8'
};

function icon(name){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg'), path=document.createElementNS(ns,'path');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('class','icon');
  svg.setAttribute('aria-hidden','true');
  path.setAttribute('d',paths[name]);
  svg.append(path);
  return svg;
}

function message(text,error=false){
  clearTimeout(noticeTimer);
  status.textContent=t(text);
  status.hidden=!text;
  status.dataset.error=String(error);
  if(text==='Saved.'||text==='Link added to the note.')noticeTimer=setTimeout(()=>message(''),3000);
}

function element(tag,text){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  return node;
}

function connectionStatus(state=connection){
  connection=state;
  $('connection').dataset.state=state;
  const label=t({online:'Server connected',offline:'Server unavailable',connecting:'Connecting…'}[state]);
  $('connection-label').textContent=label;
  $('connection').title=label;
}

function showLastSync(){
  $('last-sync').textContent=lastSync?new Intl.DateTimeFormat(language,{dateStyle:'medium',timeStyle:'short'}).format(lastSync):t('Not synced yet');
}

function applyLanguage(){
  document.documentElement.lang=language;
  $('language').value=language;
  for(const [node,text] of texts)node.textContent=t(text);
  for(const [node,text] of placeholders)node.placeholder=t(text);
  for(const node of document.querySelectorAll('[data-label]')){
    node.setAttribute('aria-label',t(node.dataset.label));
    if(node.matches('button'))node.title=t(node.dataset.label);
  }
  connectionStatus();
  showLastSync();
  renderList();
  renderDocumentHeading();
  if(draft){renderPreview();renderCards();}
}

async function request(path,data,mime='application/json'){
  const headers={'X-UConnect-Client':'1'};
  const options={headers,cache:'no-store',redirect:'error'};
  if(data!==undefined){
    headers['Content-Type']=mime;
    options.method='POST';
    options.body=mime==='application/json'?JSON.stringify(data):data;
  }
  const response=await fetch(path,options);
  const result=await response.json().catch(()=>({}));
  if(!response.ok)throw Object.assign(new Error(names[result.error]||'The notebook is unavailable. Check its folder in Umbrel and try again.'),result);
  return result;
}

async function load(interactive=false){
  if(loading||saving)return;
  loading=true;
  const version=generation, replacement=new Map();
  try{
    let next='',identity='';
    do{
      const data=await request('/api/notes?after='+encodeURIComponent(next));
      if(identity&&data.workspace!==identity)throw new Error('The notebook is unavailable. Check its folder in Umbrel and try again.');
      identity=data.workspace;
      for(const row of data.records)replacement.set(row.note.id,row);
      next=data.next;
    }while(next);
    let taskCursor='';
    const taskReplacement=new Map();
    do{
      const data=await request('/api/tasks?after='+encodeURIComponent(taskCursor));
      if(data.workspace!==identity)throw new Error('The notebook is unavailable. Check its folder in Umbrel and try again.');
      for(const row of data.records)taskReplacement.set(row.note.id,row);
      taskCursor=data.next;
    }while(taskCursor);
    if(version!==generation||workspace&&workspace!==identity&&(editing||dirty))return;
    const taskChange=taskLists.size!==taskReplacement.size||[...taskReplacement].some(([id,entry])=>taskLists.get(id)?.revision!==entry.revision);
    taskLists.clear();
    for(const [id,entry] of taskReplacement)taskLists.set(id,entry);
    workspace=identity;
    const updated=current?replacement.get(current.note.id):null;
    const changed=notes.size!==replacement.size||[...replacement].some(([id,entry])=>notes.get(id)?.revision!==entry.revision);
    notes.clear();
    for(const [id,entry] of replacement)notes.set(id,entry);
    if(!editing&&current&&current.revision!==updated?.revision)open(updated?.note.purged||updated?.note.deleted!==(view==='trash')?null:updated,false,false);
    else if(initial||changed||taskChange)renderList();
    initial=false;
    connectionStatus('online');
    lastSync=new Date();
    showLastSync();
    $('new').disabled=saving;
    if(interactive||status.dataset.error==='true')message('');
  }catch(error){
    connectionStatus('offline');
    message(error.message,true);
  }finally{loading=false;}
}

function ordered(map){
  return [...map.entries()].sort(([a],[b])=>a.localeCompare(b,language));
}

function navigationButton(parent,key,label,glyph,count,value=''){
  const button=element('button');
  button.type='button';
  button.className='nav-button';
  if(view===key&&filter===value)button.setAttribute('aria-current','page');
  button.title=label;
  button.append(icon(glyph),element('span',label),element('small',count));
  button.onclick=()=>{
    if(!canLeave())return;
    view=key;filter=value;
    $('query').value='';
    setNav(false);
    notebook.dataset.mobilePane='list';
    open(null,false,false);
  };
  parent.append(button);
}

function checklist(text){
  return Array.from(text.matchAll(/^- \[([ xX])\] (.+)$/gm),match=>({
    label:match[2],done:match[1]!==' ',index:match.index+3
  }));
}

function tally(map,key){
  map.set(key,(map.get(key)||0)+1);
}

function byRecent(a,b){return b.note.modified-a.note.modified;}

function renderList(){
  const entries=[...notes.values()].filter(({note})=>!note.purged);
  const live=entries.filter(({note})=>!note.deleted);
  const binned=entries.length-live.length;
  const pinned=live.filter(({note})=>note.pinned);
  const groups=new Map(), tags=new Map();
  const totalTasks=[...taskLists.values()].filter(({note})=>!note.deleted).length;
  for(const {note} of live){
    tally(groups,note.group);
    for(const tag of note.tags)tally(tags,tag);
  }
  for(const id of ['library-links','notebooks','tag-links','trash-link','list'])$(id).replaceChildren();
  navigationButton($('library-links'),'all',t('All notes'),'note',live.length);
  navigationButton($('library-links'),'pinned',t('Pinned'),'star',pinned.length);
  navigationButton($('library-links'),'tasks',t('Tasks'),'tasks',totalTasks);
  navigationButton($('trash-link'),'trash',t('Trash'),'trash',binned);
  for(const [name,count] of ordered(groups))navigationButton($('notebooks'),'group',name||t('Unfiled'),'folder',count,name);
  for(const [name,count] of ordered(tags))navigationButton($('tag-links'),'tag',name,'tag',count,name);
  if(!groups.size)$('notebooks').append(Object.assign(element('p',t('No notebooks yet')),{className:'nav-caption'}));
  if(!tags.size)$('tag-links').append(Object.assign(element('p',t('No tags yet')),{className:'nav-caption'}));
  $('groups').replaceChildren(...ordered(groups).filter(([name])=>name).map(([name])=>new Option(name,name)));

  $('browse-title').textContent=view==='group'?filter||t('Unfiled'):view==='tag'?'#'+filter:t({
    all:'All notes',pinned:'Pinned',tasks:'Tasks',trash:'Trash'
  }[view]);
  const taskView=view==='tasks';
  $('list').dataset.mode=cardView&&!taskView?'cards':'list';
  $('view-toggle').hidden=taskView;
  $('view-toggle').textContent=t(cardView?'Grid view':'List view');
  $('view-toggle').setAttribute('aria-pressed',String(cardView));
  $('new').lastElementChild.textContent=t(taskView?'New list':'New note');
  $('query').placeholder=t(taskView?'Search tasks':'Search notes');
  $('query').setAttribute('aria-label',$('query').placeholder);
  $('task-control').hidden=!taskView;
  $('sort-control').hidden=taskView;
  const query=$('query').value.trim().toLocaleLowerCase(language);
  const matches=(value)=>value.toLocaleLowerCase(language).includes(query);
  if(taskView){renderTaskLists(matches);return;}
  $('task-detail').hidden=true;
  if(!draft){
    $('empty-title').textContent=t('Choose a note');
    $('empty-description').textContent=t(view==='trash'?'Select a note to read it.':'Select a note to read it, or create one.');
  }
  const visible=(view==='trash'?entries.filter(({note})=>note.deleted):view==='pinned'?pinned:live).filter(({note})=>
    (view!=='group'||note.group===filter)&&(view!=='tag'||note.tags.includes(filter))&&
    matches([note.title,note.body,note.group,...note.tags].join(' ')));
  const sort=$('sort').value;
  visible.sort((a,b)=>sort==='title'?a.note.title.localeCompare(b.note.title,language)||byRecent(a,b):
    sort==='oldest'?a.note.modified-b.note.modified:byRecent(a,b));
  $('browse-count').textContent=countLabel(visible.length,'note','notes','nota','note');
  if(view==='all'&&!query&&groups.size){
    const folders=element('div');folders.className='folder-grid';
    for(const [name,count] of ordered(groups).filter(([name])=>name)){
      const card=element('button');card.type='button';card.className='suite-card folder-card';
      card.append(icon('folder'),element('strong',name),element('small',countLabel(count,'note','notes','nota','note')));
      card.onclick=()=>{
        if(!canLeave())return;
        view='group';filter=name;$('query').value='';setNav(false);notebook.dataset.mobilePane='list';open(null,false,false);
      };
      folders.append(card);
    }
    if(folders.childElementCount)$('list').append(folders);
  }
  for(const entry of visible)$('list').append(noteRow(entry));
  if(!visible.length)listEmpty(query?'No matching notes':view==='trash'?'The trash is empty':view==='pinned'?'No pinned notes':'No notes yet');
}

function countLabel(count,enSingle,enPlural,itSingle,itPlural){
  return new Intl.NumberFormat(language).format(count)+' '+(language==='it'?(count===1?itSingle:itPlural):(count===1?enSingle:enPlural));
}

function listEmpty(label){
  const block=element('p',t(label));
  block.className='list-empty';
  $('list').append(block);
}

function noteRow(entry){
  const note=entry.note, button=element('button');
  button.type='button';button.className='note-row suite-card';
  const photo=(note.media||[]).find(asset=>asset.mime?.startsWith('image/'));
  if(draft?.id===note.id)button.setAttribute('aria-current','true');
  const copy=element('span');copy.className='note-copy';
  const heading=element('strong');
  if(note.pinned){
    const star=element('span','★');star.className='star';star.title=t('Pinned');heading.append(star);
  }
  heading.append(note.title||t('Untitled'));
  const detail=[note.group,new Date(note.modified).toLocaleDateString(language),...note.tags.map(tag=>'#'+tag)].filter(Boolean);
  copy.append(heading,element('small',detail.join(' · ')));
  const excerpt=note.body.replace(/^\s*[-#]\s*|\[[ xX]\] |\*\*/gm,'').replace(/\s+/g,' ').trim();
  if(excerpt){
    const text=element('span',excerpt);text.className='note-excerpt';copy.append(text);
  }
  button.append(icon('note'),copy);
  button.onclick=()=>{if(canLeave())open(entry);};
  if(!photo)return button;
  const wrapper=element('div');wrapper.className='note-with-image suite-card';
  const thumbnail=element('button');
  thumbnail.type='button';thumbnail.className='thumbnail-open';
  thumbnail.setAttribute('aria-label',t('Open image')+' '+photo.name);
  const image=element('img');image.src='/api/attachments/'+photo.id;image.alt='';image.loading='lazy';
  thumbnail.append(image);
  thumbnail.onclick=()=>openGallery(note.media,photo);
  wrapper.append(button,thumbnail);
  return wrapper;
}

function renderTaskLists(matches){
  const entries=[...taskLists.values()].filter(({note})=>!note.deleted)
    .filter(({note})=>matches(note.title+' '+note.body)).sort(byRecent);
  $('browse-title').textContent=t('Task lists');
  $('browse-count').textContent=countLabel(entries.length,'list','lists','lista','liste');
  const list=$('list');
  if(!entries.length)listEmpty('No task lists');
  for(const entry of entries){
    const {note}=entry, tasks=checklist(note.body);
    const button=element('button');
    button.type='button';button.className='note-row';
    if(note.id===selectedList)button.setAttribute('aria-current','true');
    const copy=element('span');
    copy.className='note-copy';
    copy.append(element('strong',note.title||t('Untitled')),element('small',taskProgress(tasks)));
    button.append(copy);
    button.onclick=()=>{
      selectedList=note.id;
      notebook.dataset.mobilePane='detail';
      renderList();
    };
    list.append(button);
  }
  const record=entries.find(({note})=>note.id===selectedList);
  $('empty').hidden=!!record;
  $('empty-title').textContent=t('Task lists');
  $('empty-description').textContent=t('Choose or create a task list.');
  $('task-detail').hidden=!record;
  $('task-title').textContent=record?.note.title||'';
  const items=$('task-items');
  items.replaceChildren();
  if(!record)return;
  const {note}=record, tasks=checklist(note.body);
  const mode=$('task-filter').value;
  $('task-progress').textContent=taskProgress(tasks);
  const visible=tasks.filter(item=>mode==='all'||item.done===(mode==='done'));
  if(!visible.length)items.append(element('p',t('No matching tasks')));
  for(const item of visible){
    const row=element('div');
    row.className='task-row';
    row.dataset.done=String(item.done);
    const mark=element('input');
    mark.type='checkbox';mark.checked=item.done;
    mark.disabled=saving;
    mark.setAttribute('aria-label',item.label);
    mark.onchange=()=>{
      if(saving){mark.checked=item.done;return;}
      const text=note.body;
      saveList({...note,body:text.slice(0,item.index)+(mark.checked?'x':' ')+text.slice(item.index+1)},record.revision);
    };
    const label=element('button',item.label);
    label.type='button';label.disabled=saving;
    label.onclick=()=>promptFields('Edit task',[['Task',300,item.label]],value=>{
      if(!value)return 'Enter a task.';
      const end=note.body.indexOf('\n',item.index);
      return saveList({...note,body:note.body.slice(0,item.index+3)+value+(end<0?'':note.body.slice(end))},record.revision);
    });
    const remove=element('button');
    remove.type='button';remove.className='icon-button';remove.disabled=saving;
    remove.setAttribute('aria-label',t('Remove')+' '+item.label);remove.append(icon('trash'));
    remove.onclick=()=>{
      const start=item.index-3,end=note.body.indexOf('\n',item.index);
      saveList({...note,body:note.body.slice(0,start)+(end<0?'':note.body.slice(end+1))},record.revision);
    };
    row.append(mark,label,remove);
    items.append(row);
  }
  $('task-add').onclick=()=>promptFields('New task',[['Task',300]],label=>{
    if(!label)return 'Enter a task.';
    const separator=note.body&&!note.body.endsWith('\n')?'\n':'';
    if(mode==='done')$('task-filter').value='open';
    return saveList({...note,body:note.body+separator+'- [ ] '+label},record.revision);
  });
  $('task-rename').onclick=()=>promptFields('Rename list',[['Title',160,note.title]],title=>{
    if(!title)return 'Enter a list name.';
    return saveList({...note,title},record.revision);
  });
  $('task-delete').onclick=()=>{
    if(confirm(t('Delete this task list?')))saveList({...note,deleted:true,purged:true},record.revision);
  };
  for(const id of ['task-add','task-rename','task-delete'])$(id).disabled=saving;
}

function taskProgress(tasks){
  return tasks.filter(task=>task.done).length+' / '+tasks.length+' '+t('Completed').toLocaleLowerCase(language);
}

async function saveList(note,base=''){
  if(saving)return;
  setSaving(true);generation++;
  try{
    const record=await request('/api/tasks',{workspace,base,revision:randomHex(32),note:{...note,modified:Date.now()}});
    taskLists.set(record.note.id,record);
    selectedList=record.note.deleted?null:record.note.id;
    notebook.dataset.mobilePane=selectedList?'detail':'list';
    message('Saved.');
  }catch(error){
    if(error.current)taskLists.set(error.current.note.id,error.current);
    message(error.error==='conflict'?'This list changed on another device. Try again.':error.message,true);
  }finally{setSaving(false);renderList();}
}

function randomHex(size){return Array.from(crypto.getRandomValues(new Uint8Array(size)),byte=>byte.toString(16).padStart(2,'0')).join('');}
function uuid(){const id=randomHex(16);return id.slice(0,8)+'-'+id.slice(8,12)+'-4'+id.slice(13,16)+'-8'+id.slice(17,20)+'-'+id.slice(20);}
function blank(){return {id:uuid(),title:'',body:'',group:'',pinned:false,tags:[],contacts:[],media:[],deleted:false,purged:false};}
function canLeave(){return !saving&&!recorder&&!recordingPending&&!uploading&&(!dirty||confirm(t('Discard unsaved changes?')));}

function open(entry,fresh=false,showMobile=true){
  current=entry||null;
  draft=entry?JSON.parse(JSON.stringify(entry.note)):fresh?blank():null;
  dirty=false;
  if(fresh&&view==='group')draft.group=filter;
  if(fresh&&view==='tag')draft.tags=[filter];
  form.hidden=!draft;
  $('empty').hidden=!!draft;
  if(draft){
    $('title').value=draft.title;body.value=draft.body;$('group').value=draft.group;$('tags').value=draft.tags.join(', ');
    $('pin').checked=draft.pinned;
    if(showMobile)notebook.dataset.mobilePane='detail';
  }else notebook.dataset.mobilePane='list';
  setEditing(fresh);
  renderList();
}

function setEditing(value){
  editing=value;
  form.dataset.editing=String(value);
  $('editor-fields').hidden=!value;
  $('reader-heading').hidden=value;
  $('edit').hidden=value||!draft||draft.deleted;
  $('cancel-edit').hidden=!value;
  $('save').hidden=!value;
  $('export-pdf').hidden=value||!draft;
  $('delete').hidden=value||!current||draft?.deleted;
  $('restore').hidden=$('purge').hidden=!draft?.deleted;
  renderDocumentHeading();
  if(draft){renderPreview();renderCards();}
}

function renderDocumentHeading(){
  if(!draft)return;
  $('detail-heading').textContent=editing?t(dirty?'Unsaved changes':current?'Edit':'New note'):t(draft.deleted?'Trash':'Saved on server');
  $('reader-title').textContent=draft.title||t('Untitled');
  const meta=$('document-meta');
  meta.replaceChildren();
  if(draft.pinned){
    const star=element('span','★');star.className='star';star.title=t('Pinned');meta.append(star);
  }
  for(const word of [draft.group,...draft.tags.map(value=>'#'+value)].filter(Boolean)){
    const chip=element('span',word);chip.className='pill';meta.append(chip);
  }
  if(draft.modified){
    const date=new Date(draft.modified), time=element('time',date.toLocaleDateString(language));
    if(Number.isFinite(date.getTime())){time.dateTime=date.toISOString();meta.append(time);}
  }
}

function snapshot(){
  return {...draft,title:$('title').value.trim(),body:body.value,group:$('group').value.trim(),
    tags:[...new Set($('tags').value.split(',').map(tag=>tag.trim().slice(0,48)).filter(Boolean))].slice(0,24),
    pinned:$('pin').checked,modified:Date.now()};
}

function setSaving(value){
  saving=value;
  $('new').disabled=value||!workspace;
  for(const button of notebook.querySelectorAll('.nav-button,.note-row,.task-row button'))button.disabled=value;
}

function saveRecord(note,base=''){
  return request('/api/notes',{workspace,base,revision:randomHex(32),note});
}

async function save(change={}){
  if(!draft||saving||recorder||recordingPending||uploading)return;
  setSaving(true);generation++;
  const note={...snapshot(),...change};
  const controls=[...form.querySelectorAll('button:not(:disabled), input:not(:disabled), textarea:not(:disabled)')];
  for(const control of controls)control.disabled=true;
  try{
    let record,conflict=false;
    try{record=await saveRecord(note,current?.revision);}
    catch(error){
      if(error.error!=='conflict')throw error;
      if(note.deleted||note.purged||current?.note.deleted){
        if(error.current)notes.set(error.current.note.id,error.current);
        open(error.current?.note.purged?null:error.current);
        message('The note changed on another device. Review it and retry.',true);
        return;
      }
      const suffix=' '+t('(conflict copy)');
      const title=Array.from(note.title).slice(0,160-suffix.length).join('')+suffix;
      record=await saveRecord({...note,id:uuid(),title});
      if(error.current)notes.set(error.current.note.id,error.current);
      conflict=true;
    }
    notes.set(record.note.id,record);
    if(change.deleted===false){view='all';filter='';$('query').value='';}
    open(record.note.purged||change.deleted===true?null:record);
    message(conflict?'The note changed elsewhere. A copy of your edit was saved.':'Saved.');
  }catch(error){message(error.message,true);}
  finally{
    for(const control of controls)control.disabled=false;
    setSaving(false);
  }
}

const inlineImage=/^!\[[^\]\n]*]\(attachment:([a-f0-9]{64})\)$/;
let gallery=[],photoIndex=0;
const viewer=$('photo-viewer');

function photoFigure(item){
  const figure=element('figure');
  const button=element('button');
  button.type='button';button.className='photo-open';
  button.setAttribute('aria-label',t('Open image')+' '+item.name);
  const image=element('img');
  image.src='/api/attachments/'+item.id;image.alt=item.name;image.loading='lazy';
  button.append(image);
  button.onclick=()=>openGallery(draft.media,item);
  figure.append(button,element('figcaption',item.name));
  return figure;
}

function openGallery(media,item){
  gallery=media.filter(asset=>asset.mime.startsWith('image/'));
  photoIndex=gallery.indexOf(item);
  viewPhoto();
  viewer.showModal();
}
function viewPhoto(){
  const item=gallery[photoIndex],url='/api/attachments/'+item.id;
  $('photo-full').src=url;
  $('photo-full').alt=item.name;
  $('photo-caption').textContent=item.name+' · '+(photoIndex+1)+' / '+gallery.length;
  $('photo-export').href=url;
  $('photo-export').download=item.name;
  $('photo-prev').disabled=photoIndex===0;
  $('photo-next').disabled=photoIndex===gallery.length-1;
}
function stepPhoto(change){
  const next=photoIndex+change;
  if(next>=0&&next<gallery.length){photoIndex=next;viewPhoto();}
}
$('photo-prev').onclick=()=>stepPhoto(-1);
$('photo-next').onclick=()=>stepPhoto(1);
$('photo-close').onclick=()=>viewer.close();
viewer.onkeydown=event=>{
  if(event.key==='ArrowLeft'||event.key==='ArrowRight'){
    event.preventDefault();
    stepPhoto(event.key==='ArrowLeft'?-1:1);
  }
};
$('export-pdf').onclick=async()=>{
  if(!draft||editing)return;
  const images=[...form.querySelectorAll('.document img')];
  for(const image of images)image.loading='eager';
  await Promise.allSettled(images.map(image=>image.decode()));
  if(draft&&!editing&&!form.hidden)window.print();
};

function safeLink(value){
  if(/[\s\u0000-\u001f\u007f<>\\]/.test(value))return '';
  try{
    const uri=new URL(value);
    if((uri.protocol==='https:'||uri.protocol==='http:')&&uri.hostname&&!uri.username&&!uri.password)return uri.href;
    if(uri.protocol==='mailto:'&&/^[^@\s?]+@[^@\s?]+$/.test(value.slice(7)))return value;
    if(uri.protocol==='tel:'&&/^\+?[0-9.-]{3,30}$/.test(value.slice(4)))return value;
  }catch(_ignored){}
  return '';
}

function linkAddress(value){
  if(/^\+?[0-9 ().-]{3,30}$/.test(value))return safeLink('tel:'+value.replace(/[\s()]/g,''));
  if(value.includes('@')&&!value.includes(':')&&!value.includes('/'))return safeLink('mailto:'+value);
  if(/^(?:localhost|(?:[\p{L}\d][\p{L}\d-]*\.)+[\p{L}\d-]+)(?::\d+)?(?:[/?#]|$)/iu.test(value)){
    return safeLink('https://'+value);
  }
  return safeLink(value);
}

function linked(label,value){
  const url=safeLink(value);
  if(!url)return element('span',label);
  const a=element('a',label);a.href=url;
  if(url.startsWith('http')){a.target='_blank';a.rel='noopener noreferrer';}
  return a;
}

function appendPlainLinks(node,text){
  let end=0;
  for(const match of text.matchAll(/\b(?:https?:\/\/|www\.)[^\s<>]+/gi)){
    node.append(text.slice(end,match.index));
    let address=match[0].replace(/[.,;:!?'"’”}]+$/u,'');
    for(const [open,close] of [['(',')'],['[',']']]){
      if(!address.endsWith(close))continue;
      let balance=0;
      for(const char of address)balance+=char===open?1:char===close?-1:0;
      let end=address.length;
      while(balance<0&&address[end-1]===close){end--;balance++;}
      address=address.slice(0,end);
    }
    const url=safeLink(address.toLowerCase().startsWith('www.')?'https://'+address:address);
    if(url)node.append(linked(address,url),match[0].slice(address.length));
    else node.append(match[0]);
    end=match.index+match[0].length;
  }
  node.append(text.slice(end));
}

function inline(node,line){
  const pattern=/\[([^\]\n]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*/g;
  let end=0;
  for(const match of line.matchAll(pattern)){
    appendPlainLinks(node,line.slice(end,match.index));
    if(match[1])node.append(linked(match[1],match[2]));
    else{
      const emphasis=element(match[3]?'strong':'em');
      appendPlainLinks(emphasis,match[3]||match[4]);
      node.append(emphasis);
    }
    end=match.index+match[0].length;
  }
  appendPlainLinks(node,line.slice(end));
}
function renderPreview(){
  const preview=$('preview');preview.replaceChildren();
  for(const line of body.value.split('\n')){
    const marker=inlineImage.exec(line);
    if(marker){
      const item=draft?.media.find(asset=>asset.id===marker[1]&&asset.mime.startsWith('image/'));
      if(item)preview.append(photoFigure(item));
      else preview.append(element('p',t('Image unavailable')));
      continue;
    }
    const row=element(line.startsWith('# ')?'h2':'p');
    inline(row,line.startsWith('# ')?line.slice(2):line.replace(/^- \[[ xX]\] /,'• '));
    preview.append(row);
  }
}
function renderCards(){
  const cards=$('cards');cards.replaceChildren();
  $('attachments').hidden=!draft||!(draft.contacts.length||draft.media.length);
  if(!draft)return;
  const placed=new Set(body.value.split('\n').map(line=>inlineImage.exec(line)?.[1]).filter(Boolean));
  for(const [key,items] of [['contacts',draft.contacts],['media',draft.media]]){
    items.forEach((item,index)=>{
      if(key==='media'&&placed.has(item.id)&&!editing)return;
      const card=element('article');card.className='asset';
      if(key==='contacts'){
        card.append(element('strong',item.name||t('Contact')));
        if(item.email)card.append(linked(item.email,'mailto:'+item.email));
        if(item.phone)card.append(linked(item.phone,'tel:'+item.phone.replace(/[\s()]/g,'')));
      }else{
        if(item.mime.startsWith('image/')){
          if(!placed.has(item.id))card.append(photoFigure(item));
          else card.append(element('strong',item.name));
        }else{
          card.append(element('strong',item.name));
          const media=element('audio');
          media.src='/api/attachments/'+item.id;
          media.controls=true;media.preload='none';
          card.append(media);
        }
      }
      if(editing){
        const remove=element('button',t('Remove'));remove.type='button';remove.className='secondary';
        remove.onclick=()=>{
          items.splice(index,1);
          if(key==="media"&&!items.some(asset=>asset.id===item.id))body.value=body.value.split("\n").filter(line=>inlineImage.exec(line)?.[1]!==item.id).join("\n");
          markDirty();renderPreview();renderCards();
        };
        card.append(remove);
      }
      cards.append(card);
    });
  }
  $('attachments').hidden=cards.childElementCount===0;
}
function promptFields(title,fields,onSave){
  $('entry-title').textContent=t(title);$('entry-fields').replaceChildren();
  const feedback=$('entry-error');
  feedback.hidden=true;
  const inputs=fields.map(([name,max,initial=''])=>{
    const label=element('label',t(name)), field=element('input');
    field.maxLength=max;
    field.value=initial.slice(0,max);
    label.append(field);$('entry-fields').append(label);return field;
  });
  $('entry-form').onsubmit=event=>{
    if(event.submitter?.value==='cancel')return;
    const failure=onSave(...inputs.map(input=>input.value.trim()));
    if(typeof failure==='string'){
      event.preventDefault();
      feedback.textContent=t(failure);
      feedback.hidden=false;
    }
  };
  dialog.showModal();
}

function insert(before,after=''){
  body.setRangeText(before+body.value.slice(body.selectionStart,body.selectionEnd)+after,body.selectionStart,body.selectionEnd,'end');
  markDirty();body.focus();renderPreview();
}

function insertLink(){
  const start=body.selectionStart,end=body.selectionEnd;
  const selection=body.value.slice(start,end).trim().replace(/\s+/g,' ');
  const url=linkAddress(selection);
  promptFields('Link',[['Label',120,url?'':selection],['Address or number',500,url?selection:'']],(label,address)=>{
    const target=linkAddress(address);
    if(!target)return 'Use a website, email or phone link.';
    const name=label.replace(/[\[\]]/g,'')||address.replace(/[\[\]]/g,'')||target;
    const value=target.replaceAll('(','%28').replaceAll(')','%29');
    body.setRangeText('['+name+']('+value+')',start,end,'end');
    markDirty();
    renderPreview();
    message('Link added to the note.');
    requestAnimationFrame(()=>{if(!dialog.open&&editing)body.focus();});
  });
}

for(const button of document.querySelectorAll('[data-format]')){
  button.onclick=()=>{
    if(button.dataset.format==='link')insertLink();
    else insert(...formats[button.dataset.format]);
  };
}
async function upload(file,mime=file?.type,name=file?.name){
  if(!file||!editing||!draft||saving||uploading||draft.media.length>=24)return;
  mime=String(mime||'').split(';')[0];
  const types=['image/jpeg','image/png','image/webp','image/gif','audio/mpeg','audio/mp4','audio/aac','audio/ogg','audio/wav','audio/webm','audio/flac'];
  mime=({'audio/x-wav':'audio/wav','audio/x-m4a':'audio/mp4','audio/mp3':'audio/mpeg','application/ogg':'audio/ogg'})[mime]||mime;
  if(!file.size||file.size>16*1024*1024||!types.includes(mime)){message('This file is unsupported or exceeds 16 MB.');return;}
  const target=draft, position=body.selectionEnd;uploading=true;message('Uploading…');
  try{
    const item=await request('/api/attachments',file,mime);
    if(draft!==target)return;
    draft.media.push({id:item.id,mime,size:file.size,name:(name||'Audio').replace(/[\/\\\x00-\x1f]/g,'_').slice(0,140)});
    if(mime.startsWith('image/')){
      const marker="\n\n!["+(name||'Image').replace(/[\[\]\r\n]/g,"")+"](attachment:"+item.id+")\n\n";
      if(body.value.length+marker.length<=body.maxLength)body.setRangeText(marker,position,position,"end");
    }
    markDirty();renderPreview();renderCards();message('');
  }catch(error){message(error.message,true);}
  finally{uploading=false;}
}
for(const action of ['image','photo','audio']){
  $(action).onclick=()=>$(action+'-file').click();
  $(action+'-file').onchange=event=>{const input=event.currentTarget;upload(input.files[0]);input.value='';};
}
$('record').onclick=async()=>{
  if(recorder){if(recorder.state==='recording')recorder.stop();return;}
  if(!editing||saving||uploading||recordingPending)return;
  if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){message('Recording requires HTTPS and microphone access. You can import an audio file.');return;}
  recordingPending=true;
  try{
    const stream=await navigator.mediaDevices.getUserMedia({audio:true});
    const chunks=[];
    try{recorder=new MediaRecorder(stream);}catch(error){for(const track of stream.getTracks())track.stop();throw error;}
    const source=recorder;
    source.ondataavailable=event=>chunks.push(event.data);
    source.onstop=()=>{
      clearTimeout(timer);
      for(const track of stream.getTracks())track.stop();
      recorder=null;$('record').textContent=t('Record audio');
      upload(new Blob(chunks,{type:source.mimeType}),source.mimeType,'Recording');
    };
    source.start();const timer=setTimeout(()=>{if(source.state==='recording')source.stop();},180000);
    $('record').textContent=t('Stop recording');message('Recording…');
  }catch(_error){message('Recording requires HTTPS and microphone access. You can import an audio file.',true);}
  finally{recordingPending=false;}
};
$('contact').onclick=()=>promptFields('Contact',[['Name',120],['Email',254],['Phone',40]],(name,email,phone)=>{
  if(draft.contacts.length<24&&(name||email||phone)){draft.contacts.push({name,email,phone});markDirty();renderCards();}
});

function markDirty(){
  if(!dirty){dirty=true;renderDocumentHeading();}
}

function setNav(open){
  notebook.dataset.nav=open?'open':'closed';
  $('nav-toggle').setAttribute('aria-expanded',String(open));
}

function applyAppearance(){
  const theme=$('theme').value;
  document.documentElement.dataset.theme=theme==='system'?(darkSystem.matches?'dark':'light'):theme;
  document.documentElement.dataset.density=$('density').value;
}

function scheduleRefresh(){
  clearInterval(refreshTimer);
  const seconds=Number($('refresh-rate').value);
  if(seconds>0)refreshTimer=setInterval(()=>{if(!document.hidden&&!editing)load();},seconds*1000);
}

async function readStorage(){
  $('free-space').textContent='—';
  try{
    const {freeBytes}=await request('/api/storage');
    if(Number.isFinite(freeBytes)&&freeBytes>=0){
      const large=freeBytes>=1e9;
      $('free-space').textContent=new Intl.NumberFormat(language,{
        style:'unit',unit:large?'gigabyte':'megabyte',maximumFractionDigits:1
      }).format(freeBytes/(large?1e9:1e6));
    }
  }catch(_ignored){}
}

function showSettings(section=settingsSection){
  settingsSection=section;
  for(const button of $('settings-nav').querySelectorAll('[data-section]')){
    if(button.dataset.section===section)button.setAttribute('aria-current','true');
    else button.removeAttribute('aria-current');
  }
  for(const panel of document.querySelectorAll('[data-panel]'))panel.hidden=panel.dataset.panel!==section;
  setNav(false);
  notebook.hidden=true;
  $('settings').hidden=false;
  $('new').hidden=true;
  $('nav-toggle').hidden=true;
  if(section==='storage')readStorage();
}

function closeSettings(){
  $('settings').hidden=true;
  notebook.hidden=false;
  $('new').hidden=false;
  $('nav-toggle').hidden=false;
  $('settings-open').focus();
}

for(const node of document.querySelectorAll('[data-icon]'))node.prepend(icon(node.dataset.icon));
for(const [id,pref,fallback,onChange] of [
  ['theme','notes-theme','dark',applyAppearance],
  ['density','notes-density','comfortable',applyAppearance],
  ['refresh-rate','notes-refresh','12',scheduleRefresh],
  ['sort','notes-sort','recent',renderList]
]){
  const select=$(id), value=localStorage.getItem(pref);
  select.value=Array.from(select.options).some(option=>option.value===value)?value:fallback;
  select.onchange=()=>{localStorage.setItem(pref,select.value);onChange();};
}
darkSystem.addEventListener('change',applyAppearance);
applyAppearance();
scheduleRefresh();
$('new').disabled=true;
$('new').onclick=()=>{
  if(!canLeave())return;
  if(view==='tasks'){
    if(editing)open(current,false,false);
    promptFields('New list',[['Title',160]],title=>title?saveList({...blank(),title}):'Enter a list name.');
    return;
  }
  if(view==='trash'||view==='pinned'){view='all';filter='';$('query').value='';}
  open(null,true);
  $('title').focus();
};
$('task-back').onclick=()=>{notebook.dataset.mobilePane='list';};
$('nav-toggle').onclick=()=>setNav(notebook.dataset.nav!=='open');
$('back').onclick=()=>{
  if(canLeave()){
    if(editing)open(current,false,false);
    notebook.dataset.mobilePane='list';
  }
};
$('edit').onclick=()=>{if(!saving&&draft&&!draft.deleted){setEditing(true);$('title').focus();}};
$('cancel-edit').onclick=()=>{if(canLeave())open(current);};
$('view-toggle').onclick=()=>{cardView=!cardView;localStorage.setItem('notes-view',cardView?'cards':'list');renderList();};
$('query').oninput=renderList;
$('task-filter').onchange=renderList;
$('refresh').onclick=$('settings-sync').onclick=()=>load(true);
for(const button of $('settings-nav').querySelectorAll('[data-section]'))button.onclick=()=>showSettings(button.dataset.section);
$('settings-open').onclick=()=>showSettings();
$('sidebar-settings').onclick=()=>showSettings();
$('settings-close').onclick=closeSettings;
form.oninput=event=>{
  if(editing&&['title','body','group','tags','pin'].includes(event.target.id)){
    markDirty();
    if(event.target.id==='body')renderPreview();
  }
};
form.onsubmit=event=>{event.preventDefault();if(editing)save();};
$('delete').onclick=()=>save({deleted:true});
$('restore').onclick=()=>save({deleted:false});
$('purge').onclick=()=>{if(confirm(t('Delete this note permanently?')))save({purged:true});};
$('language').onchange=()=>{
  language=$('language').value;
  localStorage.setItem('notes-language',language);
  applyLanguage();
  if(settingsSection==='storage')readStorage();
};
document.addEventListener('keydown',event=>{
  if(dialog.open)return;
  if(event.key==='Escape'){
    if(!$('settings').hidden)closeSettings();
    else if(notebook.dataset.nav==='open')setNav(false);
  }else if(event.key.toLowerCase()==='k'&&(event.ctrlKey||event.metaKey)&&$('settings').hidden){
    event.preventDefault();
    if(narrow.matches&&notebook.dataset.mobilePane==='detail'&&!editing)notebook.dataset.mobilePane='list';
    $('query').focus();
  }
});
window.addEventListener('beforeunload',event=>{
  if(dirty||recordingPending||recorder||uploading){event.preventDefault();event.returnValue='';}
});
applyLanguage();
load();
