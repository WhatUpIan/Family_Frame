const $ = id => document.getElementById(id);
const storeTerms='2026-12';
let pairOffer=null;
const blockNotice='Block this guest on this Business frame? This discards their pending photos, moves their published photos to Removed photos and prevents new submissions from this number. Contact support to undo the block.';
function resetStorePair(){
  pairOffer=null;
  $('storePair').hidden=$('pairOnTV').hidden=$('pairCancel').hidden=$('pairSharing').hidden=true;
  $('pairRules').textContent='';
  $('connectTV').textContent='Connect TV';
  $('storePairAgree').checked=$('storePairAgree').required=false;
}
function showStoreChoices(on){
  $('storeChoices').hidden=$('storeText').hidden=!on;
  if(!on)$('storeShare').checked=false;
}
let loginMode='family', profile={}, admin = false, mine = false, operator = false;
let pendingHome=null, pendingRequest=null, requestId=crypto.randomUUID(), inviteText='';
let activation=/^#invite=([A-Za-z0-9_-]{43})$/.exec(location.hash);
if(activation)history.replaceState(null,'',location.pathname);
const scanned = /^#pair=([0-9]{8})$/.exec(location.hash);
const sharingLink=location.hash==='#sharing';
let revealSharing=sharingLink;
if(sharingLink){
  $('greeting').textContent='Family TV sharing';
  $('welcome').textContent='Sign in to choose photos already in your family gallery. You can review them before or after pairing a TV.';
}
if (scanned) {
  $('digits').value = scanned[1];
  $('welcome').textContent = 'Sign in with your password or invitation first. We saved the 8-digit TV code for the next step.';
  history.replaceState(null,'',location.pathname);
}
const choices = {
  layout:['Smart fit','Whole photo','Fill and crop','Pair portraits'],
  frame:['Edge to edge','Gallery white','Natural oak','Black walnut','Classic gold','Instant print','Holiday'],
  surround:['Soft blur','Warm linen','Black'],
  caption:['Fade after 4s','Always on','Off'],
  duration:['10 seconds','15 seconds','30 seconds','60 seconds']
};
for (const [key,values] of Object.entries(choices)) {
  const label=node('label', key[0].toUpperCase()+key.slice(1));
  const select=node('select');
  select.id=key;
  values.forEach((text,i)=>select.add(new Option(text,i)));
  label.append(select);
  $('selects').append(label);
}
function error(e) {
  $('error').textContent = e.message;
  $('error').hidden = false;
  window.scrollTo(0, 0);
}
function action(fn) {
  return async event => {
    event.preventDefault();
    $('error').hidden = true;
    const button = event.submitter || event.currentTarget;
    if(button.disabled)return;
    button.disabled = true;
    try { await fn(); } catch(e) { error(e); } finally { button.disabled = false; }
  };
}
// End a stalled support request without retrying a write that may already have committed.
async function adminRequest(path, method, data) {
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),20000);
  try { return await api(path,method,data,false,undefined,controller.signal); }
  finally { clearTimeout(timer); }
}
async function api(path, method='GET', data, binary=false, sharing, signal) {
  const file=data instanceof Blob;
  const headers={'X-Frame':'portal','Content-Type':file?'application/octet-stream':'application/json'};
  if(profile.context) headers['X-Frame-Context']=profile.context;
  if(frameMode) headers['X-Frame-Mode']=frameMode;
  if(path==='/pair/approve')headers['X-Framelee-Pair']='family';
  if(sharing && method==='POST' && path.startsWith('/library/upload?')){
    headers['X-Framelee-Family']=sharing.version;
    headers['X-Framelee-Family-Context']=sharing.context;
    headers['X-Framelee-Permission']='true';
  }
  const contribution = (method==='POST' && /^\/business\/(promotions|review\/[0-9a-f]{48})(\?|$)/.test(path))
    || (method==='PUT' && path==='/business/logo');
  if(frameMode==='business' && contribution && !$('storeChoices').hidden && $('storeShare').checked)headers['X-Framelee-Terms']=storeTerms;
  const result = await fetch("."+path, {method,headers,signal,body:file?data:JSON.stringify(data)});
  if(!result.ok) {
    const detail = (await result.json().catch(()=>({}))).detail;
    if(profile.context && result.status===401)closePortal();
    const changed=result.status===409 && headers['X-Frame-Mode']===frameMode &&
      (detail==='Gallery mode changed. Refresh to continue.' ||
       (frameMode==='business' && detail==='This frame is in Personal mode. Refresh to see the current gallery.'));
    if(profile.context && (result.status===412 || changed))holdPortal();
    const problem=new Error(result.status===401 ? 'Check your sign-in details. If your session expired, reload to sign in.' :
      result.status===422 ? 'Check your entries and try again.' : typeof detail==='string' ? detail : 'Request failed. Try again.');
    problem.status=result.status;
    problem.detail=detail;
    throw problem;
  }
  return binary ? result.blob() : result.json();
}
function node(tag, text, cls) {
  const el=document.createElement(tag);
  if(text!=null) el.textContent=text;
  if(cls) el.className=cls;
  return el;
}
function button(text,fn) {
  const el=node('button',text,'plain');
  el.onclick=action(fn);
  return el;
}
function invite(data,contact='') {
  $('inviteContact').hidden=!contact;
  $('inviteContact').textContent=contact;
  $('messages').hidden=!data.message;
  $('messages').removeAttribute('href');
  $('inviteTitle').textContent=data.number?'Frame photo number · '+data.number:'New family invitation';
  $('instructions').textContent='Share the invitation privately. It stops working once they create an email login.';
  inviteText=data.message || 'Join Framelee at '+document.querySelector('link[rel="canonical"]').href+' and enter this private invitation in the family password field: '+data.code;
  if(data.state==='Link ready'){
    $('messages').hidden=true;
    $('instructions').textContent='Copy this single-use link and share it privately with the intended owner. It expires in 48 hours. No text or email was sent.';
  }else if(data.message){
    $('messages').href=messagesDraft(data.cell,data.message);
    const help=data.state==='Draft ready'?'Open Messages on your phone, check the recipient and tap Send. If the draft is blank, copy and paste the invitation.':
      data.state==='Accepted by Telnyx'?'Telnyx accepted the SMS. Refresh status for delivery updates.':
      'The family was saved. Check Telnyx before sending another copy.';
    $('instructions').textContent=data.state+' · '+data.cell+'. '+help;
    $('messages').hidden=data.state==='Accepted by Telnyx';
  }
  $('newcode').textContent=data.message||data.code;
  $('invite').hidden=false;
  window.scrollTo(0,0);
  $('copy').focus({preventScroll:true});
}
let section=scanned?'televisions':sharingLink?'sharing':'gallery';
const tabs={gallery:'photosTab',people:'peopleTab',review:'reviewTab',televisions:'tvTab',studio:'studioTab',sharing:'sharingTab'};
const studio=frameStudio();
const library=frameLibrary();
const family=frameSharing();
const security=frameSecurity();
const access=frameAccess();
const operations=frameOperations();
const inbox=frameInbox();
const displays=frameDisplays();
const removed=removedPhotos();
const senders=frameSenders();
const plans=typeof framePlans==='function'?framePlans():null;
const desk=typeof frameAdminDesk==='function' && $('admDesk')?frameAdminDesk():null;
// The dashboard works as a home-screen shortcut without a service worker.
// Photo and account responses must always go back through the signed-in app.
let installPrompt=null;
let installed=window.matchMedia('(display-mode: standalone)').matches || navigator.standalone===true;
window.addEventListener('beforeinstallprompt',event=>{
  if(typeof event.prompt!=='function')return;
  event.preventDefault();
  installPrompt=event;
  $('installNow').hidden=false;
});
window.addEventListener('appinstalled',()=>{
  installed=true;
  installPrompt=null;
  $('phoneShortcut').hidden=$('installNow').hidden=true;
  $('installStatus').textContent='Framelee is installed.';
});
$('phoneShortcut').onclick=()=>{
  $('installStatus').textContent='';
  $('installGuide').showModal();
  if(!$('phoneQR').hidden && !$('phoneQRImage').src)$('phoneQRImage').src='./phone-qr.png';
};
$('closeInstall').onclick=()=>$('installGuide').close();
$('installNow').onclick=async()=>{
  const current=installPrompt;
  if(!current)return;
  installPrompt=null;
  $('installNow').hidden=true;
  try{
    await current.prompt();
    const result=await current.userChoice;
    if(!installed && result?.outcome==='accepted')$('installStatus').textContent='Your browser is installing Framelee.';
  }catch{
    $('installStatus').textContent='Use the browser menu to save the dashboard.';
  }
};
let frameKey='', frameMode='', refreshRun=0, refreshing=false, galleryMark='', checking=false;
function photoReceipts(a){
  const box=$('smsOptions');
  if(!box)return; // A dashboard loaded before the upgrade can keep using this script.
  box.hidden=a?.role!=='owner';
  box.open=false;
  const available=!box.hidden && a.receipts_available===true && /^\+1[2-9][0-9]{9}$/.test(a.number);
  const choose=$('smsChoice');
  choose.disabled=!available;
  choose.checked=false;
  $('smsAvailability').textContent=available?' · Optional':' · Currently off';
  $('smsInstructions').textContent=available
    ?'Use your own phone to confirm. Saving a login or checking this box alone won’t subscribe you.'
    :'Enrollment is paused. You can keep sending photos. You won’t be signed up automatically.';
  choose.onchange=()=>{
    const confirm=available && choose.checked;
    $('smsDraft').hidden=!confirm;
    $('smsDestination').textContent=confirm?a.number:'';
    if(confirm)$('smsOpen').href='sms:'+a.number+'?body=FRAMELEE%20UPDATES';
    else $('smsOpen').removeAttribute('href');
  };
  choose.onchange();
}
function clearFrame(){
  photoReceipts(null);
  desk?.reset();
  plans?.reset();
  family.reset();
  resetStorePair();
  showStoreChoices(false);
  ++refreshRun;
  $('phoneShortcut').hidden=true;
  galleryMark='';
  clearInvite();
  clearRecovery();
  senders.setup(null);
  removed.clear();
  access.discard();
  security.reset();
  operations.reset();
  inbox.reset();
  for (const el of document.querySelectorAll('dialog[open]')) el.close();
  library.reset();
  studio.clear();
  displays.reset();
  clearPhotos();
}
function showSection(next){
  const requested=next==='sharing';
  const available=!admin && frameMode==='personal';
  const business=!admin && frameMode==='business';
  $('sharingTab').hidden=$('familyText').hidden=!available;
  $('sharingUnavailable').hidden=!requested || available;
  $('businessSharingHelp').hidden=!business;
  $('personalSharingHelp').hidden=business;
  if(requested && !available)next='gallery';
  if(section!==next){
    resetStorePair();
    $('pairStatus').textContent='';
  }
  section=next;
  for(const [id,tab] of Object.entries(tabs)){
    $(id).hidden=admin ? id!=='people' : id!==section;
    $(tab).setAttribute('aria-pressed',id===section);
  }
  if(!admin && next==='televisions')displays.check();
  family.show(available?next:'');
  if(!requested && location.hash==='#sharing')history.replaceState(null,'',location.pathname);
}
function focusSharing(){
  const target=$('sharing').hidden?$('sharingUnavailable'):$('sharing');
  if(target.hidden || !$('backup').hidden)return;
  revealSharing=false;
  target.scrollIntoView({block:'start'});
}
for(const [id,tab] of Object.entries(tabs)) $(tab).onclick=()=>{
  showSection(id);
  if(id==='sharing')history.replaceState(null,'','#sharing');
};
$('businessReview').onclick=()=>{
  showSection('review');
  $('reviewTab').focus();
};
$('frameSettings').onclick=()=>{
  showSection('televisions');
  $('tvTab').focus();
};
$('enrollJump').onclick=()=>{
  if(!admin || $('add').hidden)return;
  desk?.enroll();
  $('add').scrollIntoView({block:'start'});
  ($('name').disabled?$('recipient'):$('name')).focus({preventScroll:true});
};
$('addPhotos').onclick=()=>{
  $('copyStatus').textContent='';
  $('sendPhoto').showModal();
  if(frameMode==='personal')family.uploadChoices();
};
$('sendPhoto').addEventListener('close',()=>family.clearUpload());
$('closeSend').onclick=()=>$('sendPhoto').close();
$('copyNumber').onclick=async()=>{
  try {
    await navigator.clipboard.writeText($('photoNumber').textContent);
    $('copyStatus').textContent='Number copied.';
  } catch {
    $('copyStatus').textContent='Select the number above to copy it manually.';
  }
};

