'use strict';
const url=document.getElementById('url');
const upload=document.getElementById('torrent'), compose=document.getElementById('compose');
const $=id=>document.getElementById(id);
const message=$('message'), jobs=$('jobs'), dashboard=$('dashboard');
const states={queued:'Queued',running:'Downloading',paused:'Paused',completed:'Finished',failed:'Error',cancelled:'Cancelled',
  seeding:'Seeding',metadata:'Finding metadata',checking:'Checking files',waiting:'Action required'};
const groups={active:['queued','running','seeding','metadata','checking'],paused:['paused'],waiting:['waiting'],done:['completed','seeding'],failed:['failed']};
const actions={queued:[['pause','Pause'],['cancel','Cancel']],running:[['pause','Pause'],['cancel','Cancel']],
  paused:[['resume','Resume'],['cancel','Cancel']],failed:[['retry','Retry'],['forget','Remove from history']],
  waiting:[['browser','Continue in browser'],['cancel','Cancel']],
  completed:[['forget','Remove from history']],cancelled:[['forget','Remove from history']],
  seeding:[['pause','Stop seeding'],['forget','Remove from history']],
  metadata:[['pause','Pause'],['cancel','Cancel']],checking:[['pause','Pause'],['cancel','Cancel']]};
const errors={torrent_engine_unavailable:'The torrent engine is unavailable. Direct downloads are still available.',
  torrent_duplicate:'This torrent is already in the queue.',invalid_magnet:'Enter a valid BitTorrent v1 magnet link.',
  torrent_version_unsupported:'This BitTorrent format is unsupported.',invalid_torrent:'The .torrent file is invalid or too large.',
  invalid_folder:'Use a relative path to an existing writable subfolder.',
  invalid_settings:'Check the values you entered.',settings_changed:'Settings changed on the server. Close and reopen this screen.',
  job_not_found:'The download was removed.',
  invalid_state:'The download changed. Refresh the queue and try again.',
  invalid_url:'Enter a valid HTTP or HTTPS download link.',
  auth_required:'Sign in with your UConnect account to continue.',
  invalid_credentials:'Invalid UConnect username or password.',
  invalid_access_settings:'Check your username and try again.',
  password_required:'Set a password to enable sign-in.',
  invalid_password:'Use a password of 8 to 128 characters.',
  too_many_attempts:'Too many attempts. Wait a minute and try again.',
  invalid_language:'Choose English or Italiano.'};
