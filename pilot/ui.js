const $ = id => document.getElementById(id);
let token = '', admin = false, mine = false, operator = false;
const scanned = /^#pair=([0-9]{8})$/.exec(location.hash);
if (scanned) {
  $('digits').value = scanned[1];
  $('welcome').textContent = 'Sign in to connect the TV showing '+scanned[1]+'. You’ll confirm before sharing photos.';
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
    const button = event.currentTarget;
    button.disabled = true;
    try { await fn(); } catch(e) { error(e); } finally { button.disabled = false; }
  };
}
async function api(path, method='GET', data, binary=false) {
  const result = await fetch("."+path, {method, headers: {Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(data)});
  if(!result.ok) {
    const detail = (await result.json().catch(()=>({}))).detail;
    throw new Error(result.status===401 ? 'Access code invalid or expired. Sign in again.' :
      result.status===422 ? 'Check the name and US phone number.' : typeof detail==='string' ? detail : 'Request failed. Try again.');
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
function invite(data) {
  $('newcode').textContent=data.code;
  $('invite').hidden=false;
  window.scrollTo(0,0);
}
function clearPhotos(){
  $('photos').querySelectorAll('img').forEach(img=>URL.revokeObjectURL(img.src));
  $('photos').replaceChildren();
}
async function photos(){
  const {photos}=await api(operator?'/archive':'/feed');
  clearPhotos();
  if(!photos.length) $('photos').textContent='No pictures yet. An approved sender can text a photo to the number above.';
  for(const pic of photos){
    const area=node('article',null,'panel');
    const img=node('img');
    img.alt=pic.caption || 'Photo from '+pic.sender;
    area.append(img,node('b',pic.sender),node('p',pic.caption));
    if(!admin) area.append(button('Remove', async()=>{
      if(confirm('Move this photo to Removed photos? You can restore it later.')){
        await api('/image/'+pic.id,'DELETE');
        await refresh();
      }
    }));
    $('photos').append(area);
    observer.observe(img);
    img.dataset.id=pic.id;
  }
}
const observer=new IntersectionObserver(entries=>entries.forEach(async entry=>{
  if(!entry.isIntersecting) return;
  const img=entry.target;
  observer.unobserve(img);
  try {
    const blob=await api((operator?'/archive/':'/image/')+img.dataset.id,'GET',undefined,true);
    if(img.isConnected) img.src=URL.createObjectURL(blob);
  }catch{img.alt='Photo unavailable. Refresh to try again.'}
}));
async function refresh(){
  let a=await api(mine?'/account?mine=true':'/account');
  if(a.role==='admin' && a.original) {
    operator=true;
    if(scanned && $('login').hidden===false){
      mine=true;
      a=await api('/account?mine=true');
    }
  }
  admin=a.role==='admin';
  $('switcher').hidden=!operator;
  $('mine').className=admin?'plain':'';
  $('organize').className=admin?'':'plain';
  $('connect').hidden=$('stylePanel').hidden=admin;
  $('pairHeading').textContent='Connect a TV to '+a.name;
  const summary=admin?a.homes:[a];
  const total=k=>summary.reduce((v,h)=>v+(h[k]||0),0);
  $('metrics').replaceChildren();
  for(const [amount,label] of [[total('photos'),'Photos'],[(total('size')/1048576).toFixed(1)+' MB','Gallery size'],[admin?total('paired'):a.devices.length,'Paired TVs'],[total('queued'),'Pending items']]){
    const box=node('div');
    box.append(node('strong',amount),node('span',label));
    $('metrics').append(box);
  }
  if(!admin) await household(a);
  $('login').hidden=true;
  $('portal').hidden=$('exit').hidden=false;
  $('role').textContent=admin?'Administrator':'Family dashboard';
  $('title').textContent=admin?'Family overview':a.name;
  $('summary').textContent=admin?a.homes.length+' of '+a.limit+' households enrolled':'Text photos to '+a.number;
  $('listtitle').textContent=admin?'Households':'Approved senders';
  $('action').textContent=admin?'Enroll a household':'Add a sender';
  $('namelabel').textContent=admin?'Household name':'Display name';
  $('phonelabel').textContent=admin?'Dedicated pilot MMS number':'Mobile number';
  $('note').textContent=admin?'Assign a new Telnyx number on the pilot profile. Leave your original number on its existing profile.':'Use the same number again to update a display name.';
  $('submit').textContent=admin?'Create access code':'Save sender';
  $('add').hidden=admin && a.homes.length>=a.limit;
  $('full').hidden=!$('add').hidden;
  $('note').hidden=$('add').hidden;
  if(admin) $('ready').textContent=a.homes.filter(h=>h.approved && (h.issued||h.paired)).length+' of '+a.homes.length+' households have a sender and TV access.';
  $('tv').hidden=admin;
  $('gallery').hidden=admin;
  if(admin) clearPhotos();
  if(a.original) $('note').textContent='Use a different Telnyx number for each additional household on the same messaging profile.';
  $('list').replaceChildren();
  for(const entry of admin?a.homes:a.senders){
    const row=node('div',null,'row'), info=node('div');
    info.append(node('b',entry.name),node('span',entry.number));
    if(admin) info.append(node('span',entry.approved+' senders · '+entry.paired+' paired TVs · '+entry.photos+' photos'),
      node('span',(entry.size/1048576).toFixed(1)+' MB · '+entry.queued+' pending'+(entry.issued?' · Legacy access':'' )));
    row.append(info);
    if(entry.id==='original') row.append(button('Family code',async()=>{
      if(confirm('Issue a new family-only login? This replaces any previous family-only code. Your administrator password and connected TVs will stay the same.')) invite(await api('/family-code','POST'));
    }));
    else row.append(button(admin?'Reset access':'Remove',async()=>{
      if(admin){
        if(!confirm('Replace the household code and revoke TV access for '+entry.name+'?')) return;
        invite(await api('/homes/'+entry.id+'/reset','POST'));
      } else {
        if(!confirm('Stop accepting new photos from '+entry.name+'?'))return;
        await api('/senders/remove','POST',entry);
      }
      await refresh();
    }));
    $('list').append(row);
  }
  if(!$('list').children.length) $('list').textContent=admin?'Add your first pilot household.':'Add the people who can send photos.';
  if(!admin)await photos();
}
$('signin').onsubmit=action(async()=>{
  token=$('code').value.trim();
  $('code').value='';
  await refresh();
});
$('exit').onclick=()=>location.reload();
$('dismiss').onclick=()=>{$('invite').hidden=true;$('newcode').textContent='';};
$('copy').onclick=action(async()=>{await navigator.clipboard.writeText($('newcode').textContent);$('copy').textContent='Copied';setTimeout(()=>$('copy').textContent='Copy code',1500)});
$('add').onsubmit=action(async()=>{
  let number=$('phone').value.replace(/[ ().-]/g,'');
  if(/^\d{10}$/.test(number))number='+1'+number;
  if(/^1\d{10}$/.test(number))number='+'+number;
  const data={name:$('name').value.trim(),number};
  if(admin) invite(await api('/homes','POST',data));
  else await api('/senders','PUT',data);
  $('add').reset();await refresh();
});
$('refresh').onclick=action(refresh);
$('revoke').onclick=action(async()=>{
  if(confirm('Disconnect this household’s Roku package?')){await api('/roku','DELETE');await refresh();}
});

async function household(a){
  $('devices').replaceChildren();
  for(const d of a.devices){
    const row=node('div',null,'row');
    row.append(node('b',d.name),button('Disconnect',async()=>{
      if(!confirm('Disconnect '+d.name+'?'))return;
      await api('/devices/'+d.id,'DELETE');
      await refresh();
    }));
    $('devices').append(row);
  }
  $('issued').textContent=a.protected?'Your original TV package remains active.':a.issued?'Older TV package active.':a.devices.length?'':'No paired TVs yet.';
  $('revoke').hidden=!a.issued;
  Object.keys(choices).forEach((key,i)=>$(key).selectedIndex=a.style?.options[i]??0);
  const removed=await api('/removed');
  $('bin').hidden=!removed.length;
  $('deleted').replaceChildren();
  $('binTitle').textContent='Removed photos ('+removed.length+')';
  for(const photo of removed){
    const row=node('div',null,'row');
    row.append(node('span',photo.sender+' · '+(photo.caption||photo.id.slice(-6))),button('Restore',async()=>{
      await api('/restore/'+photo.id,'POST');
      await refresh();
    }));
    $('deleted').append(row);
  }
}
$('mine').onclick=action(async()=>{mine=true;await refresh()});
$('organize').onclick=action(async()=>{mine=false;await refresh()});
$('pairForm').onsubmit=action(async()=>{
  const code=$('digits').value.replace(/ /g,'');
  const name=$('deviceName').value.trim();
  if(!confirm('Does your own TV show '+code+'? Confirm to share this gallery with '+name+'.'))return;
  await api('/pair/approve','POST',{code,name});
  $('digits').value='';
  $('pairStatus').textContent='Approved. Your TV should start in a few seconds.';
  setTimeout(()=>refresh().catch(error),4500);
});
$('preferences').onsubmit=action(async()=>{
  const settings=Object.fromEntries(Object.keys(choices).map(k=>[k,$(k).selectedIndex]));
  await api('/style','PUT',settings);
  $('saved').textContent='Saved. Paired TVs will pick this up on their next refresh.';
});