let pictures=[], selected=0;
const observer=new IntersectionObserver(entries=>{
  for(const entry of entries) if(entry.isIntersecting) loadPicture(entry.target);
},{rootMargin:'320px 0px'});
function clearPhotos(){
  library.select(null);
  observer.disconnect();
  $('featured').removeAttribute('src');
  $('surroundPhoto').removeAttribute('src');
  for(const {img} of pictures) if(img.src) URL.revokeObjectURL(img.src);
  pictures=[];
  $('photos').replaceChildren();
  $('preview').hidden=true;
}
// The preview and thumbnail share a single authenticated download and object URL.
async function loadPicture(img){
  observer.unobserve(img);
  if(library.thumbnail?.(img))return;
  if(img.src || img.dataset.loading || !img.isConnected)return;
  img.dataset.loading='true';
  try {
    const blob=await api((operator?'/archive/':'/image/')+img.dataset.id,'GET',undefined,true);
    if(img.isConnected) img.src=URL.createObjectURL(blob);
  }catch{
    img.classList.add('unavailable');
    img.alt='Photo unavailable. Refresh to try again.';
  }finally{
    delete img.dataset.loading;
    if(pictures[selected]?.img===img) displayImage(img);
  }
}
function displayImage(img){
  studio.previewPhoto(img);
  $('featured').alt=img.alt;
  for(const preview of [$('featured'),$('surroundPhoto')]){
    if(img.src) preview.src=img.src;
    else preview.removeAttribute('src');
  }
}
function selectPhoto(index){
  if(!pictures.length)return;
  pictures[selected]?.thumb.setAttribute('aria-pressed','false');
  selected=(index+pictures.length)%pictures.length;
  const {img,thumb,pic}=pictures[selected];
  thumb.setAttribute('aria-pressed','true');
  $('sender').textContent=(selected===0?'Latest photo':'Photo '+(selected+1))+' · '+pic.sender;
  $('photoCaption').textContent=pic.caption;
  library.select(pic);
  displayImage(img);
  loadPicture(img);
}
$('previousPhoto').onclick=()=>selectPhoto(selected-1);
$('nextPhoto').onclick=()=>selectPhoto(selected+1);
$('removePhoto').onclick=action(async()=>{
  if(confirm('Move this photo to Removed photos? You can restore it later.')){
    await api('/image/'+pictures[selected].pic.id,'DELETE');
    await refresh();
  }
});
async function photos(keep='',run=refreshRun,source=null){
  const data=source || await api(operator?'/archive':'/feed');
  if(run!==refreshRun || admin)return;
  const photos=library.filter(data.photos);
  clearPhotos();
  $('empty').hidden=photos.length>0;
  $('preview').hidden=!photos.length;
  $('previousPhoto').hidden=$('nextPhoto').hidden=photos.length<2;
  for(const [i,pic] of photos.entries()){
    const thumb=node('button',null,'thumbnail');
    const img=node('img');
    img.alt=pic.caption || 'Photo from '+pic.sender;
    img.dataset.id=pic.id;
    thumb.setAttribute('aria-label','View photo '+(i+1)+' from '+pic.sender+(pic.caption?' · '+pic.caption:''));
    thumb.setAttribute('aria-pressed','false');
    thumb.onclick=()=>{
      selectPhoto(i);
      $('preview').focus({preventScroll:true});
      $('preview').scrollIntoView({block:'nearest'});
    };
    thumb.append(img);
    pictures.push({pic,img,thumb});
    $('photos').append(thumb);
    observer.observe(img);
  }
  if(photos.length)selectPhoto(Math.max(0,photos.findIndex(p=>p.id===keep)));
}
async function refresh(keep=''){
  const run=++refreshRun;
  refreshing=true;
  try{await renderPortal(run,keep);}
  finally{if(run===refreshRun)refreshing=false;}
}
async function renderPortal(run,keep){
  let a=await api(mine?'/account?mine=true':'/account');
  if(run!==refreshRun)return;
  if(a.role==='admin' && a.original) {
    operator=true;
    if((scanned || sharingLink) && !frameKey && a.homes.some(h=>h.id==='original' && h.status!=='unavailable')){
      mine=true;
      a=await api('/account?mine=true');
    }
  }
  if(run!==refreshRun)return;
  const nextKey=[a.role,a.number,a.mode].join('/');
  if(nextKey!==frameKey){
    desk?.reset();
    access.discard();
    family.reset();
    plans?.reset();
    resetStorePair();
    showStoreChoices(false);
  }
  showStoreChoices(a.role==='owner' && a.mode==='business' && a.store_screens);
  if(frameKey && nextKey!==frameKey){
    removed.clear();
    operations.reset();
    inbox.reset();
    library.reset();
    studio.clear();
    displays.reset();
    clearPhotos();
    galleryMark='';
  }
  frameKey=nextKey;
  frameMode=a.mode;
  admin=a.role==='admin';
  pendingHome=null;
  pendingRequest=null;
  $('delivery').disabled=false;
  $('requestEnrollment').hidden=true;
  $('requestEnrollment').textContent='';
  senders.setup(a);
  photoReceipts(a);
  $('reloadHomes').hidden=a.mode==='business';
  $('reloadHomes').textContent=admin?'Refresh status':'Refresh list';
  $('cancelInvite').hidden=true;
  $('contact').hidden=$('contact').disabled=!admin;
  $('name').disabled=false;
  if(admin){
    $('autoText').disabled=!a.sms;
    $('delivery').value='messages';
    $('consent').checked=false;
  }else clearInvite();
  const business=a.mode==='business';
  const mark=admin?null:await api('/changes');
  if(run!==refreshRun)return;
  await studio.setup(a);
  if(run!==refreshRun)return;
  await library.setup(a);
  if(run!==refreshRun)return;
  setupFlow(a);
  security.setup(profile);
  $('adminPanels').hidden=!admin;
  $('enrollJump').hidden=!admin || a.homes.length>=a.limit;
  desk?.setup(a);
  if(admin){inbox.setup(a);operations.setup(a);}
  else{operations.reset();inbox.reset();}
  if(run!==refreshRun)return;
  $('switcher').hidden=!operator;
  $('mine').setAttribute('aria-pressed',!admin);
  $('organize').setAttribute('aria-pressed',admin);
  $('sections').hidden=$('addPhotos').hidden=admin;
  showSection(section);
  $('connect').hidden=$('stylePanel').hidden=admin;
  $('pairHeading').textContent=admin?'':'Connect a TV to '+a.name;
  const summary=admin?a.homes:[a];
  const unavailable=admin?summary.filter(h=>h.status==='unavailable'):[];
  const complete=!unavailable.length;
  if(admin)$('mine').disabled=unavailable.some(h=>h.id==='original');
  const total=k=>summary.reduce((v,h)=>v+(h[k]||0),0);
  $('adminStats').hidden=!admin;
  if(admin) $('adminStats').append($('metrics'));
  else $('frameSettings').before($('metrics'));
  $('metrics').replaceChildren();
  for(const [amount,label] of [
    [complete?total('photos'):'Unknown',admin?'Photos in active modes':'Photos in this mode'],
    [complete?(total('size')/1048576).toFixed(1)+' MB':'Unknown','Gallery size'],
    [admin?total('paired'):a.devices.length,'Paired TVs'],
    [complete?total('queued')+total('pending'):'Unknown','Pending items']
  ]){
    const box=node('div');
    box.append(node('strong',amount),node('span',label));
    $('metrics').append(box);
  }
  if(!admin) await household(a,run);
  if(run!==refreshRun)return;
  $('login').hidden=true;
  $('portal').hidden=$('exit').hidden=false;
  plans?.setup(a);
  $('phoneShortcut').hidden=installed;
  $('title').textContent=admin?'Frame overview':a.name;
  $('familyName').textContent=!admin && !business?a.name+' · Personal':'';
  const businessCount=admin?a.homes.filter(h=>h.mode==='business').length:0;
  const personalCount=admin?a.homes.filter(h=>h.mode==='personal').length:0;
  $('summary').textContent=admin?a.homes.length+' of '+a.limit+' frames enrolled · '+personalCount+' Personal · '+businessCount+' Business'+
    (complete?'':' · '+unavailable.length+' unavailable'):
    (business?'Business':'Personal')+' · Text photos to '+a.number;
  $('listtitle').textContent=admin?'Families & businesses':'Approved senders';
  $('action').textContent=admin?'Enroll a frame':'Add a sender';
  $('namelabel').textContent=admin?'Family or business name':'Display name';
  $('phonelabel').textContent=admin?'Dedicated pilot MMS number':'Mobile number';
  $('note').textContent=admin?'Assign a new Telnyx number on the pilot profile. Leave your original number on its existing profile.':'They can text photos to the frame. Only the owner can open the dashboard. You can share instructions after saving.';
  $('submit').textContent=admin?'Enroll family':'Save sender';
  $('add').hidden=admin && a.homes.length>=a.limit;
  $('full').hidden=!$('add').hidden;
  $('note').hidden=$('add').hidden;
  if(admin) $('ready').textContent=complete?
    a.homes.filter(h=>(h.approved || h.mode==='business') && (h.issued||h.paired)).length+' of '+a.homes.length+' frames can receive photos and have TV access.':
    'Readiness is unknown for '+countLabel(unavailable.length,'frame')+'. Check Service health before testing.';
  $('tv').hidden=admin;
  if(admin) clearPhotos();
  if(admin){ changeSource(); deliveryMode(); }
  $('list').replaceChildren();
  for(const entry of admin?a.homes:business?[]:a.senders){
    const row=node('div',null,'row'), info=node('div');
    if(admin)row.dataset.home=entry.id;
    info.append(node('b',entry.name),node('span',entry.number));
    if(admin && entry.status==='unavailable'){
      info.append(node('small','Gallery unavailable'),node('span','Check Service health, then choose Refresh status.'));
      row.append(info);
      $('list').append(row);
      continue;
    }
    if(admin) info.append(node('span',[entry.mode==='business'?'Business · '+entry.pending+' to review':'Personal · '+countLabel(entry.approved,'sender'),countLabel(entry.paired,'paired TV'),countLabel(entry.photos,'photo')].join(' · ')),
      node('span',(entry.size/1048576).toFixed(1)+' MB · '+entry.queued+' pending'+(entry.issued?' · Legacy access':'' )));
    if(entry.invitation){
      const meta=entry.invitation;
      info.append(node('span',meta.state+(meta.cell?' · '+meta.cell:''),'inviteState'));
      if(meta.state!=='Active'){
        const prepare=button(meta.name?'Reissue invitation':'Prepare invitation',async()=>{
          if(entry.held)throw new Error('Restore owner sign-in before preparing a new invitation.');
          clearInvite();
          pendingRequest=null;
          $('requestEnrollment').hidden=true;
          $('delivery').disabled=false;
          pendingHome=entry;
          $('enrollMode').hidden=true;
          $('newMode').value=entry.mode;
          studio.contactHint();
          $('action').textContent='Invite '+entry.name;
          $('name').value=entry.name;
          $('name').disabled=true;
          $('phoneRow').hidden=$('phone').disabled=$('assignment').hidden=true;
          $('recipient').value=meta.name||'';
          $('cell').value=meta.cell||'';
          $('delivery').value=meta.name && !meta.cell?'link':'messages';
          $('consent').checked=false;
          $('add').hidden=$('cancelInvite').hidden=false;
          $('full').hidden=$('note').hidden=true;
          deliveryMode();
          $('add').scrollIntoView({block:'start'});
          $('recipient').focus();
        });
        prepare.dataset.invite=entry.id;
        info.append(prepare);
      }
    }
    row.append(info);
    if(entry.id==='original') row.append(button('Family code',async()=>{
      if(confirm('Issue a new family-only login? This resets the family-only password and signs out those users. Your administrator password and connected TVs will stay the same.')) invite(await api('/family-code','POST'));
    }));
    else if(admin){
      const manage=button('Manage access',()=>access.open(entry));
      manage.setAttribute('aria-haspopup','dialog');
      manage.setAttribute('aria-label','Manage access for '+entry.name);
      row.append(manage);
    }else row.append(senders.manage(entry));
    $('list').append(row);
  }
  if(!$('list').children.length) $('list').textContent=admin?'Add your first pilot household.':'Add the people who can send photos.';
  if(!admin)await photos(keep,run);
  if(run===refreshRun)galleryMark=mark?.revision||'';
  if(run===refreshRun && revealSharing)focusSharing();
}
function canUpdate(){
  return !document.hidden && !$('portal').hidden && !admin && !refreshing && !library.busy() &&
    !document.querySelector('dialog[open]') && !document.activeElement?.matches('input,textarea,select,[contenteditable]');
}
async function checkUpdates(){
  if(checking || document.hidden || $('portal').hidden || refreshing || leaving)return;
  if(admin || !frameMode)return checkSession();
  plans?.check();
  checking=true;
  const run=refreshRun;
  try{
    // When a draft or editor is open, only check that the gallery is still the same.
    if(canUpdate() && section==='televisions')return await displays.check();
    if(section!=='gallery' || !galleryMark || !canUpdate()){
      await api('/mode');
      return;
    }
    const mark=await api('/changes');
    if(run===refreshRun && mark.business!==(frameMode==='business'))return holdPortal();
    if(run===refreshRun && mark.revision!==galleryMark && section==='gallery' && canUpdate())
      await refresh(pictures[selected]?.pic.id);
  }catch(e){
    // A temporary network loss should leave the current image and edits alone.
    if(e.status===403)error(e);
  }finally{checking=false;}
}
setInterval(checkUpdates,30000);
document.addEventListener('visibilitychange',checkUpdates);
// Owner sessions are shared by tabs on this origin. Check even when a
// dialog, a draft, or an administrator panel suspends the gallery refresh.
let sessionChannel, verifying=false, recheck=false, leaving=false;
function closePortal(hold=false){
  if(leaving)return;
  leaving=true;
  $('portal').hidden=$('exit').hidden=$('openFailed').hidden=true;
  $('switcher').hidden=true;
  clearFrame();
  history.replaceState(null,'',location.pathname+(hold?'#frame-changed':''));
  location.reload();
}
function holdPortal(){closePortal(true);}
async function checkSession(){
  if(!profile.context || leaving)return;
  if(verifying){recheck=true;return;}
  verifying=true;
  try{
    const latest=await api('/profile');
    if(latest.context!==profile.context || latest.email!==profile.email)holdPortal();
  }catch{
    // The API handles ended sessions. Leave unsaved work alone when offline.
  }finally{
    verifying=false;
    if(recheck){recheck=false;checkSession();}
  }
}
try{
  sessionChannel=new BroadcastChannel('framelee-login');
  sessionChannel.onmessage=async()=>{
    family.reset();
    resetStorePair();
    await checkSession();
    if(!leaving && !$('portal').hidden)showSection(section);
  };
}catch{} // Tab focus still provides a check when storage is restricted.
document.addEventListener('visibilitychange',()=>{if(!document.hidden)checkSession();});
window.addEventListener('focus',checkSession);
window.addEventListener('pageshow',event=>{if(event.persisted)checkSession();});
setInterval(()=>{if(!document.hidden && !canUpdate())checkSession();},60000);
function countLabel(n, label) {
  return n+' '+label+(n===1?'':'s');
}
function mode(next) {
  loginMode=next;
  $('code').minLength=next==='activate' || next==='reset'?12:1;
  security.mode(next);
  const family=next==='family', reset=next==='reset';
  $('mailLabel').hidden=family;
  $('mail').required=!family;
  $('help').hidden=$('keyLabel').hidden=!reset;
  $('key').required=reset;
  $('code').value=$('key').value='';
  $('code').autocomplete=reset?'new-password':'current-password';
  $('passLabel').textContent=family?'Family password or invitation':reset?'New password · 12 characters or more':'Password';
  $('mode').textContent=family?'Sign in with email':'Use family password or invitation';
  $('enter').textContent=reset?'Reset password':'Sign in →';
  $('forgot').hidden=reset;
  $('welcome').hidden=reset;
  $('error').hidden=true;
  $('greeting').textContent=reset?'Recover login':scanned?'Connect your TV':sharingLink?'Family TV sharing':'Welcome home.';
}
$('mode').onclick=()=>mode(loginMode==='family'?'email':'family');
$('forgot').onclick=()=>mode('reset');
$('usedInvitation').onclick=()=>{
  if($('enter').disabled)return;
  activation=null;
  $('usedInvitation').hidden=true;
  $('mode').hidden=false;
  mode('email');
  $('welcome').textContent='Sign in with the email and password you chose when you activated your account.';
  $('mail').focus();
};
function showKey(data){
  $('backup').hidden=false;
  $('recovery').textContent=data.recovery;
  window.scrollTo(0,0);
  $('keyTitle').focus({preventScroll:true});
}
function clearRecovery(){
  $('recovery').textContent='';
  $('backup').hidden=true;
}
$('secured').onclick=()=>{
  clearRecovery();
  if(!$('openFailed').hidden)$('retryPortal').focus();
  else if(revealSharing)focusSharing();
  else if(!$('portal').hidden)$(admin?'reloadHomes':'addPhotos').focus();
};
async function openPortal(){
  profile=await api('/profile');
  await refresh();
}
async function afterSignIn(){
  $('login').hidden=$('openFailed').hidden=true;
  $('exit').hidden=false;
  try{
    await openPortal();
  }catch(e){
    if(!leaving)$('openFailed').hidden=false;
    throw e;
  }
}
$('retryPortal').onclick=action(afterSignIn);
$('signin').onsubmit=action(async()=>{
  const body={password:$('code').value,remember:$('remember').checked};
  if(activation || loginMode==='reset')body.confirm=$('confirmPassword').value;
  if(loginMode==='family' && /^[0-9]{4} ?[0-9]{4}$/.test(body.password.trim()))throw new Error('That looks like a TV code. Enter your password or invitation here. We’ll confirm the TV next.');
  if(loginMode!=='family')body.email=$('mail').value;
  if(activation){
    body.invitation=activation[1];
    showKey(await api('/activate','POST',body));
    activation=null;
  }else if(loginMode==='reset'){
    body.key=$('key').value;
    showKey(await api('/recover','POST',body));
  }else await api('/login','POST',body);
  $('signin').reset();
  sessionChannel?.postMessage('changed');
  await afterSignIn();
});
$('register').onsubmit=action(async()=>{
  showKey(await api('/register','POST',{email:$('email').value,password:$('password').value,confirm:$('registerConfirm').value,remember:$('trust').checked}));
  $('register').reset();
  sessionChannel?.postMessage('changed');
  await afterSignIn();
});
$('exit').onclick=action(async()=>{
  await api('/logout','POST');
  sessionChannel?.postMessage('changed');
  closePortal();
});
function clearInvite(){
  $('invite').hidden=true;
  $('inviteContact').hidden=true;
  $('inviteContact').textContent=$('inviteTitle').textContent=$('instructions').textContent='';
  $('messages').removeAttribute('href');
  $('newcode').textContent=inviteText='';
}
$('dismiss').onclick=clearInvite;
$('copy').onclick=action(async()=>{
  await navigator.clipboard.writeText(inviteText);
  $('copy').textContent='Copied';
  setTimeout(()=>$('copy').textContent='Copy invitation',1500);
});
function prepareRequest(row){
  desk?.enroll();
  clearInvite();
  $('add').reset();
  $('add').hidden=false;
  $('action').textContent='Prepare a private invitation';
  $('requestEnrollment').hidden=false;
  $('requestEnrollment').textContent='Request '+row.reference+' · '+row.email+' (unverified). Confirm the contact before sharing.';
  $('cancelInvite').hidden=false;
  $('enrollMode').hidden=$('assignment').hidden=false;
  $('newMode').value=row.topic==='business'?'business':'personal';
  pendingRequest={id:row.id,version:row.version};
  pendingHome=null;
  requestId=crypto.randomUUID();
  $('delivery').value='link';
  $('delivery').disabled=true;
  $('recipient').value=row.name.slice(0,32);
  $('name').disabled=false;
  $('name').value=row.name.slice(0,32);
  $('note').hidden=false;
  changeSource();
  deliveryMode();
  $('add').scrollIntoView({block:'start'});
  $('name').focus({preventScroll:true});
}
function deliveryMode(){
  const auto=$('delivery').value==='telnyx';
  const link=$('delivery').value==='link';
  $('contactHint').hidden=$('cellRow').hidden=$('cell').disabled=link;
  $('consentBox').hidden=!auto;
  $('consent').required=auto;
  if(link){
    $('smsNote').textContent='Creates a single-use link valid for 48 hours. No automatic message or sender approval.';
    $('submit').textContent=pendingHome?'Prepare replacement link':'Enroll & prepare link';
    return;
  }
  $('smsNote').textContent=auto?'One text will be sent from the assigned photo number. Carrier charges may apply.':
    'Prepare a private text to review and send on your phone.'+($('autoText').disabled?' Telnyx SMS is off until outbound messaging is approved and enabled.':'');
  $('submit').textContent=(pendingHome?'':'Enroll & ')+(auto?'Send SMS':'Prepare invitation');
}
for(const id of ['cell','recipient','phone','source','delivery']){
  $(id).addEventListener('input',()=>{$('consent').checked=false;});
}
$('delivery').onchange=deliveryMode;
$('cancelInvite').onclick=$('reloadHomes').onclick=action(async()=>{if(admin)$('add').reset();await refresh()});
$('add').onsubmit=action(async()=>{
  let number=$('phone').value.replace(/[ ().-]/g,'');
  if(/^\d{10}$/.test(number))number='+1'+number;
  if(/^1\d{10}$/.test(number))number='+'+number;
  const data={name:$('name').value.trim(),number};
  if(admin){
    data.mode=$('newMode').value;
    data.source=$('source').value;
    if(data.source!=='manual')delete data.number;
    let cell=$('cell').value.replace(/[ ().-]/g,'');
    if(/^\d{10}$/.test(cell))cell='+1'+cell;
    if(/^1\d{10}$/.test(cell))cell='+'+cell;
    const link=$('delivery').value==='link';
    if(!link && !/^\+1[2-9]\d{9}$/.test(cell))throw new Error('Enter a US cellphone with area code.');
    const body={name:$('recipient').value.trim(),cell,method:$('delivery').value,consent:$('delivery').value==='telnyx' && $('consent').checked,request_id:requestId};
    if(link){delete body.cell;body.consent=false;}
    if(pendingRequest)data.inquiry=pendingRequest;
    const warning=pendingHome?'This replaces the previous invitation and signs out unregistered web sessions. Changing the contact can remove their previously added sender. ':'';
    const message=body.method==='telnyx'?'Send a text now to ':'Prepare a private invitation for ';
    const ending=data.mode==='business'?' for '+data.name+'? Every guest photo will need review.':' and approve this phone for '+data.name+'?';
    if(!confirm(warning+(link?'Create a private activation link for '+data.name+'? No message will be sent.':message+cell+ending)))return;
    const contact=pendingRequest?body.name+' · '+$('requestEnrollment').textContent:'';
    const result=pendingHome?await api('/homes/'+pendingHome.id+'/invite','POST',body):await api('/homes','POST',{...data,invite:body});
    requestId=crypto.randomUUID();
    invite(result,contact);
  }
  else await api('/senders','PUT',{...data,only_new:true});
  $('add').reset();await refresh();
  if(!admin)senders.added(data.number);
});
$('refresh').onclick=action(refresh);
$('revoke').onclick=action(async()=>{
  if(confirm('Disconnect this household’s Roku package?')){await api('/roku','DELETE');await refresh();}
});