let current={jobs:[]}, busy=false, signedIn=false, accessRequired=false;
let storageInfo=null,storageBusy=false,storageNext=0,storageGeneration=0;
let token=sessionStorage.getItem('uconnect-session')||'';
const login=document.getElementById('login'), newButton=document.getElementById('new');
const loginUser=document.getElementById('login-user'), loginPassword=document.getElementById('login-password');
const signOut=$('sign-out'), detail=$('job-detail'), refreshButton=$('refresh'), settingsOpen=$('settings-open');
let filter='all', selectedJob=null, initial=true, actionInFlight=false;
const narrow=matchMedia('(max-width:710px)');
const shortcuts=Array.from(document.querySelectorAll('.sidebar [data-filter]'));
const search=document.getElementById('queue-search');
const searchLabel=search.closest('label'),wideHeader=matchMedia('(min-width:1101px)');
function placeSearch(){
  (wideHeader.matches?$('header-search'):$('queue-summary')).append(searchLabel);
}
wideHeader.addEventListener('change',placeSearch);placeSearch();
const settingsDialog=document.getElementById('settings-dialog'), filesDialog=document.getElementById('files-dialog');
const browserDialog=$('browser-dialog'), browserLink=$('browser-link'), browserStatus=$('browser-status');
const browserForm=$('browser-form'), directLink=$('browser-direct-url'), browserFile=$('browser-file');
let browserJob=null;
const settingsForm=document.getElementById('settings-form'), settingsStatus=document.getElementById('settings-status');
const accessForm=document.getElementById('access-form'), accessStatus=document.getElementById('access-status');
const accessUser=document.getElementById('access-user'), accessPassword=document.getElementById('access-password');
const accessToggle=document.getElementById('access-required'), settingsNotice=document.getElementById('settings-notice');
const transferTab=document.getElementById('tab-downloads'), accessTab=document.getElementById('tab-access');
const languageTab=document.getElementById('tab-language'), languageForm=document.getElementById('language-form');
const languageSelect=document.getElementById('language'), languageStatus=document.getElementById('language-status');
let settingsRevision, accessRevision, hasPassword=false, settingsRequest=0, fileJob=null, fileOffset=0, filePageSize=80, fileRequest=0;
const folderDialog=document.getElementById('folder-dialog');
const folderList=document.getElementById('folder-list'), folderUse=document.getElementById('folder-use');
const folderParent=document.getElementById('folder-parent'), folderStatus=document.getElementById('folder-status');
let folderRequest=0;
const umbrelSettings=new URL('/?dialog=app-settings&app=uconnect-downloads&view=storage',location.origin);
umbrelSettings.port='';
const diskInstructions=document.getElementById('disk-instructions');
for(const link of document.querySelectorAll('[data-storage-slot]')){
  link.href=umbrelSettings.href;
  link.onclick=()=>{
    diskInstructions.textContent=t('In Umbrel, open Access to your folders and select “{slot}”. Choose a drive and folder, save, then return here.')
      .replace('{slot}',link.dataset.storageSlot);
    diskInstructions.hidden=false;
  };
}
const folders=['download_subfolder','temporary_subfolder'];
const numbers=['download_limit','upload_limit','active_torrents','seed_ratio'];
async function api(path,body) {
  const sentToken=token;
  const headers={'X-UConnect-Client':'1'};
  if(sentToken)headers.Authorization='Bearer '+sentToken;
  const options={headers,redirect:'error',cache:'no-store'};
  if(body!==undefined){
    options.method='POST';
    const file=body instanceof Blob;
    options.body=file?body:JSON.stringify(body);
    headers['Content-Type']=file?'application/octet-stream':'application/json';
  }
  const response=await fetch(path,options);
  if(!response.ok){
    const data=await response.json().catch(()=>({}));
    if(data.error==='auth_required'&&sentToken===token)lockQueue();
    throw Error(t(errors[data.error]||'The operation failed.'));
  }
  return response.json();
}
function storeToken(value){
  token=value||'';
  if(token)sessionStorage.setItem('uconnect-session',token);
  else sessionStorage.removeItem('uconnect-session');
}
function lockQueue(){
  signedIn=false;accessRequired=true;storeToken('');
  storageInfo=null;storageNext=0;storageGeneration++;
  login.hidden=false;newButton.hidden=true;signOut.hidden=true;refreshButton.hidden=true;settingsOpen.hidden=true;
  dashboard.hidden=true;settingsDialog.hidden=true;
  compose.hidden=true;newButton.setAttribute('aria-expanded','false');
  url.value='';upload.value='';current={jobs:[]};jobs.replaceChildren();detail.replaceChildren();
  selectedJob=null;initial=true;dashboard.dataset.pane='list';
  connectionStatus('offline','Sign in');
  if(filesDialog.open)filesDialog.close();
  if(folderDialog.open)folderDialog.close();
  if(browserDialog.open)browserDialog.close();
}
async function loadAccess(){
  try{
    const data=await api('/api/access');
    setWebLanguage(data.language);
    accessRequired=data.required;
    if(data.authenticated)await refresh();
    else lockQueue();
  }catch(e){connectionStatus('offline','Server unavailable');message.textContent=e.message}
}
function bytes(value){
  const units=['B','KB','MB','GB','TB'];let i=0;
  while(value>=1024&&i<units.length-1){value/=1024;i++}
  return new Intl.NumberFormat(webLanguage,{maximumFractionDigits:i===0?0:1}).format(value)+' '+units[i];
}
const percentage=value=>new Intl.NumberFormat(webLanguage,{style:'percent',maximumFractionDigits:1}).format(Math.min(1,value));
function element(tag,text,className){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  if(className)node.className=className;
  return node;
}

