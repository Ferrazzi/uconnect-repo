"use strict";
const id = key => document.getElementById(key);
const content = id("content"), heading = id("heading"), modal = id("modal"), search = id("search");
const state = {config:null, view:"home", items:[], next:null, sort:"title", filter:"", seriesTitle:""};
let version=0, noticeTimer, queryTimer, shown="";
let density="medium", timeline="day";
let layoutMode=localStorage.getItem("uconnect-media-layout")==="list"?"list":"grid";
const tr = key => (state.config?.language==="it"?it[key]:null) || en[key] || key;
const photos = () => state.config.app==="photos";
const category = () => state.config.categories.find(item=>item.id===(photos()?state.view.slice(7):state.view));
const virtualAlbums = new Map();
const origins = {photos:"Umbrel library",external:"External disk",network:"Network folder"};
const clips = item => photos()&&item.mediaType==="video";
const shapes = {
 photo:'<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="8" cy="9" r="1.5"/><path d="m3 17 5-5 4 4 3-3 6 6"/>',
 film:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4m-4 6h4m10-6h4m-4 6h4"/>',
 folder:'<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
 list:'<path d="M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1"/>',
 grid:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
 star:'<path d="m12 3 2.8 5.7 6.3.9-4.5 4.4 1 6.2-5.6-2.9-5.6 2.9 1-6.2-4.5-4.4 6.3-.9Z"/>',
 settings:'<circle cx="12" cy="12" r="3"/><path d="M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2 2m8.8 8.8 2 2m0-12.8-2 2m-8.8 8.8-2 2"/>',
 scan:'<path d="M20 11a8 8 0 0 0-14-5L4 8m0-5v5h5m-5 5a8 8 0 0 0 14 5l2-2m0 5v-5h-5"/>',
 upload:'<path d="M12 16V4m-4 4 4-4 4 4M4 16v4h16v-4"/>',download:'<path d="M12 4v12m-4-4 4 4 4-4m-12 4v4h16v-4"/>',
 plus:'<path d="M12 5v14M5 12h14"/>',left:'<path d="m14 6-6 6 6 6"/>',right:'<path d="m10 6 6 6-6 6"/>',
 close:'<path d="m6 6 12 12M18 6 6 18"/>',play:'<path d="m9 5 11 7-11 7Z"/>',
 person:'<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 1 1 16 0"/>'
};
function el(tag, attrs={}, ...children) {
 const node=document.createElement(tag);
 for(const [key,value] of Object.entries(attrs)) {
   if(key.startsWith("on")) node.addEventListener(key.slice(2),value);
   else if(value!==null && value!==undefined) node.setAttribute(key,value);
 }
 node.append(...children.flat().filter(value=>value!==null&&value!==undefined));
 return node;
}
function icon(name) {
 const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
 svg.setAttribute("class","icon"); svg.setAttribute("viewBox","0 0 24 24"); svg.setAttribute("aria-hidden","true");
 svg.innerHTML=shapes[name];
 return svg;
}
function btn(key,action,glyph,css="",translate=true) {
 const label=translate?tr(key):key;
 return el("button",{type:"button",class:css,"aria-label":label,title:label,onclick:action},
  glyph?icon(glyph):null,el("span",{},label));
}
function report(message,error=false) {
 const box=id("notice"); box.hidden=false; box.dataset.error=String(error); box.textContent=message;
 clearTimeout(noticeTimer); noticeTimer=setTimeout(()=>{box.hidden=true;},error?9000:5000);
}
function reportError(error) {report(tr(en[error.message]?error.message:"Operation failed."),true);}
async function api(path,body,method) {
 const headers={"X-UConnect-Client":"1"}, options={headers,redirect:"error",cache:"no-store"};
 if(method){options.method=method;}
 if(body!==undefined&&!method) {
   options.method="POST"; headers["Content-Type"]="application/json"; options.body=JSON.stringify(body);
 } else if(body!==undefined&&method==="POST"){
   headers["Content-Type"]="application/json"; options.body=JSON.stringify(body);
 }
 const response=await fetch(path,options), data=await response.json();
 if(!response.ok) throw new Error(data.error);
 return data;
}
const params = data => new URLSearchParams(Object.entries(data).filter(([,value])=>value!==""&&value!==null));
const labels = {home:"Library",albums:"Albums",all:"All videos",favorites:"Favorites",continue:"Continue watching",series:"All series",settings:"Settings",photos:"Photos",clips:"Videos",trash:"Trash",screenshots:"Screenshots",panoramas:"Panoramas",sphere:"360° photos",live:"Live Photos"};
function title() {
 if(state.view.startsWith("album/")) return state.view.slice(6);
 if(state.view.startsWith("collection/")) return virtualAlbums.get(state.view.slice(11)) || tr("Albums");
 if(state.view.startsWith("series/")) return state.seriesTitle || tr("Series");
 if(photos()&&state.view==="home") return tr("Timeline");
 const source=category();
 return source ? (photos()?tr(origins[source.id]):source.name) : tr(labels[state.view]);
}
function go(view,keepSearch=false) {
 if(!keepSearch) search.value=state.filter="";
 state.view=view;state.items=[];state.next=null;
 refresh().catch(reportError);
}
function navEntry(label,view,glyph,translate=true) {
 const control=btn(label,()=>go(view),glyph,"",translate);
 if(state.view===view) control.setAttribute("aria-current","page");
 return control;
}
function chrome() {
 document.documentElement.lang=state.config.language;
 document.documentElement.dataset.theme=state.config.theme==="auto"
  ? (matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light") : state.config.theme;
 id("brand-name").textContent=tr(photos()?"Photos":"Video");
 id("brand-subtitle").textContent=tr(photos()?"Your personal photo gallery":"Movies, TV shows and personal videos");
 document.title="UConnect "+id("brand-name").textContent;
 search.placeholder=tr("Search library");search.setAttribute("aria-label",search.placeholder);
 id("actions").replaceChildren(
   photos()?btn("Upload media",uploadForm,"upload","primary"):btn("Add category",()=>categoryForm(),"plus","primary"),
   btn("Scan files",scan,"scan"), btn("Settings",()=>go("settings"),"settings"));
 const nav=[navEntry(photos()?"Timeline":"Library","home",photos()?"photo":"grid")];
 if(photos()) nav.push(navEntry("Albums","albums","folder"),navEntry("Photos","photos","photo"),navEntry("Videos","clips","film"));
 else nav.push(navEntry("All videos","all","film"),navEntry("Series","series","folder"),navEntry("Continue watching","continue","play"));
 nav.push(navEntry("Favorites","favorites","star"));
 if(photos()) {
   nav.push(navEntry("Trash","trash","folder"),el("p",{class:"nav-title"},tr("Origins")));
   nav.push(...state.config.categories.map(item=>navEntry(origins[item.id],"source/"+item.id,"folder")));
   nav.push(el("p",{class:"nav-title"},tr("Utilities")),navEntry("Screenshots","screenshots","photo"),
     navEntry("Panoramas","panoramas","photo"),navEntry("Live Photos","live","play"),navEntry("360° photos","sphere","photo"));
 }
 if(!photos()&&state.config.categories.length) {
   nav.push(el("p",{class:"nav-title"},tr("Categories")));
   nav.push(...state.config.categories.map(item=>navEntry(item.name,item.id,"folder",false)));
 }
 const settingsEntry=navEntry("Settings","settings","settings");settingsEntry.classList.add("settings-shortcut");
 nav.push(settingsEntry);
 id("nav").replaceChildren(...nav);
 const tools=[];
 if(state.view.startsWith("album/")||state.view.startsWith("collection/")) tools.push(btn("Albums",()=>go("albums"),"left"));
 if(state.view==="albums")tools.push(btn("New album",newAlbum,"plus","primary"));
 if(category()&&!photos()) {
   if(category().kind!=="personal") tools.push(btn("Match category",matchCategory,"scan"));
   tools.push(btn("Edit category",()=>categoryForm(category()),"settings"));
 }
 if(photos()&&!["albums","settings","trash"].includes(state.view)) {
   const intervals=select([["year",tr("Years")],["month",tr("Months")],["day",tr("Days")]],timeline);
   intervals.setAttribute("aria-label",tr("Timeline"));
   intervals.addEventListener("change",()=>{timeline=intervals.value;refresh().catch(reportError);});
   const size=select([["small",tr("Small")],["medium",tr("Medium")],["large",tr("Large")]],density);
   size.setAttribute("aria-label",tr("Thumbnail size"));
   size.addEventListener("change",()=>{density=size.value;content.dataset.density=density;});
   tools.push(intervals,size);
 }
 if(!photos()&&!["home","settings"].includes(state.view)) {
   const order=select([["title",tr("File name")],["recent",tr("Recently modified")]],state.sort);
   order.setAttribute("aria-label",tr("Sort"));
   order.addEventListener("change",()=>{state.sort=order.value;go(state.view,true);});
   tools.push(order);
 }
 if(!["settings","albums"].includes(state.view)){
   const viewControls=el("div",{class:"view-switch"});
   for(const [mode,label] of [["grid","Grid view"],["list","List view"]]){
     const control=btn(label,()=>{layoutMode=mode;localStorage.setItem("uconnect-media-layout",mode);chrome();},mode);
     control.setAttribute("aria-pressed",String(layoutMode===mode));viewControls.append(control);
   }
   tools.push(viewControls);
 }
 content.dataset.layout=layoutMode;
 heading.replaceChildren(el("h1",{},title()),el("div",{class:"toolbar"},tools));
}
function empty(key,action) {
 return el("div",{class:"empty"},icon(photos()?"photo":"film"),el("p",{},tr(key)),action);
}
function image(source, lazy=true, alt="") {
 return el("img",{src:source,alt,loading:lazy?"lazy":"eager",onerror:event=>{
   if(event.target.dataset.keep!=="true") event.target.remove();
 }});
}
function art(item,isPhoto=photos(),wide=false) {
 const clip=clips(item),source=clip?null:isPhoto?"/thumb/"+item.id:(wide&&item.backdrop)||item.poster||"/art/"+item.id;
 const thumb=!isPhoto&&!clip?"/thumb/"+item.id:null;
 const face=el("div",{class:"art"},icon(clip?"play":isPhoto?"photo":"film"),source?image(source):null);
 if(thumb&&source!=="/thumb/"+item.id){const img=face.querySelector("img");if(img)img.addEventListener("error",()=>{img.src=thumb;img.dataset.keep="true";},{once:true});}
 if(item.favorite) face.append(el("span",{class:"flag","aria-label":tr("Favorites")},"★"));
 if(!isPhoto&&item.duration>0&&item.position>0) face.append(el("progress",{
  class:"bar",max:item.duration,value:item.position,"aria-label":tr("Continue watching")
 }));
 return face;
}
function card(item,wide=false) {
 const title=item.episodeTitle||item.title, remaining=wide===true&&item.duration>item.position?Math.ceil((item.duration-item.position)/60)+" min "+tr("remaining"):null;
 const note=[item.episode,item.year,remaining].filter(Boolean).join(" · ");
 return el("button",{class:"tile",type:"button",title,"aria-label":title,onclick:()=>photos()&&!clips(item)?photoViewer(item):videoDetails(item)},
   art(item,photos(),wide===true),el("span",{class:"label"},title,note?el("small",{},note):null));
}
const grid = items => el("div",{class:photos()?"grid photo-grid":"grid video"},items.map(card));
const day = time => new Intl.DateTimeFormat(state.config.language,{dateStyle:"full"}).format(new Date(time*1000));
function timeGroup(time) {
 const options=timeline==="day"?{dateStyle:"full"}:timeline==="month"?{year:"numeric",month:"long"}:{year:"numeric"};
 return new Intl.DateTimeFormat(state.config.language,options).format(new Date(time*1000));
}
function group(label,body) {return el("section",{class:"group"},el("h2",{},label),body);}
function photoGroups(items) {
 const groups=new Map();
 for(const item of items) {
   const key=timeGroup(item.taken||item.mtime);
   if(!groups.has(key)) groups.set(key,[]);
   groups.get(key).push(item);
 }
 return [...groups].map(([label,entries])=>group(label,grid(entries)));
}
function albumCard(album) {
 return el("button",{type:"button",class:"tile",onclick:()=>go(album.id?"collection/"+album.id:"album/"+album.path)},
   el("div",{class:album.items.length?"art album":"art"},album.items.length?album.items.map(key=>image("/thumb/"+key)):icon("folder")),
   el("span",{class:"label"},album.path,el("small",{},album.count+" "+tr("Photos").toLocaleLowerCase())));
}
function categoryCard(item,example) {
 const src=example&&(example.backdrop||example.poster||"/art/"+example.id);
 return el("button",{type:"button",class:"tile",onclick:()=>go(item.id)},
    el("div",{class:"art"},icon("film"),src?image(src):null),el("span",{class:"label"},item.name));
}
function featuredVideo(item) {
 const facts=[item.year,item.runtime?item.runtime+" min":null,...(item.genres||[]).slice(0,3)].filter(Boolean);
 const src=item.backdrop||item.poster||"/art/"+item.id;
 return el("section",{class:"hero"},image(src,false),el("div",{class:"hero-copy"},
   el("span",{class:"hero-kicker"},tr("Featured")),
   el("h2",{},item.episodeTitle||item.title),
   facts.length?el("p",{},facts.join(" · ")):null,
   item.overview?el("p",{},item.overview):null,
   el("div",{class:"actions"},btn("Play",()=>play(item),"play","primary"),btn("Details",()=>videoDetails(item)))));
}
function photoMemories(items) {
 const groups=new Map();
 for(const item of items.filter(item=>!clips(item))){
   const date=new Date((item.taken||item.mtime)*1000);
   const key=new Intl.DateTimeFormat(state.config.language,{month:"long",year:"numeric"}).format(date);
   if(!groups.has(key))groups.set(key,item);
 }
 const entries=[...groups].slice(0,4);
 if(!entries.length)return null;
 return group(tr("Memories"),el("div",{class:"memory-grid"},entries.map(([label,item])=>
   el("button",{type:"button",class:"memory-tile",onclick:()=>photoViewer(item),title:label},
      image("/thumb/"+item.id,true),el("strong",{},label),el("small",{},tr("Open photo"))))));
}
async function libraryHome(request) {
 const categories=state.config.categories;
 if(!categories.length) {
   content.replaceChildren(empty("Add a category and select a folder containing videos.",btn("Add category",()=>categoryForm(),"plus","primary")));
   return;
 }
 const [watch,recent,allSeries]=await Promise.all([api("/api/items?view=continue"),api("/api/items?sort=recent"),api("/api/series").catch(()=>({series:[]}))]);
 if(request!==version) return;
 const cover=el("div",{class:"grid cover-grid"},categories.map(item=>categoryCard(item,recent.items.find(entry=>entry.category===item.id))));
 const featured=recent.items.find(item=>item.backdrop)||recent.items.find(item=>item.poster)||recent.items[0];
 const sections=featured?[featuredVideo(featured)]:[];
 if(watch.items.length) sections.push(group(tr("Continue watching"),el("div",{class:"grid video watch-grid"},watch.items.slice(0,8).map(item=>card(item,true)))));
 if(allSeries.series.length) sections.push(group(tr("Series"),el("div",{class:"grid video"},allSeries.series.slice(0,6).map(seriesCard))));
 sections.push(group(tr("Categories"),cover));
 if(recent.items.length) sections.push(group(tr("Recently modified"),grid(recent.items.slice(0,12))));
 content.replaceChildren(...sections);
}
function seriesCard(show) {
 const src=show.poster||show.backdrop;
 const note=[show.year,show.episodeCount+" "+tr("episodes"),show.watchedCount?show.watchedCount+" "+tr("watched"):null].filter(Boolean).join(" · ");
 return el("button",{class:"tile",type:"button",title:show.title,"aria-label":show.title,onclick:()=>go("series/"+show.id)},
   el("div",{class:"art"},icon("film"),src?image(src):null),el("span",{class:"label"},show.title,note?el("small",{},note):null));
}
async function seriesHome(request) {
 const data=await api("/api/series");
 if(request!==version) return;
 if(!data.series.length) {content.replaceChildren(empty("No series found."));return;}
 content.replaceChildren(el("div",{class:"grid video"},data.series.map(seriesCard)));
}
async function seriesDetail(seriesId,request) {
 const data=await api("/api/series/"+seriesId);
 if(request!==version) return;
 state.seriesTitle=data.title;chrome();
 const src=data.backdrop||data.poster;
 const facts=[data.year,...(data.genres||[]).slice(0,4)].filter(Boolean);
 const header=el("div",{class:"series-header"},
   src?el("img",{class:"series-backdrop",src,alt:""}):null,
   el("div",{class:"series-info"},
     el("h2",{},data.title),
     facts.length?el("div",{class:"chips"},facts.map(f=>el("span",{class:"chip"},String(f)))):null,
     data.overview?el("p",{},data.overview):null,
     el("div",{class:"detail-actions"},
       data.seasons.length&&data.seasons[0].episodes.length?btn("Play",()=>play(data.seasons[0].episodes[0]),"play","primary"):null,
       btn("Match series",()=>matchSeriesForm(data),"scan"))));
 const seasons=data.seasons.map(season=>{
   const eps=season.episodes.map(ep=>{
     const epLabel="S"+String(ep.seasonNum).padStart(2,"0")+"E"+String(ep.episodeNum).padStart(2,"0");
     const epNote=[epLabel,ep.runtime?ep.runtime+" min":null].filter(Boolean).join(" · ");
     return el("button",{class:"tile episode-tile",type:"button",onclick:()=>videoDetails(ep)},
       art(ep,false),el("span",{class:"label"},ep.episodeTitle||ep.title,el("small",{},epNote)));
   });
   return group(tr("Season")+" "+season.season+" · "+season.episodes.length+" "+tr("episodes"),el("div",{class:"grid video episode-grid"},eps));
 });
 content.replaceChildren(header,...seasons);
}
function matchSeriesForm(show) {
 const name=input(show.title,{required:"",maxlength:160}),year=input(show.year||"",{maxlength:4,inputmode:"numeric",pattern:"[0-9]{4}"});
 const matches=el("div",{class:"matches","aria-live":"polite"});
 const lookup=form([field("Title",name),field("Year",year)],async()=>{
   const data=await api("/api/series/"+show.id+"/candidates?"+params({title:name.value,year:year.value}));
   const choices=data.matches.map(candidate=>el("button",{type:"button",onclick:async event=>{
     const control=event.currentTarget;control.disabled=true;
     try {
       await api("/api/series/"+show.id+"/metadata",{tmdbId:candidate.id});
       report(tr("Series metadata updated."));go("series/"+show.id);
     }catch(error){reportError(error);}finally{control.disabled=false;}
   }},candidate.poster?el("img",{class:"match-img",src:candidate.poster,alt:""}):null,
      candidate.title+(candidate.year?" · "+candidate.year:"")));
   matches.replaceChildren(...(choices.length?choices:[el("p",{},tr("No matches found."))]));
 },"Search TMDB",[btn("Back",()=>go("series/"+show.id),"left")]);
 dialog(tr("Match series"),el("div",{class:"form-stack"},lookup,matches));
 if(state.config.tmdb) lookup.requestSubmit();
}
async function refresh(append=false) {
 const request=++version;
 chrome();
 if(!append&&shown!==state.view) {content.replaceChildren();shown=state.view;}
 if(state.view==="settings") return settings();
 if(state.view==="albums"&&!state.filter) {
   const data=await api("/api/albums");
   data.albums.filter(album=>album.id).forEach(album=>virtualAlbums.set(album.id,album.path));
   if(request===version) content.replaceChildren(data.albums.length?el("div",{class:"grid"},data.albums.map(albumCard)):empty("No items here yet."));
   return;
 }
 if(!photos()&&state.view==="home"&&!state.filter) return libraryHome(request);
 if(!photos()&&state.view==="series"&&!state.filter) return seriesHome(request);
 if(!photos()&&state.view.startsWith("series/")) return seriesDetail(state.view.slice(7),request);
 const query=params({category:category()?.id||"",folder:state.view.startsWith("album/")?state.view.slice(6):"",
   album:state.view.startsWith("collection/")?state.view.slice(11):"",search:state.filter,view:state.view,offset:append?state.next:0,sort:state.sort});
 const result=await api("/api/items?"+query);
 if(request!==version) return;
 state.items=append?[...state.items,...result.items]:result.items;state.next=result.next;
 if(!state.items.length) {
   const key=state.filter?"No matches found.":state.view==="home"?"Upload photos or connect a folder in Umbrel.":"No items here yet.";
   content.replaceChildren(empty(key,state.view==="home"&&!state.filter?btn("Upload media",uploadForm,"upload","primary"):null));
   return;
 }
 content.dataset.density=density;
 const nodes=photos()?photoGroups(state.items):[grid(state.items)];
 if(photos()&&state.view==="home"&&!state.filter){
   const memories=photoMemories(state.items);
   if(memories)nodes.unshift(memories,el("h2",{class:"all-photos-title"},tr("All photos")));
 }
 if(photos()&&state.view==="trash")nodes.unshift(el("p",{class:"hint"},tr("Trash hides items from the library and preserves the original files.")));
 content.replaceChildren(...nodes);
 if(state.next!==null) content.append(btn("Load more",()=>refresh(true).catch(reportError),null,"more"));
}
async function scan() {
 try {
   report(tr("Scanning…"));
   const status=await api("/api/scan",{});await refresh();
   report(tr(status.unavailable.length?"Some folders are unavailable.":"Scan finished."),!!status.unavailable.length);
 }catch(error){reportError(error);}
}
function field(key,control) {return el("label",{class:"field"},tr(key),control);}
function select(values,value) {
 const control=el("select",{},values.map(([key,label])=>el("option",{value:key},label)));
 control.value=value;
 return control;
}
const input = (value="",attrs={}) => el("input",{value,...attrs});
function form(body,submit,label="Save",footer=[]) {
 const save=el("button",{type:"submit",class:"primary"},tr(label));
 return el("form",{class:"form-stack",onsubmit:async event=>{
   event.preventDefault();save.disabled=true;
   try{await submit();}catch(error){reportError(error);}finally{save.disabled=false;}
 }},body,el("div",{class:"form-actions"},save,footer));
}
function dialog(title,body) {
 if(modal.open) modal.close();
 modal.className="";
 modal.replaceChildren(el("header",{class:"dialog-head"},el("h2",{},title),btn("Close",()=>modal.close(),"close")),body);
 modal.showModal();
}
async function saveSettings(body) {
 state.config=await api("/api/settings",body);await refresh();report(tr("Settings saved."));
}
function settings() {
 const language=select([["en","English"],["it","Italiano"]],state.config.language);
 const theme=select([["auto",tr("System")],["light",tr("Light")],["dark",tr("Dark")]],state.config.theme);
 const panels=[
  el("section",{class:"panel"},el("h2",{},tr("Appearance")),
    form([field("Language",language),field("Theme",theme)],()=>saveSettings({language:language.value,theme:theme.value}))),
  el("section",{class:"panel"},el("h2",{},tr("Storage")),
    el("p",{class:"hint"},tr("Choose folders in the app’s Folder access menu in Umbrel.")),
    photos()?null:el("p",{class:"hint"},tr("Assign a folder to each source in Umbrel. Then choose a source and subfolder for each category here.")))
 ];
 if(!photos()) {
   const token=input("",{type:"password",autocomplete:"off",maxlength:2048,
     placeholder:state.config.tmdb?tr("A token is already saved"):"",required:""});
   const clear=state.config.tmdb?btn("Remove token",()=>saveSettings({tmdb:""}).catch(reportError)):null;
   panels.push(el("section",{class:"panel"},el("h2",{},tr("Video metadata")),
    form(field("TMDB API read access token",token),()=>saveSettings({tmdb:token.value.trim()}),"Save",[clear]),
    el("p",{class:"hint"},tr("This product uses the TMDB API but is not endorsed or certified by TMDB.")," ",
      el("a",{href:"https://www.themoviedb.org/",target:"_blank",rel:"noreferrer noopener"},el("img",{class:"tmdb-logo",alt:"TMDB",src:"/tmdb.svg"})))));
 }
 const cacheInput=input(String(state.config.cacheLimit||0),{type:"number",min:"0",step:"100"});
 panels.push(el("section",{class:"panel"},el("h2",{},tr("Cache")),
   form([field(tr("Thumbnail cache limit (MB, 0 = unlimited)"),cacheInput)],
     ()=>saveSettings({cacheLimit:parseInt(cacheInput.value)||0})),
   el("p",{class:"hint"},tr("Thumbnails are cleaned after each scan when the limit is set."))));
 const logBox=el("div",{class:"scan-log"});
 panels.push(el("section",{class:"panel"},el("h2",{},tr("Scan log")),
   btn(tr("Show log"),async()=>{
     try{const data=await api("/api/scan/log");
       if(!data.log.length){logBox.textContent=tr("No scan history.");return;}
       logBox.replaceChildren(...data.log.slice(-10).reverse().map(entry=>
         el("p",{class:"hint"},new Date(entry.start*1000).toLocaleString()+" — "+
           entry.duration+"s, +"+entry.added+" -"+entry.removed+
           (entry.errors?" ("+entry.errors+" errors)":""))));
     }catch(error){reportError(error);}
   },"scan"),logBox));
 const profileBox=el("div",{class:"profile-list"});
 const loadProfiles=async()=>{
   try{const data=await api("/api/profiles");
     profileBox.replaceChildren(...data.profiles.map(p=>
       el("div",{class:"profile-row"},
         el("span",{class:"profile-avatar",style:"background:"+p.color},p.name[0].toUpperCase()),
         el("span",{},p.name+(p.is_child?" ("+tr("Child")+")":"")),
         p.max_rating?el("span",{class:"chip"},p.max_rating):null,
         btn(tr("Edit"),()=>profileForm(p,loadProfiles),"settings"),
         btn(tr("Remove"),async()=>{await api("/api/profiles/"+p.id,{},"DELETE");loadProfiles();},"trash"))),
       data.profiles.length?null:el("p",{class:"hint"},tr("No profiles yet.")));
   }catch(error){reportError(error);}
 };
 panels.push(el("section",{class:"panel"},el("h2",{},tr("Profiles")),
   btn(tr("Add profile"),()=>profileForm({},loadProfiles),"person"),profileBox));
 loadProfiles();
 content.replaceChildren(el("div",{class:"settings"},panels));
}
function profileForm(item={},onSave=()=>{}) {
 const name=input(item.name||"",{maxlength:40,required:""});
 const color=el("input",{type:"color",value:item.color||"#5b8def"});
 const pin=input("",{maxlength:6,inputmode:"numeric",pattern:"[0-9]{4,6}",placeholder:item.id?tr("Leave empty to keep"):"4-6 digits"});
 const maxRating=select([["",""],["G","G"],["PG","PG"],["PG-13","PG-13"],["R","R"]],item.maxRating||"");
 const isChild=el("input",{type:"checkbox"});isChild.checked=!!item.isChild||!!item.is_child;
 const fields=[field(tr("Name"),name),field(tr("Color"),color),field(tr("PIN"),pin),
   field(tr("Max rating"),maxRating),field(tr("Child profile"),isChild)];
 dialog(tr(item.id?"Edit profile":"Add profile"),form(fields,async()=>{
   const body={name:name.value.trim(),color:color.value,maxRating:maxRating.value,isChild:isChild.checked};
   if(pin.value)body.pin=pin.value;
   if(item.id)await api("/api/profiles/"+item.id,body);
   else await api("/api/profiles",body);
   modal.close();onSave();report(tr("Profile saved."));
 }));
}
function categoryForm(item={}) {
 const name=input(item.name,{maxlength:80,required:""}), path=input(item.folder,{maxlength:1024});
 const kind=select([["movie",tr("Movies")],["tv",tr("TV shows")],["personal",tr("Personal videos")]],item.kind||"movie");
 const source=select(state.config.slots.map(key=>[key,tr(key)]),item.slot||state.config.slots[0]);
 source.addEventListener("change",()=>{path.value="";});
 const values=()=>({id:item.id,name:name.value.trim(),kind:kind.value,slot:source.value,folder:path.value.trim()});
 const fields=[field("Name",name),field("Type",kind),field("Source",source),field("Folder",path),
   btn("Browse folders",()=>picker(values()).catch(reportError),"folder"),
   el("p",{class:"hint"},tr("Choose folders in the app’s Folder access menu in Umbrel."))];
 dialog(tr(item.id?"Edit category":"Add category"),form(fields,async()=>{
   const body=values();
   state.config=await api("/api/categories",body);
   modal.close();
   const selected=body.id||state.config.categories.find(entry=>entry.name===body.name&&entry.folder===body.folder&&entry.slot===body.slot)?.id;
   go(selected||"home");
 },"Save",[item.id?btn("Remove category",()=>removeCategory(item)):null]));
}
async function picker(draft) {
 const folder=draft.folder.replace(/\/$/,"");
 const open=next=>picker({...draft,folder:next}).catch(reportError);
 const data=await api("/api/folders?"+params({slot:draft.slot,path:folder}));
 dialog(tr("Browse folders"),el("div",{class:"form-stack"},
   el("p",{class:"path"},tr(draft.slot)+(folder?" / "+folder:"")),
   el("div",{class:"folder-list"},
     folder?btn("Back",()=>open(folder.includes("/")?folder.slice(0,folder.lastIndexOf("/")):""),"left"):null,
     ...data.folders.map(next=>btn(next,()=>open(folder?folder+"/"+next:next),"folder","",false))),
   btn("Use this folder",()=>categoryForm({...draft,folder}),null,"primary")));
}
function removeCategory(item) {
 dialog(tr("Remove category"),form(el("p",{},tr("Remove this category? The files will stay in their folder.")),async()=>{
   state.config=await api("/api/categories/remove",{id:item.id});modal.close();go("home");
 },"Remove category",[btn("Cancel",()=>categoryForm(item))]));
}
function uploadForm() {
 const folder=input(state.view.startsWith("album/")?state.view.slice(6):"",{maxlength:820});
 dialog(tr("Upload media"),form([field("Destination album (optional)",folder),el("p",{class:"hint"},tr("Drop photos or videos here to upload."))],()=>{
   id("files").dataset.album=folder.value.trim();id("files").click();
 },"Choose files"));
}
id("files").addEventListener("change",event=>{
 const files=[...event.target.files];event.target.value="";modal.close();
 uploadFiles(files,event.target.dataset.album||"").catch(reportError);
});
document.addEventListener("dragover",event=>{
 if(state.config&&photos()&&event.dataTransfer.types.includes("Files"))event.preventDefault();
});
document.addEventListener("drop",event=>{
 if(!state.config||!photos()||!event.dataTransfer.files.length)return;
 event.preventDefault();
 const selected=state.view.startsWith("album/")?state.view.slice(6):"";
 uploadFiles([...event.dataTransfer.files],selected).catch(reportError);
});
async function uploadFiles(files,albumForUpload){
 let count=0,lastError;
 for(const [index,file] of files.entries()) {
   report(tr("Uploading files")+" · "+(index+1)+"/"+files.length);
   try {
     const path=(albumForUpload?albumForUpload+"/":"")+file.name;
     const response=await fetch("/api/photos?"+params({path}),{method:"PUT",body:file,redirect:"error",headers:{
       "X-UConnect-Client":"1","X-UConnect-Workspace":state.config.workspace
     }});
     if(!response.ok) throw new Error((await response.json()).error);
     count++;
   }catch(error){lastError=error;}
 }
 await refresh().catch(reportError);
 report(tr("Uploaded files")+" · "+count+(lastError?" · "+tr(en[lastError.message]?lastError.message:"Operation failed."):""),!!lastError);
}
const bytes = size => new Intl.NumberFormat(state.config.language,{maximumFractionDigits:1}).format(size/1024/1024)+" MiB";
const asset = item => "/media/"+item.id;
function download(item) {
 return el("a",{class:"button",href:asset(item)+"?download=1",download:""},icon("download"),tr("Download original"));
}
function favorite(item,render) {
 return btn(item.favorite?"Remove from favorites":"Add to favorites",async()=>{
   try {
     Object.assign(item,await api("/api/items/"+item.id,{favorite:!item.favorite}));
     render(item);
     if(state.view==="favorites"&&!item.favorite) modal.addEventListener("close",()=>refresh().catch(reportError),{once:true});
   }catch(error){reportError(error);}
 },"star");
}
function newAlbum(){
 const name=input("",{required:"",maxlength:80});
 dialog(tr("New album"),form(field("Name",name),async()=>{
   const saved=await api("/api/albums",{name:name.value});
   virtualAlbums.set(saved.id,saved.path);modal.close();go("collection/"+saved.id);
 },"Create"));
}
async function albumPicker(item){
 const data=await api("/api/albums");
 const albums=data.albums.filter(album=>album.id);
 if(!albums.length){
   const name=input("",{required:"",maxlength:80});
   dialog(tr("New album"),form(field("Name",name),async()=>{
     const album=await api("/api/albums",{name:name.value});
     await api("/api/albums/items",{album:album.id,item:item.id});
     photoViewer(item);report(tr("Added to album."));
   },"Create"));
   return;
 }
 const list=select(albums.map(album=>[album.id,album.path]),albums[0].id);
 dialog(tr("Add to album"),form(field("Choose album",list),async()=>{
   await api("/api/albums/items",{album:list.value,item:item.id});
   photoViewer(item);report(tr("Added to album."));
 },"Save",[btn("Back",()=>photoViewer(item),"left")]));
}
function trash(item) {
 return btn(item.trashed?"Restore":"Move to trash",async()=>{
   try {
     await api("/api/items/"+item.id,{trashed:!item.trashed});
     modal.close();await refresh();
   }catch(error){reportError(error);}
 },"folder");
}
function fullscreen(page) {
 if(modal.open&&!modal.classList.contains("viewer")) modal.close();
 modal.className="viewer";modal.replaceChildren(page);
 if(!modal.open) modal.showModal();
}
function photoViewer(item) {
 const list=state.items.filter(value=>!clips(value));
 const index=list.findIndex(entry=>entry.id===item.id),before=list[index-1],after=list[index+1];
 const photo=image(asset(item),false,item.title);
 photo.dataset.keep="true";photo.className="asset";
 let startX;
 photo.addEventListener("pointerdown",event=>{startX=event.clientX;});
 photo.addEventListener("pointerup",event=>{
   if(event.pointerType==="touch"&&Math.abs(event.clientX-startX)>60) {
     const next=event.clientX>startX?before:after;if(next)photoViewer(next);
   }
   startX=undefined;
 });
 const close=btn("Close",()=>modal.close(),"close");
 const dimensions=item.width&&item.height?item.width+" × "+item.height:null;
 const meta=[day(item.taken||item.mtime),dimensions,[item.make,item.camera].filter(Boolean).join(" "),bytes(item.size)].filter(Boolean);
 fullscreen(el("div",{class:"viewer-stage",onkeydown:event=>{
   if(event.key==="ArrowLeft"&&before) photoViewer(before);
   if(event.key==="ArrowRight"&&after) photoViewer(after);
 }},el("div",{class:"viewer-head"},close,el("h2",{},item.title),favorite(item,photoViewer),btn("Add to album",()=>albumPicker(item).catch(reportError),"plus"),
   state.view.startsWith("collection/")?btn("Remove from album",async()=>{
     try{await api("/api/albums/items",{album:state.view.slice(11),item:item.id,remove:true});modal.close();await refresh();}
     catch(error){reportError(error);}
   },"folder"):null,trash(item),download(item)),photo,
 el("div",{class:"viewer-foot"},el("span",{},meta.join(" · ")),el("div",{class:"toolbar"},
   item.motionId?btn("Play motion",()=>play({...item,id:item.motionId,returnPhoto:item}),"play"):null,
   before?btn("Previous",()=>photoViewer(before),"left"):null,after?btn("Next",()=>photoViewer(after),"right"):null))));
 close.focus();
}
async function play(item) {
 const video=el("video",{class:"asset",controls:"",autoplay:"",playsinline:"",
  onloadedmetadata:()=>{if(!hlsPlayer&&item.position>0&&item.position<video.duration*.95)video.currentTime=item.position;},
  onerror:()=>{if(!hlsPlayer)report(tr("The browser cannot play this format."),true);}});
 let hlsPlayer=null,streamId=null;
 const ext=(item.path||"").split(".").pop().toLowerCase();
 if(["mp4","m4v","webm"].includes(ext)){video.src=asset(item);}
 else{
   try{
     const info=await api("/api/items/"+item.id+"/stream",{startTime:item.position||0});
     streamId=item.id;
     if(typeof Hls!=="undefined"&&Hls.isSupported()){
       hlsPlayer=new Hls({maxBufferLength:30});
       hlsPlayer.loadSource(info.hlsUrl);
       hlsPlayer.attachMedia(video);
       hlsPlayer.on(Hls.Events.MANIFEST_PARSED,()=>video.play());
       hlsPlayer.on(Hls.Events.ERROR,(_,data)=>{if(data.fatal)report(tr("Streaming error."),true);});
     }else if(video.canPlayType("application/vnd.apple.mpegurl")){
       video.src=info.hlsUrl;
     }else{video.src=asset(item);}
   }catch(error){video.src=asset(item);}
 }
 api("/api/items/"+item.id+"/subtitles").then(data=>{
   (data.subtitles||[]).forEach((sub,i)=>{
     const track=el("track",{kind:"subtitles",label:sub.label,srclang:sub.lang,
       src:"/sub/"+item.id+"/"+sub.file});
     if(i===0)track.default=true;
     video.appendChild(track);
   });
 }).catch(()=>{});
 let last=0;
 const remember=force=>{
   if(photos()||!Number.isFinite(video.duration)||!video.currentTime||(!force&&Math.abs(last-video.currentTime)<8))return;
   last=video.currentTime;
   api("/api/items/"+item.id,{position:Math.min(video.currentTime,video.duration),duration:video.duration})
    .then(data=>Object.assign(item,data)).catch(()=>{});
 };
 video.addEventListener("timeupdate",()=>remember(false));
 video.addEventListener("pause",()=>remember(true));
 video.addEventListener("ended",()=>remember(true));
 const cleanup=()=>{
   remember(true);if(hlsPlayer){hlsPlayer.destroy();hlsPlayer=null;}
   video.pause();video.removeAttribute("src");video.load();
   if(streamId)api("/api/items/"+streamId+"/stream-stop",{}).catch(()=>{});
 };
 const back=()=>{cleanup();modal.removeEventListener("close",cleanup);if(item.returnPhoto)photoViewer(item.returnPhoto);else videoDetails(item);};
 fullscreen(el("div",{class:"viewer-stage"},el("div",{class:"viewer-head"},btn("Back",back,"left"),
   el("h2",{},item.title),download(item)),video,el("div",{class:"viewer-foot"})));
 modal.addEventListener("close",cleanup,{once:true});
}
function videoDetails(item) {
 const collection=state.config.categories.find(value=>value.id===item.category),clip=clips(item);
 const facts=[item.year,item.runtime?item.runtime+" min":null,item.rating?tr("Rating")+" "+Number(item.rating).toFixed(1):null,
   ...(item.genres||[])].filter(Boolean);
 const poster=art(item,false);poster.classList.add("poster");
 const actions=el("div",{class:"detail-actions"},btn(item.position>5&&item.position<item.duration*.95?"Continue watching":"Play",()=>play(item),"play","primary"),
   favorite(item,videoDetails),clip?trash(item):null,download(item),!clip&&collection?.kind!=="personal"?btn("Match metadata",()=>matchForm(item),"scan"):null);
 const summary=el("div",{class:"summary"},item.episodeTitle?el("h3",{},[item.episode,item.episodeTitle].filter(Boolean).join(" · ")):null,
   el("div",{class:"chips"},facts.map(fact=>el("span",{class:"chip"},String(fact)))),actions,el("p",{},item.overview||tr("No description yet.")),
   item.director?el("p",{class:"metadata"},tr("Director")+" · "+item.director):null,
   el("p",{class:"path"},item.path+" · "+bytes(item.size)),
   item.seriesId?el("button",{type:"button",class:"chip",onclick:()=>{modal.close();go("series/"+item.seriesId);}},tr("Series")):null);
 const infoBox=el("div",{class:"media-info","aria-live":"polite"});
 const infoBtn=btn("Media info",async()=>{
   try{
     const data=await api("/api/items/"+item.id+"/info");
     if(!data.streams||!data.streams.length){infoBox.textContent=tr("No description yet.");return;}
     const lines=[];
     if(data.container)lines.push(data.container);
     if(data.bitrate)lines.push(Math.round(data.bitrate/1000)+" kbps");
     for(const s of data.streams){
       if(s.type==="video")lines.push("Video: "+s.codec+" "+s.width+"×"+s.height+(s.fps?" @ "+s.fps+" fps":""));
       if(s.type==="audio")lines.push("Audio: "+s.codec+(s.language?" ("+s.language+")":"")+" "+s.channels+"ch");
       if(s.type==="subtitle")lines.push("Sub: "+(s.language||s.codec));
     }
     infoBox.replaceChildren(...lines.map(l=>el("p",{class:"hint"},l)));
   }catch(error){reportError(error);}
 },"scan");
 const cast=item.cast?.length?el("section",{},el("h2",{},tr("Cast")),
   el("div",{class:"cast"},item.cast.map(person=>el("article",{},el("div",{class:"art"},icon("person"),
     person.picture?image(person.picture):null),el("b",{},person.name),el("span",{},person.role||""))))):null;
 dialog(item.title,el("div",{class:"video-detail"},item.backdrop?el("img",{class:"backdrop",src:item.backdrop,alt:""}):null,
   el("div",{class:"overview"},poster,summary,el("div",{class:"info-section"},infoBtn,infoBox)),cast));
}
function matchForm(item) {
 const name=input(item.title,{required:"",maxlength:160}),year=input(item.year||"",{maxlength:4,inputmode:"numeric",pattern:"[0-9]{4}"});
 const matches=el("div",{class:"matches","aria-live":"polite"});
 const lookup=form([field("Title",name),field("Year",year)],async()=>{
   const data=await api("/api/items/"+item.id+"/candidates?"+params({title:name.value,year:year.value}));
   const choices=data.matches.map(candidate=>el("button",{type:"button",onclick:async event=>{
     const control=event.currentTarget;control.disabled=true;
     try {
       Object.assign(item,await api("/api/items/"+item.id+"/metadata",{tmdbId:candidate.id}));
       videoDetails(item);report(tr("Metadata updated."));
     }catch(error){reportError(error);}finally{control.disabled=false;}
   }},candidate.poster?el("img",{class:"match-img",src:candidate.poster,alt:""}):null,
      candidate.title+(candidate.year?" · "+candidate.year:"")));
   matches.replaceChildren(...(choices.length?choices:[el("p",{},tr("No matches found."))]));
 },"Search TMDB",[btn("Back",()=>videoDetails(item),"left")]);
 dialog(tr("Match metadata"),el("div",{class:"form-stack"},lookup,matches));
 if(state.config.tmdb) lookup.requestSubmit();
}
async function matchCategory() {
 const selected=category();
 if(!selected)return;
 if(!state.config.tmdb)return report(tr("missing_token"),true);
 report(tr("Matching titles…"));
 try {
   const result=await api("/api/categories/match",{id:selected.id});
   const check=async()=>{
     const task=await api("/api/categories/match?id="+encodeURIComponent(result.id));
     if(task.running)setTimeout(()=>check().catch(reportError),2200);
     else{await refresh();report(tr("Matched videos")+" · "+task.matched+"/"+task.total,task.error);}
   };
   await check();
 }catch(error){reportError(error);}
}
search.addEventListener("input",()=>{
 clearTimeout(queryTimer);
 queryTimer=setTimeout(()=>{state.filter=search.value.trim();go(state.view==="settings"?"home":state.view,true);},250);
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",()=>{if(state.config)chrome();});
api("/api/config").then(config=>{state.config=config;return refresh();}).catch(reportError);