async function household(a,run){
  $('photoNumber').textContent=a.number;
  $('textPhoto').href='sms:'+a.number;
  const status=$('frameStatus');
  status.classList.toggle('paired',a.devices.length>0);
  status.textContent=a.devices.length?'Paired · '+a.devices.map(d=>d.name).join(', '):
    a.protected || a.issued?'Older TV package active':'No paired TVs yet';
  $('manageTVs').textContent=a.devices.length?'Manage TVs':'Connect a TV';
  await displays.setup(a);
  $('issued').textContent=a.protected?'Your original Roku package remains active.':a.issued?'Older TV package active.':a.devices.length?'':'No paired TVs yet.';
  $('revoke').hidden=!a.issued;
  Object.keys(choices).forEach((key,i)=>$(key).selectedIndex=a.style?.options[i]??0);
  const trash=await api('/removed?details=true');
  if(run===refreshRun)removed.draw(trash);
}
$('mine').onclick=action(async()=>{mine=true;$('add').reset();await refresh()});
$('organize').onclick=action(async()=>{
  family.reset();
  resetStorePair();
  showSection('gallery');
  mine=false;
  $('add').reset();
  await refresh();
});
function discardPair(){
  resetStorePair();
  $('pairStatus').textContent='';
}
for(const id of ['digits','deviceName'])$(id).addEventListener('input',discardPair);
$('pairCancel').onclick=()=>{discardPair();$('digits').focus();};
async function submitPair(onTV=false){
  const code=$('digits').value.replace(/ /g,'');
  const name=$('deviceName').value.trim();
  const offer=pairOffer, key=frameKey;
  if(onTV && !offer?.remote)return;
  const prompt=onTV?'Allow someone with the remote to agree for you on '+name+'? This won’t select photos.':
    'Confirm to connect '+name+' to this frame.';
  if(!confirm('Does your own TV show '+code+'? '+prompt))return;
  const form={code,name,mode:frameMode};
  if(offer){
    if(!onTV && !$('storePairAgree').checked)return;
    Object.assign(form,{context:offer.context,version:offer.version,agreement:onTV?'tv':'phone'});
  }else if(!$('storePair').hidden && $('storePairAgree').checked)form.terms=storeTerms;
  const current=()=>key===frameKey && offer===pairOffer && section==='televisions' && !leaving &&
      code===$('digits').value.replace(/ /g,'') && name===$('deviceName').value.trim();
  $('pairForm').inert=$('pairOnTV').inert=true;
  let result;
  try{
    result=await api('/pair/approve','POST',form);
  }catch(e){
    if(!current())return;
    resetStorePair();
    if(e.status!==428){$('pairStatus').textContent=e.message;return;}
    if(frameMode==='personal' && e.detail?.version && e.detail.context && e.detail.rules){
      pairOffer=e.detail;
      $('pairRules').textContent=pairOffer.rules;
      $('pairOnTV').hidden=!pairOffer.remote;
      $('connectTV').textContent='Agree and connect';
      $('pairStatus').textContent='Agree once for this family. Connecting a TV doesn’t select any photos.';
    }else{
      $('pairRules').textContent='Amazon Appstore screens show contributions shared with permission. Check your TV code again before connecting.';
      $('pairStatus').textContent=e.message;
    }
    $('storePair').hidden=$('pairCancel').hidden=false;
    $('storePairAgree').required=true;
    queueMicrotask(()=>$('storePairAgree').focus());
    return;
  }finally{
    $('pairForm').inert=$('pairOnTV').inert=false;
  }
  if(!current())return;
  if(form.terms && frameMode==='business')showStoreChoices(true);
  resetStorePair();
  $('digits').value='';
  if(result.request){
    family.watchPair(result,offer,name);
    return;
  }
  $('pairStatus').textContent='Approved. Your TV should start in a few seconds.';
  $('pairSharing').hidden=frameMode!=='personal';
  setTimeout(()=>{displays.check();plans?.check();},4500);
}
$('pairForm').onsubmit=action(()=>submitPair());
$('pairOnTV').onclick=action(()=>submitPair(true));
$('preferences').onsubmit=action(async()=>{
  const settings=Object.fromEntries(Object.keys(choices).map(k=>[k,$(k).selectedIndex]));
  await api('/style','PUT',settings);
  await displays.check();
  $('saved').textContent='Saved. Paired TVs will pick this up on their next refresh.';
});