const icons={
  queue:'M5 6h14M5 12h14M5 18h14',down:'M12 4v13m-5-5 5 5 5-5M4 20h16',
  up:'M12 18V5m-5 5 5-5 5 5M4 21h16',pause:'M8 5v14m8-14v14',
  check:'m4 12 5 5L20 6',warning:'M12 3 2 20h20zM12 9v4m0 3h.01',
  search:'M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14zm5-2 4 4',
  sync:'M20 5v5h-5m5 0A8 8 0 0 0 6 6m-2 13v-5h5m-5 0a8 8 0 0 0 14 4',
  settings:'M11 2h2l.7 3 2 .8 2.7-1.6 1.4 1.4-1.6 2.7.8 2 3 .7v2l-3 .7-.8 2 1.6 2.7-1.4 1.4-2.7-1.6-2 .8-.7 3h-2l-.7-3-2-.8-2.7 1.6-1.4-1.4 1.6-2.7-.8-2-3-.7v-2l3-.7.8-2L4.2 5.6l1.4-1.4 2.7 1.6 2-.8zM15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0',
  plus:'M12 5v14M5 12h14',back:'M19 12H5m7-7-7 7 7 7',drive:'M4 5h16l2 9v5H2v-5zM2 14h20M6 17h1',
  lock:'M6 10h12v10H6zm2 0V7a4 4 0 0 1 8 0v3m-4 4v2',moon:'M20 15a9 9 0 0 1-11-11 9 9 0 1 0 11 11z',
  globe:'M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0M3 12h18m-9-9a14 14 0 0 1 0 18m0-18a14 14 0 0 0 0 18',
  exit:'M11 5H5v14h6m2-7h8m-4-4 4 4-4 4',close:'m6 6 12 12M6 18 18 6'
};

function icon(name){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg'), path=document.createElementNS(ns,'path');
  svg.setAttribute('class','icon');
  svg.setAttribute('aria-hidden','true');
  svg.setAttribute('viewBox','0 0 24 24');
  path.setAttribute('d',icons[name]);
  svg.append(path);
  return svg;
}

function connectionStatus(state,label){
  $('connection').dataset.state=state;
  $('connection-text').textContent=t(label);
  $('connection').title=t(label);
}

const categories={all:'Queue',active:'Active',queued:'Queued',paused:'Paused',waiting:'Action required',done:'Completed',torrent:'Torrent',failed:'Errors'};
const jobBytes=job=>bytes(job.received||0)+(job.total?' / '+bytes(job.total):'');
const jobStatus=job=>t(states[job.status]||job.status);
const matchesFilter=(job,key)=>key==='all'||(key==='queued'?job.status==='queued':key==='torrent'?['torrent','magnet'].includes(job.kind):(groups[key]||[]).includes(job.status));

function showCompose(show){
  compose.hidden=!show;
  newButton.setAttribute('aria-expanded',String(show));
  if(show){dashboard.dataset.pane='detail';url.focus();}
  else if(!selectedJob)dashboard.dataset.pane='list';
  renderDetail();
}

function render(){
  const focus=document.activeElement?.dataset.focus;
  const needle=search.value.trim().toLocaleLowerCase(webLanguage);
  const shown=current.jobs.filter(job=>matchesFilter(job,filter)&&job.name.toLocaleLowerCase(webLanguage).includes(needle));
  if(!shown.some(job=>job.id===selectedJob))selectedJob=null;
  if(initial&&shown.length)initial=false;
  if(!selectedJob&&compose.hidden)dashboard.dataset.pane='list';
  for(const button of shortcuts){
    const category=button.dataset.filter;
    button.setAttribute('aria-pressed',String(category===filter));
    button.lastElementChild.textContent=current.jobs.filter(job=>matchesFilter(job,category)).length;
  }
  $('queue-title').textContent=t(categories[filter]);
  $('count').textContent=shown.length+' / '+current.jobs.length+' '+t('tasks');
  $('dl').textContent=bytes(current.download_speed||0)+'/s';
  $('ul').textContent=bytes(current.upload_speed||0)+'/s';
  const stats=$('transfer-summary');
  const facts=[
    ['active','Active','down',current.jobs.filter(job=>['running','metadata','checking','seeding'].includes(job.status)).length],
    ['queued','Queued','queue',current.jobs.filter(job=>job.status==='queued').length],
    ['done','Completed','check',current.jobs.filter(job=>['completed','seeding'].includes(job.status)).length],
    storageInfo?.available&&storageInfo.total>0
      ?['storage','Storage','drive',bytes(storageInfo.used)]
      :['rate','Download rate','down',bytes(current.download_speed||0)+'/s']
  ];
  stats.replaceChildren(...facts.map(([kind,label,glyph,value])=>{
    const card=element('div',undefined,'suite-card transfer-stat');card.dataset.kind=kind;
    const mark=element('span',undefined,'dot');mark.append(icon(glyph));
    const copy=element('div');copy.className='stat-copy';
    copy.append(element('strong',String(value)),element('small',t(label)));
    if(kind==='storage'){
      copy.append(element('small',t('of')+' '+bytes(storageInfo.total)));
      const bar=element('progress');bar.max=storageInfo.total;bar.value=storageInfo.used;
      bar.setAttribute('aria-label',t('Storage'));copy.append(bar);
    }
    card.append(mark,copy);return card;
  }));
  jobs.replaceChildren();
  if(!shown.length)jobs.append(element('p',t('No downloads in this view'),'empty'));
  for(const job of shown)jobs.append(jobCard(job));
  renderDetail();
  if(focus)Array.from(dashboard.querySelectorAll('button[data-focus]')).find(button=>button.dataset.focus===focus)?.focus({preventScroll:true});
}

