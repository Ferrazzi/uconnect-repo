'use strict';
const $=id=>document.getElementById(id);
const tr={
  'Notes folder':'Cartella delle note','New note':'Nuova nota','Search notes':'Cerca note','Notes':'Note','Trash':'Cestino',
  'Choose a note or create one.':'Scegli una nota o creane una.','Title':'Titolo','Untitled':'Senza titolo','Group':'Taccuino',
  'Tags (comma separated)':'Tag (separati da virgola)','Bold':'Grassetto','Italic':'Corsivo','Heading':'Titolo',
  'Checklist':'Checklist','Link':'Link','Contact':'Contatto','Image':'Immagine','Take photo':'Scatta foto',
  'Import audio':'Importa audio','Record audio':'Registra audio','Stop recording':'Ferma registrazione','Write a note…':'Scrivi una nota…',
  'Move to trash':'Sposta nel cestino','Restore':'Ripristina','Delete permanently':'Elimina definitivamente',
  'Pin note':'Fissa nota','Save':'Salva','Cancel':'Annulla','All notebooks':'Tutti i taccuini','All tags':'Tutti i tag',
  'Name':'Nome','Email':'Email','Phone':'Telefono','Address or number':'Indirizzo o numero','Label':'Etichetta','Remove':'Rimuovi',
  'Saved.':'Salvata.','This file is unsupported or exceeds 16 MB.':'Formato non supportato o file oltre 16 MB.',
  'Discard unsaved changes?':'Scartare le modifiche non salvate?','Delete this note permanently?':'Eliminare definitivamente questa nota?',
  'Recording requires HTTPS and microphone access. You can import an audio file.':'Per registrare servono HTTPS e accesso al microfono. Puoi importare un file audio.',
  'The note changed elsewhere. A copy of your edit was saved.':'La nota è stata modificata altrove. Le tue modifiche sono state salvate in una copia.',
  'The notebook is unavailable. Check its folder in Umbrel and try again.':'Taccuino non disponibile. Controlla la cartella in Umbrel e riprova.',
  'Uploading…':'Caricamento…','Recording…':'Registrazione…','Use a website, email or phone link.':'Usa un link web, email o telefono.',
  'Loading…':'Caricamento…'
};
let language=localStorage.getItem('notes-language')||(navigator.language.startsWith('it')?'it':'en');
const t=value=>language==='it'?(tr[value]||value):value;
const texts=Array.from(document.querySelectorAll('[data-t]'),node=>[node,node.textContent]);
const placeholders=Array.from(document.querySelectorAll('[data-placeholder]'),node=>[node,node.placeholder]);
const formats={bold:['**','**'],italic:['*','*'],heading:['\n# ',''],check:['\n- [ ] ','']};
const names={invalid_note:'The notebook is unavailable. Check its folder in Umbrel and try again.',
  invalid_attachment:'This file is unsupported or exceeds 16 MB.',invalid_size:'This file is unsupported or exceeds 16 MB.'};
const form=$('editor'), body=$('body'), status=$('status'), dialog=$('entry');
const notes=new Map();
let workspace='', current=null, draft=null, dirty=false, trash=false, saving=false, loading=false, recorder=null;
const storage=new URL('/?dialog=app-settings&app=uconnect-notes&view=storage',location.origin);
storage.port='';
$('storage').href=storage.href;