function changeSource(){
  const method=$('source').value;
  $('phoneRow').hidden=$('phone').disabled=method!=='manual';
  $('note').textContent=method==='manual'?'Enter an unused MMS number assigned to your Telnyx profile. Add spares below for automatic assignment.':method==='pool'?'The next available spare will be assigned automatically.':'Use a dedicated profile. Any unused eligible number there may be assigned. No numbers will be purchased.';
}
$('source').onchange=changeSource;
function setupFlow(a){
  $('signup').hidden=!!profile.email;
  $('accountHelp').textContent=operator?'This login has administrator access. Keep it private.':'Save a login and recovery key. Your original invitation will then expire.';
  $('inventory').hidden=$('assignment').hidden=!admin;
  $('guide').hidden=true;
  if(admin){
    $('source').replaceChildren();
    if(a.spares.length)$('source').add(new Option('Automatic · '+a.spares.length+' reserved','pool'));
    if(a.telnyx)$('source').add(new Option('Automatic · Telnyx profile','telnyx'));
    $('source').add(new Option('Enter a number manually','manual'));
    $('poolTitle').textContent='Spare Telnyx numbers · '+a.spares.length;
    $('pool').replaceChildren();
    for(const n of a.spares){
      const row=node('div',null,'row');
      row.append(node('b',n),button('Remove',async()=>{await api('/inventory','DELETE',{number:n});await refresh()}));
      $('pool').append(row);
    }
    $('provider').textContent=a.telnyx?'Both Railway variables are present. Test the connection before enrolling.':'Optional live discovery needs TELNYX_API_KEY and TELNYX_MESSAGING_PROFILE_ID in Railway. Reserved numbers work without API credentials.';
    return;
  }
  $('phoneRow').hidden=$('phone').disabled=false;
  if(a.mode==='business')return;
  const connected=a.connected??Boolean(a.devices.length);
  if((scanned && $('digits').value) || (a.protected && a.photos && connected))return;
  const steps=[
    [!!profile.email,'Create a login','Save your email, password and recovery key.','signup'],
    [a.senders.length>0,'Add a sender','Enter your personal mobile number.','add'],
    [a.photos>0,'Add a picture','Upload a picture or text one to '+a.number+'.','gallery'],
    [connected,'Connect a TV','Install the ZIP on Roku, scan the QR and confirm the digits.',scanned?'connect':'tv']
  ];
  const count=steps.filter(s=>s[0]).length;
  $('guide').hidden=count===steps.length;
  $('progress').textContent=count+' of 4 complete';
  $('steps').replaceChildren();
  steps.forEach(([done,title,description,id],i)=>{
    const box=node('div',null,done?'done':'todo');
    box.append(node('b',(done?'✓ ':i+1+'. ')+title));
    const labels={gallery:'Add photos',add:'Add sender',connect:'Connect TV',tv:'Connect TV',signup:'Create login'};
    if(!done)box.append(node('p',description),button(labels[id],()=>{
      if(id==='gallery'){showSection('gallery');$('addPhotos').click();return;}
      if(id==='add')showSection('people');
      if(id==='connect' || id==='tv')showSection('televisions');
      if(id==='signup')$('signup').open=true;
      const target=$(id==='signup'?'email':id==='add'?'name':'digits');
      target.scrollIntoView({block:'center'});
      target.focus({preventScroll:true});
    }));
    $('steps').append(box);
  });
}
if(scanned)$('greeting').textContent='Connect your TV';
window.addEventListener('hashchange',()=>{
  if(/^#(invite|pair)=/.test(location.hash) || (location.hash==='#sharing' && (admin || refreshing || $('portal').hidden)))location.reload();
  else if(location.hash==='#sharing'){
    showSection('sharing');
    focusSharing();
  }
});
if(activation){
  mode('activate');
  $('greeting').textContent='Join Framelee';
  $('welcome').textContent='Create your private Framelee login. Save the recovery key on the next screen.';
  $('passLabel').textContent='Choose a password · 12 characters or more';
  $('code').minLength=12;
  $('code').autocomplete='new-password';
  $('enter').textContent='Activate my account →';
  $('forgot').hidden=$('mode').hidden=true;
  $('usedInvitation').hidden=false;
}else if(location.hash==='#frame-changed'){
  $('login').hidden=true;
  $('exit').hidden=$('frameChanged').hidden=false;
  $('changeHeading').focus();
  $('continueFrame').onclick=()=>{
    history.replaceState(null,'',location.pathname);
    location.reload();
  };
}else openPortal().catch(()=>{$('login').hidden=false});
$('reserve').onsubmit=action(async()=>{
  let n=$('spare').value.replace(/[ ().-]/g,'');
  if(/^\d{10}$/.test(n))n='+1'+n;
  if(/^1\d{10}$/.test(n))n='+'+n;
  await api('/inventory','PUT',{number:n});
  $('reserve').reset();
  await refresh();
});

$('testTelnyx').onclick=action(async()=>{
  const status=$('telnyxResult');
  status.textContent='Checking the messaging profile and MMS numbers…';
  try {
    const data=await api('/inventory/check','POST');
    status.textContent='Connected. Eligible US MMS numbers: '+data.eligible+
      '. Available for new families: '+data.available+'. Your current number and enrolled families are excluded from availability.';
  } catch(e) {
    status.textContent=e.message;
  }
});