function progressBar(job){
  const progress=element('progress');
  progress.max=job.total;
  progress.value=job.received;
  progress.setAttribute('aria-label',t('Progress'));
  return progress;
}

function jobCard(job){
  const card=element('div',undefined,'suite-card job-card');
  const row=jobRow(job), controls=element('div',undefined,'quick-actions');
  if(job.download_speed>0)controls.append(element('span',bytes(job.download_speed)+'/s','speed'));
  const action=(actions[job.status]||[]).find(([key])=>['pause','resume'].includes(key));
  if(action){
    const button=element('button',undefined,'secondary');
    button.type='button';button.title=t(action[1]);button.setAttribute('aria-label',t(action[1])+' '+job.name);
    button.dataset.focus=job.id+'-quick-'+action[0];button.disabled=actionInFlight;
    if(action[0]==='pause')button.append(icon('pause'));else button.textContent='▶';
    button.onclick=()=>operate(job,action[0]);controls.append(button);
  }
  const more=element('button','⋯','secondary');more.type='button';more.title=t('Download details');
  more.setAttribute('aria-label',t('Download details')+' '+job.name);
  more.dataset.focus=job.id+'-more';more.onclick=()=>row.click();
  controls.append(more);card.append(row,controls);return card;
}
function jobRow(job){
  const button=element('button',undefined,'job'), dot=element('span',undefined,'dot');
  button.type='button';
  button.dataset.focus='job-'+job.id;
  button.setAttribute('aria-current',String(job.id===selectedJob));
  dot.dataset.state=job.status;
  dot.setAttribute('aria-hidden','true');
  dot.append(icon({completed:'check',paused:'pause',failed:'warning',waiting:'warning',seeding:'up',cancelled:'close'}[job.status]||'down'));
  const copy=element('span',undefined,'job-copy'), meta=element('span',undefined,'job-meta');
  copy.append(element('strong',job.name));
  meta.append(element('span',jobStatus(job)),element('span',jobBytes(job)));
  copy.append(meta);
  if(job.total>0)copy.append(progressBar(job));
  button.append(dot,copy);
  button.onclick=()=>{
    selectedJob=job.id;
    showCompose(false);
    dashboard.dataset.pane='detail';
    render();
  };
  return button;
}

function renderDetail(){
  const job=current.jobs.find(item=>item.id===selectedJob);
  $('detail-empty').hidden=!!job||!compose.hidden;
  detail.hidden=!job||!compose.hidden;
  if(!job){detail.replaceChildren();return;}
  if(!compose.hidden)return;
  detail.replaceChildren();
  const labels=element('div',undefined,'pills'), state=element('span',jobStatus(job),'pill');
  state.dataset.state=job.status;
  labels.append(state,element('span',(job.kind||'HTTP').toUpperCase(),'pill'));
  detail.append(labels,element('h2',job.name,'detail-title'));
  if(job.status==='waiting')detail.append(element('p',t(job.error==='verification_required'
    ?'The site requests verification. Complete it in your browser.'
    :'This link opens a download page on the provider’s site.')));
  const progress=element('div',undefined,'detail-progress'), pace=element('div',undefined,'bar');
  pace.append(element('span',jobBytes(job)));
  if(job.total>0){pace.append(element('span',percentage(job.received/job.total)));progress.append(pace,progressBar(job));}
  else progress.append(pace);
  detail.append(progress);
  const summary=element('dl',undefined,'detail-stats');
  const facts=[['Download rate',bytes(job.download_speed||0)+'/s'],['Upload rate',bytes(job.upload_speed||0)+'/s']];
  if(job.eta>0)facts.push(['Time remaining',Math.ceil(job.eta/60)+' min']);
  if(job.peers>0)facts.push(['Peers',job.peers]);
  for(const [label,value] of facts){
    const item=element('div');item.append(element('dt',t(label)),element('dd',value));summary.append(item);
  }
  detail.append(summary);
  const buttons=element('div',undefined,'actions');
  const available=[...(actions[job.status]||[])];
  if(job.status!=='waiting')available.push(['files','Files']);
  for(const [action,label] of available){
    const button=element('button',t(label));
    button.type='button';
    button.dataset.focus=job.id+'-'+action;
    if(!['pause','resume','retry','browser'].includes(action))button.className='secondary';
    if(action==='cancel')button.classList.add('danger');
    button.disabled=actionInFlight;
    button.onclick=()=>operate(job,action);
    buttons.append(button);
  }
  detail.append(buttons);
}