function message(text){status.textContent=t(text);}
function element(tag,text){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  return node;
}
function applyLanguage(){
  document.documentElement.lang=language;
  $('language').value=language;
  for(const [node,text] of texts)node.textContent=t(text);
  for(const [node,text] of placeholders)node.placeholder=t(text);
  renderList();
  renderCards();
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
async function load(){
  if(loading||saving)return;
  loading=true;
  const replacement=new Map();
  try{
    let next='',identity='';
    do{
      const data=await request('/api/notes?after='+encodeURIComponent(next));
      if(identity&&data.workspace!==identity)throw new Error('The notebook is unavailable. Check its folder in Umbrel and try again.');
      identity=data.workspace;
      for(const row of data.records)replacement.set(row.note.id,row);
      next=data.next;
    }while(next);
    if(workspace&&workspace!==identity&&dirty)return;
    workspace=identity;
    const updated=current?replacement.get(current.note.id):null;
    notes.clear();
    for(const [id,entry] of replacement)notes.set(id,entry);
    if(!dirty&&current?.revision!==updated?.revision)open(updated);
    else renderList();
    $('new').disabled=false;
    if(status.dataset.offline==='1'){message('');delete status.dataset.offline;}
  }catch(error){status.dataset.offline='1';message(error.message);}
  finally{loading=false;}
}
function options(control,entries,label){
  const existing=control.value;
  control.replaceChildren(new Option(t(label),''));
  for(const name of entries.sort((a,b)=>a.localeCompare(b,language)))control.add(new Option(name,name));
  control.value=Array.from(control.options).some(option=>option.value===existing)?existing:'';
}
function renderList(){
  const available=[...notes.values()].filter(({note})=>!note.purged);
  const scope=available.filter(({note})=>note.deleted===trash);
  const groups=[...new Set(scope.map(({note})=>note.group).filter(Boolean))];
  options($('group-filter'),groups,'All notebooks');
  options($('tag-filter'),[...new Set(scope.flatMap(({note})=>note.tags))],'All tags');
  $('groups').replaceChildren(...groups.map(group=>new Option(group,group)));
  const query=$('query').value.trim().toLocaleLowerCase(language);
  const list=$('list');list.replaceChildren();
  const selected=scope.filter(({note})=>
    (!$('group-filter').value||note.group===$('group-filter').value)&&(!$('tag-filter').value||note.tags.includes($('tag-filter').value))
    &&(!query||[note.title,note.body,note.group,...note.tags].join(' ').toLocaleLowerCase(language).includes(query)));
  selected.sort((a,b)=>Number(b.note.pinned)-Number(a.note.pinned)||b.note.modified-a.note.modified);
  for(const entry of selected){
    const note=entry.note, button=element('button');
    button.className='note-row';
    button.setAttribute('aria-pressed',String(draft?.id===note.id));
    const text=element('span');
    text.append(element('strong',(note.pinned?'★ ':'')+(note.title||t('Untitled'))));
    text.append(element('small',[note.group,...note.tags].filter(Boolean).join(' · ')||new Date(note.modified).toLocaleDateString(language)));
    const photo=note.media.find(asset=>asset.mime.startsWith('image/'));
    if(photo){
      const image=element('img');image.src='/api/attachments/'+photo.id;image.alt='';image.loading='lazy';
      button.append(image);
    }
    button.append(text);
    button.onclick=()=>{if(canLeave())open(entry);};
    list.append(button);
  }
  $('active').setAttribute('aria-pressed',String(!trash));$('trash').setAttribute('aria-pressed',String(trash));
}
function randomHex(size){return Array.from(crypto.getRandomValues(new Uint8Array(size)),byte=>byte.toString(16).padStart(2,'0')).join('');}
function uuid(){const id=randomHex(16);return id.slice(0,8)+'-'+id.slice(8,12)+'-4'+id.slice(13,16)+'-8'+id.slice(17,20)+'-'+id.slice(20);}
function blank(){return {id:uuid(),title:'',body:'',group:'',pinned:false,tags:[],contacts:[],media:[],deleted:false,purged:false};}
function canLeave(){return !saving&&!recorder&&(!dirty||confirm(t('Discard unsaved changes?')));}
function open(entry,fresh=false){
  current=entry;
  draft=entry?JSON.parse(JSON.stringify(entry.note)):fresh?blank():null;
  dirty=false;
  form.hidden=!draft;
  $('empty').hidden=!!draft;
  if(draft){
    $('title').value=draft.title;body.value=draft.body;$('group').value=draft.group;$('tags').value=draft.tags.join(', ');
    $('pin').checked=draft.pinned;
    $('delete').hidden=!entry||draft.deleted;$('restore').hidden=$('purge').hidden=!draft.deleted;$('save').hidden=draft.deleted;
    for(const control of form.querySelectorAll('input:not([type=file]), textarea, .tools button'))control.disabled=draft.deleted;
    renderPreview();renderCards();
  }
  renderList();
}
function snapshot(){
  return {...draft,title:$('title').value.trim(),body:body.value,group:$('group').value.trim(),
    tags:[...new Set($('tags').value.split(',').map(tag=>tag.trim().slice(0,48)).filter(Boolean))].slice(0,24),
    pinned:$('pin').checked,modified:Date.now()};
}
async function save(change={}){
  if(!draft||saving||recorder)return;
  saving=true;
  const note={...snapshot(),...change};
  const saveButton=$('save');saveButton.disabled=true;
  const controls=[...form.querySelectorAll('button:not(:disabled), input:not(:disabled), textarea:not(:disabled)')];
  for(const control of controls)control.disabled=true;
  try{
    let record;
    try{record=await request('/api/notes',{workspace,base:current?.revision||'',revision:randomHex(32),note});}
    catch(error){
      if(error.error!=='conflict'||note.deleted||note.purged)throw error;
      record=await request('/api/notes',{workspace,base:'',revision:randomHex(32),
        note:{...note,id:uuid(),title:(note.title+' (conflict)').slice(0,160)}});
      if(error.current)notes.set(error.current.note.id,error.current);
      message('The note changed elsewhere. A copy of your edit was saved.');
    }
    notes.set(record.note.id,record);
    open(record.note.purged?null:record);
    if(!status.textContent.includes(t('The note changed elsewhere. A copy of your edit was saved.')))message('Saved.');
  }catch(error){message(error.message);}
  finally{
    for(const control of controls)if(!draft?.deleted||control.matches('#restore,#purge'))control.disabled=false;
    saveButton.disabled=false;saving=false;
  }
}
function safeLink(value){
  if(/[\s()[\]<>]/.test(value))return '';
  try{
    const uri=new URL(value);
    if(['https:','http:'].includes(uri.protocol)&&uri.hostname&&!uri.username&&!uri.password)return uri.href;
    if(uri.protocol==='mailto:'&&/^[^@\s?]+@[^@\s?]+$/.test(value.slice(7)))return value;
    if(uri.protocol==='tel:'&&/^\+?[0-9().-]{3,30}$/.test(value.slice(4)))return value;
  }catch(_ignored){}
  return '';
}
function linked(label,value){
  const url=safeLink(value);
  if(!url)return element('span',label);
  const a=element('a',label);a.href=url;
  if(url.startsWith('http')){a.target='_blank';a.rel='noopener noreferrer';}
  return a;
}
function inline(node,line){
  const pattern=/\[([^\]\n]+)\]\(([^)\n]+)\)|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*/g;
  let end=0;
  for(const match of line.matchAll(pattern)){
    node.append(line.slice(end,match.index));
    node.append(match[1]?linked(match[1],match[2]):element(match[3]?'strong':'em',match[3]||match[4]));
    end=match.index+match[0].length;
  }
  node.append(line.slice(end));
}
function renderPreview(){
  const preview=$('preview');preview.replaceChildren();
  let offset=0;
  for(const line of body.value.split('\n')){
    const match=line.match(/^- \[([ xX])\] (.*)$/);
    const row=element(line.startsWith('# ')?'h2':'p');
    if(match){
      const mark=element('input');mark.type='checkbox';mark.checked=match[1]!==' ';mark.disabled=!!draft?.deleted;
      mark.setAttribute('aria-label',match[2]||t('Checklist'));
      const index=offset+3;
      mark.onchange=()=>{body.setRangeText(mark.checked?'x':' ',index,index+1,'preserve');dirty=true;renderPreview();};
      row.append(mark);inline(row,match[2]);
    }else inline(row,line.startsWith('# ')?line.slice(2):line);
    preview.append(row);offset+=line.length+1;
  }
}
function renderCards(){
  const cards=$('cards');cards.replaceChildren();
  if(!draft)return;
  for(const [key,items] of [['contacts',draft.contacts],['media',draft.media]]){
    items.forEach((item,index)=>{
      const card=element('article');card.className='asset';
      if(key==='contacts'){
        card.append(element('strong',item.name||t('Contact')));
        if(item.email)card.append(linked(item.email,'mailto:'+item.email));
        if(item.phone)card.append(linked(item.phone,'tel:'+item.phone.replace(/[\s()]/g,'').replace(/\s/g,'')));
      }else{
        card.append(element('strong',item.name));
        const media=element(item.mime.startsWith('image/')?'img':'audio');
        media.src='/api/attachments/'+item.id;
        if(media.tagName==='IMG'){media.alt=item.name;media.loading='lazy';}
        else {media.controls=true;media.preload='none';}
        card.append(media);
      }
      if(!draft.deleted){
        const remove=element('button',t('Remove'));remove.type='button';
        remove.onclick=()=>{items.splice(index,1);dirty=true;renderCards();};
        card.append(remove);
      }
      cards.append(card);
    });
  }
}
function promptFields(title,fields,onSave){
  $('entry-title').textContent=t(title);$('entry-fields').replaceChildren();
  const inputs=fields.map(([name,max])=>{
    const label=element('label',t(name)), field=element('input');
    field.maxLength=max;label.append(field);$('entry-fields').append(label);return field;
  });
  dialog.returnValue='';dialog.showModal();
  dialog.onclose=()=>{if(dialog.returnValue==='ok')onSave(...inputs.map(input=>input.value.trim()));};
}
function insert(before,after=''){
  body.setRangeText(before+body.value.slice(body.selectionStart,body.selectionEnd)+after,body.selectionStart,body.selectionEnd,'end');
  dirty=true;body.focus();renderPreview();
}
for(const button of document.querySelectorAll('[data-format]')){
  button.onclick=()=>{
    if(button.dataset.format!=='link'){insert(...formats[button.dataset.format]);return;}
    promptFields('Link',[['Label',120],['Address or number',500]],(label,address)=>{
      const candidate=/^\+?[0-9 ().-]{3,30}$/.test(address)?'tel:'+address.replace(/[\s()]/g,''):
        address.includes('@')&&!address.includes(':')?'mailto:'+address:address;
      if(!safeLink(candidate)){message('Use a website, email or phone link.');return;}
      insert('['+(label||address).replace(/[\[\]]/g,'')+']('+candidate+')');
    });
  };
}
async function upload(file,mime=file?.type,name=file?.name){
  if(!file||!draft||draft.media.length>=24)return;
  mime=String(mime||'').split(';')[0];
  const types=['image/jpeg','image/png','image/webp','image/gif','audio/mpeg','audio/mp4','audio/aac','audio/ogg','audio/wav','audio/webm','audio/flac'];
  mime=({'audio/x-wav':'audio/wav','audio/x-m4a':'audio/mp4','audio/mp3':'audio/mpeg','application/ogg':'audio/ogg'})[mime]||mime;
  if(!file.size||file.size>16*1024*1024||!types.includes(mime)){message('This file is unsupported or exceeds 16 MB.');return;}
  const target=draft;message('Uploading…');
  try{
    const item=await request('/api/attachments',file,mime);
    if(draft!==target)return;
    draft.media.push({id:item.id,mime,size:file.size,name:(name||'Audio').replace(/[\/\\\x00-\x1f]/g,'_').slice(0,140)});
    dirty=true;renderCards();message('');
  }catch(error){message(error.message);}
}
for(const action of ['image','photo','audio']){
  $(action).onclick=()=>$(action+'-file').click();
  $(action+'-file').onchange=event=>{const input=event.currentTarget;upload(input.files[0]);input.value='';};
}
$('record').onclick=async()=>{
  if(recorder){recorder.stop();return;}
  if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){message('Recording requires HTTPS and microphone access. You can import an audio file.');return;}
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
  }catch(_error){message('Recording requires HTTPS and microphone access. You can import an audio file.');}
};
$('contact').onclick=()=>promptFields('Contact',[['Name',120],['Email',254],['Phone',40]],(name,email,phone)=>{
  if(draft.contacts.length<24&&(name||email||phone)){draft.contacts.push({name,email,phone});dirty=true;renderCards();}
});
$('new').disabled=true;
$('new').onclick=()=>{if(canLeave()){trash=false;open(null,true);$('title').focus();}};
$('active').onclick=()=>{if(canLeave()){trash=false;open(null);}};
$('trash').onclick=()=>{if(canLeave()){trash=true;open(null);}};
for(const name of ['query','group-filter','tag-filter'])$(name).oninput=renderList;
form.oninput=event=>{
  if(['title','body','group','tags','pin'].includes(event.target.id)){dirty=true;renderPreview();}
};
form.onsubmit=event=>{event.preventDefault();save();};
$('delete').onclick=()=>save({deleted:true});
$('restore').onclick=()=>{trash=false;save({deleted:false});};
$('purge').onclick=()=>{if(confirm(t('Delete this note permanently?')))save({purged:true});};
$('language').onchange=()=>{language=$('language').value;localStorage.setItem('notes-language',language);applyLanguage();};
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
setInterval(()=>{if(!document.hidden&&!dirty)load();},12000);
applyLanguage();message('Loading…');status.dataset.offline='1';load();