async function operate(job,action){
  if(actionInFlight)return;
  if(action==='files'){openFiles(job);return;}
  if(action==='browser'){openBrowserStep(job);return;}
  if(action==='cancel'&&!confirm(t('Cancel this download?')))return;
  actionInFlight=true;
  renderDetail();
  try{
    await api('/api/jobs/'+job.id+'/'+action,{});
    await refresh();
  }catch(e){message.textContent=e.message;}
  finally{actionInFlight=false;render();}
}

async function openBrowserStep(job){
  browserJob=job;
  browserForm.reset();browserLink.hidden=true;
  browserLink.removeAttribute('href');
  browserStatus.textContent=t('Loading…');
  browserDialog.showModal();
  try{
    const data=await api('/api/jobs/'+job.id+'/browser');
    if(!browserDialog.open||browserJob!==job)return;
    const target=new URL(data.url);
    if(!['http:','https:'].includes(target.protocol)||target.username||target.password)throw Error(t('The operation failed.'));
    browserLink.href=target.href;browserLink.hidden=false;
    browserStatus.textContent='';
  }catch(e){if(browserDialog.open&&browserJob===job)browserStatus.textContent=e.message;}
}

async function finishBrowserStep(action){
  if(!browserJob||actionInFlight)return;
  const file=browserFile.files[0];
  const link=directLink.value.trim();
  if(action==='import'&&!file){browserStatus.textContent=t('Choose the file downloaded from the site.');browserFile.focus();return;}
  if(action==='continue'&&(!directLink.reportValidity()||!link))return;
  const job=browserJob;
  const path='/api/jobs/'+job.id+'/'+action;
  actionInFlight=true;
  $('browser-continue').disabled=$('browser-import').disabled=true;
  browserStatus.textContent=t(action==='import'?'Sending file to Umbrel…':'Loading…');
  try{
    if(action==='import')await api(path+'?'+new URLSearchParams({name:file.name}),file);
    else await api(path,{url:link});
    if(browserDialog.open&&browserJob===job){
      filter='all';selectedJob=job.id;
      browserDialog.close();
    }
    await refresh();
  }catch(e){if(browserDialog.open&&browserJob===job)browserStatus.textContent=e.message;}
  finally{
    actionInFlight=false;
    $('browser-continue').disabled=$('browser-import').disabled=false;
    renderDetail();
  }
}
browserDialog.addEventListener('close',()=>{browserJob=null;browserForm.reset();browserLink.removeAttribute('href');});
$('browser-close').onclick=()=>browserDialog.close();
browserForm.onsubmit=event=>{event.preventDefault();finishBrowserStep('continue');};
$('browser-import').onclick=()=>finishBrowserStep('import');

async function openSettingsSection(section){
  const request=++settingsRequest;
  const showAccess=section==='access';
  const showLanguage=section==='language';
  const showAppearance=section==='appearance';
  accessTab.setAttribute('aria-pressed',String(showAccess));
  languageTab.setAttribute('aria-pressed',String(showLanguage));
  transferTab.setAttribute('aria-pressed',String(section==='downloads'));
  $('tab-appearance').setAttribute('aria-pressed',String(showAppearance));
  $('appearance-panel').hidden=!showAppearance;
  accessForm.hidden=true;settingsForm.hidden=true;languageForm.hidden=true;
  settingsNotice.hidden=showAppearance;
  if(showAppearance)return;
  settingsNotice.textContent=t('Loading…');
  try{
    if(showLanguage){
      const data=await api('/api/access');
      if(request!==settingsRequest||settingsDialog.hidden)return;
      languageSelect.value=data.language==='it'?'it':'en';
      languageStatus.textContent='';languageForm.hidden=false;
    }else if(showAccess){
      const data=await api('/api/access/settings');
      if(request!==settingsRequest||settingsDialog.hidden)return;
      accessRevision=data.revision;hasPassword=data.has_password;
      accessUser.value=data.username;accessToggle.checked=data.required;accessPassword.value='';
      accessStatus.textContent='';updatePasswordHint();accessForm.hidden=false;
    }else{
      const data=await api('/api/settings');
      if(request!==settingsRequest||settingsDialog.hidden)return;
      settingsRevision=data.revision;
      for(const field of [...folders,...numbers])document.getElementById(field).value=data[field];
      settingsStatus.textContent='';settingsForm.hidden=false;
    }
    settingsNotice.hidden=true;
  }catch(e){if(request===settingsRequest)settingsNotice.textContent=e.message}
}
document.getElementById('settings-open').onclick=()=>{
  if(login.hidden===false){message.textContent=t(errors.auth_required);loginUser.focus();return}
  if(!signedIn)return;
  dashboard.hidden=true;settingsDialog.hidden=false;newButton.hidden=true;
  openSettingsSection('downloads');
};
function chooseFolder(kind,field){
  document.getElementById('folder-title').textContent=t(kind==='downloads'?'Download folder':'Temporary torrent folder');
  document.getElementById('folder-path').textContent='';
  folderDialog.showModal();
  loadFolder(kind,field,field.value.trim(),0);
}
async function loadFolder(kind,field,path,offset){
  const request=++folderRequest;
  folderStatus.textContent=t('Loading…');
  if(offset===0)folderList.replaceChildren();
  folderUse.disabled=folderParent.disabled=true;
  try{
    const page=await api('/api/folders?'+new URLSearchParams({kind,path,offset}));
    if(request!==folderRequest||!folderDialog.open)return;
    document.getElementById('folder-path').textContent='/'+page.path;
    folderStatus.textContent=page.folders.length?'':t('No subfolders.');
    folderUse.disabled=!page.writable;
    if(!page.writable)folderStatus.textContent=t('This folder is not writable.');
    folderUse.onclick=()=>{field.value=page.path;folderDialog.close()};
    folderParent.disabled=!page.path;
    folderParent.onclick=()=>loadFolder(kind,field,page.parent,0);
    for(const item of page.folders){
      const button=document.createElement('button');button.type='button';button.className='secondary folder-entry';
      button.textContent=item.name;button.onclick=()=>loadFolder(kind,field,item.path,0);folderList.append(button);
    }
    if(page.next_offset!==null){
      const more=document.createElement('button');more.type='button';more.className='secondary';more.textContent=t('More folders');
      more.onclick=()=>{more.remove();loadFolder(kind,field,path,page.next_offset)};folderList.append(more);
    }
  }catch(e){
    if(request!==folderRequest||!folderDialog.open)return;
    folderStatus.textContent=e.message;
    folderParent.disabled=!path;
    folderParent.onclick=()=>loadFolder(kind,field,'',0);
  }
}
document.getElementById('subfolder-downloads').onclick=()=>chooseFolder('downloads',document.getElementById('download_subfolder'));
document.getElementById('subfolder-temporary').onclick=()=>chooseFolder('temporary',document.getElementById('temporary_subfolder'));
document.getElementById('folder-close').onclick=()=>folderDialog.close();
folderDialog.onclose=()=>{folderRequest++;folderList.replaceChildren()};
transferTab.onclick=()=>openSettingsSection('downloads');
accessTab.onclick=()=>openSettingsSection('access');
languageTab.onclick=()=>openSettingsSection('language');
$('tab-appearance').onclick=()=>openSettingsSection('appearance');
function closeSettings(){
  if(settingsDialog.hidden)return;
  settingsRequest++;settingsDialog.hidden=true;dashboard.hidden=!signedIn;newButton.hidden=!signedIn;
  settingsOpen.focus();
}
$('settings-close').onclick=closeSettings;
$('sidebar-settings').onclick=()=>settingsOpen.click();
languageForm.onsubmit=async event=>{
  event.preventDefault();
  const save=languageForm.querySelector('button[type="submit"]');
  save.disabled=true;
  try{
    const result=await api('/api/language',{language:languageSelect.value});
    setWebLanguage(result.language);
    if(signedIn){connectionStatus('online','Server connected');render();}
    message.textContent=current.torrent_available?'':t(errors.torrent_engine_unavailable);
    languageStatus.textContent=t('Language saved.');
  }catch(e){languageStatus.textContent=e.message}
  finally{save.disabled=false}
};
settingsForm.onsubmit=async event=>{
  event.preventDefault();
  const body={revision:settingsRevision};
  for(const field of folders)body[field]=document.getElementById(field).value.trim();
  for(const field of numbers)body[field]=document.getElementById(field).valueAsNumber;
  const submit=settingsForm.querySelector('button[type="submit"]');submit.disabled=true;
  try{
    const result=await api('/api/settings',body);settingsRevision=result.revision;
    storageInfo=null;storageNext=0;storageGeneration++;
    settingsStatus.textContent=t(result.torrent_applied?'Settings saved.':'Settings saved. Transmission will apply them when available.');
  }catch(e){settingsStatus.textContent=e.message}
  finally{submit.disabled=false}
};
function updatePasswordHint(){
  accessPassword.required=accessToggle.checked&&!hasPassword;
  document.getElementById('password-hint').textContent=t(hasPassword
    ?'Leave blank to keep the current password.'
    :'Choose a password with at least 8 characters before enabling sign-in.');
}
accessToggle.onchange=updatePasswordHint;
accessForm.onsubmit=async event=>{
  event.preventDefault();
  const submit=accessForm.querySelector('button[type="submit"]');submit.disabled=true;
  try{
    const result=await api('/api/access/settings',{required:accessToggle.checked,username:accessUser.value,
      password:accessPassword.value,revision:accessRevision});
    storeToken(result.token);accessRequired=result.required;
    accessRevision=result.revision;hasPassword=result.has_password;accessUser.value=result.username;
    accessPassword.value='';updatePasswordHint();signOut.hidden=!accessRequired;
    accessStatus.textContent=t('Access settings saved.');
  }catch(e){accessStatus.textContent=e.message}
  finally{submit.disabled=false}
};
function openFiles(job){
  fileJob=job.id;fileOffset=0;
  document.getElementById('files-name').textContent=job.name;
  document.getElementById('files-status').textContent=t('Loading…');
  document.getElementById('files-list').replaceChildren();
  filesDialog.showModal();loadFiles();
}
async function loadFiles(){
  const request=++fileRequest;
  const status=document.getElementById('files-status'), list=document.getElementById('files-list');
  const prev=document.getElementById('files-prev'), next=document.getElementById('files-next');
  prev.disabled=next.disabled=true;
  try{
    const page=await api('/api/jobs/'+fileJob+'/files?offset='+fileOffset);
    if(request!==fileRequest||!filesDialog.open)return;
    status.textContent=page.metadata_ready
      ?(page.files.length?(page.offset+1)+'–'+(page.offset+page.files.length)+' / '+page.total+' '+t('files'):t('No files'))
      :t('Waiting for magnet metadata…');
    const rows=page.files.map(file=>{
      const row=document.createElement('li'), title=document.createElement('strong'), caption=document.createElement('p');
      title.textContent=file.name;
      caption.textContent=bytes(file.received)+(file.total?' / '+bytes(file.total)+' · '+percentage(file.received/file.total):'')
        +(file.wanted?'':' · '+t('Skipped'));
      row.append(title,caption);
      if(file.total){const bar=document.createElement('progress');bar.max=file.total;bar.value=file.received;bar.setAttribute('aria-label',file.name);row.append(bar)}
      return row;
    });
    list.replaceChildren(...rows);
    prev.disabled=page.offset===0;next.disabled=page.offset+page.files.length>=page.total;
    if(!next.disabled)filePageSize=page.files.length;
  }catch(e){if(request===fileRequest&&filesDialog.open)status.textContent=e.message}
}
document.getElementById('files-prev').onclick=()=>{fileOffset=Math.max(0,fileOffset-filePageSize);loadFiles()};
document.getElementById('files-next').onclick=()=>{fileOffset+=filePageSize;loadFiles()};
document.getElementById('files-close').onclick=()=>filesDialog.close();
filesDialog.onclose=()=>{fileRequest++;fileJob=null};
async function refreshStorage(){
  if(!signedIn||storageBusy||Date.now()<storageNext)return;
  storageBusy=true;storageNext=Date.now()+60000;
  const generation=storageGeneration;
  try{
    const info=await api('/api/storage');
    if(signedIn&&generation===storageGeneration)storageInfo=info;
  }catch(error){if(generation===storageGeneration)storageInfo=null;}
  finally{storageBusy=false;}
}
async function refresh(){
  if(busy)return;
  busy=true;
  try{
    const updated=await api('/api/jobs');
    if(login.hidden===false)return;
    current=updated;signedIn=true;
    refreshStorage();
    dashboard.hidden=!settingsDialog.hidden;newButton.hidden=!settingsDialog.hidden;
    signOut.hidden=!accessRequired;refreshButton.hidden=false;settingsOpen.hidden=false;
    connectionStatus('online','Server connected');
    message.textContent=current.torrent_available?'':t(errors.torrent_engine_unavailable);
    render();
  }catch(e){
    if(login.hidden)connectionStatus('offline','Server unavailable');
    message.textContent=e.message;
  }finally{busy=false}
}
document.getElementById('refresh').onclick=refresh;
search.oninput=render;
for(const button of shortcuts)button.onclick=()=>{
  filter=button.dataset.filter;
  dashboard.dataset.pane='list';
  if(!compose.hidden)showCompose(false);
  render();
};
newButton.onclick=()=>{
  if(!settingsDialog.hidden)closeSettings();
  showCompose(compose.hidden);
};
$('compose-cancel').onclick=()=>showCompose(false);
$('detail-back').onclick=()=>{
  if(!compose.hidden)showCompose(false);
  dashboard.dataset.pane='list';
};
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&!settingsDialog.hidden&&!folderDialog.open&&!filesDialog.open)closeSettings();
});
const systemTheme=matchMedia('(prefers-color-scheme:dark)');
const theme=$('theme'),themeKey='download-theme';
theme.value=['light','dark','system'].includes(localStorage.getItem(themeKey))?localStorage.getItem(themeKey):'dark';
function applyTheme(){
  document.documentElement.dataset.theme=theme.value==='system'?(systemTheme.matches?'dark':'light'):theme.value;
}
theme.onchange=()=>{localStorage.setItem(themeKey,theme.value);applyTheme();};
systemTheme.addEventListener('change',applyTheme);
applyTheme();
for(const node of document.querySelectorAll('[data-icon]'))node.prepend(icon(node.dataset.icon));
login.onsubmit=async event=>{
  event.preventDefault();
  const submit=login.querySelector('button[type="submit"]');submit.disabled=true;
  try{
    const result=await api('/api/access/login',{username:loginUser.value,password:loginPassword.value});
    storeToken(result.token);loginPassword.value='';login.hidden=true;await loadAccess();
  }catch(e){message.textContent=e.message}
  finally{submit.disabled=false}
};
signOut.onclick=async()=>{
  try{await api('/api/access/logout',{});lockQueue();message.textContent='';loginUser.focus()}
  catch(e){message.textContent=e.message}
};
compose.onsubmit=async event=>{
  event.preventDefault();
  try{
    const file=upload.files[0];let body={url:url.value.trim()};
    if(file){
      if(url.value.trim())throw Error(t('Choose a file or enter a link.'));
      if(file.size>2097152)throw Error(t(errors.invalid_torrent));
      const data=new Uint8Array(await file.arrayBuffer());let binary='';
      for(let i=0;i<data.length;i+=65536)binary+=String.fromCharCode(...data.slice(i,i+65536));
      body={torrent:btoa(binary)};
    }
    if(!file&&!body.url)throw Error(t('Enter a link or choose a .torrent file.'));
    const added=await api('/api/jobs',body);
    url.value='';upload.value='';
    filter='all';search.value='';
    selectedJob=added.id||null;
    showCompose(false);
    await refresh()
  }catch(e){message.textContent=e.message}
};
setInterval(()=>{if(signedIn&&!document.hidden){refresh();if(filesDialog.open)loadFiles()}},3500);
loadAccess();
