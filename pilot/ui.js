const $ = id => document.getElementById(id);
let token = '', admin = false, issued = false;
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
  if(text) el.textContent=text;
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
  const {photos}=await api(admin?'/archive':'/feed');
  clearPhotos();
  if(!photos.length) $('photos').textContent='No pictures yet. An approved sender can text a photo to the number above.';
  for(const pic of photos){
    const area=node('article',null,'panel');
    const img=node('img');
    img.alt=pic.caption || 'Photo from '+pic.sender;
    area.append(img,node('b',pic.sender),node('p',pic.caption));
    if(!admin) area.append(button('Delete', async()=>{
      if(confirm('Delete this photo from your gallery?')){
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
    const blob=await api((admin?'/archive/':'/image/')+img.dataset.id,'GET',undefined,true);
    if(img.isConnected) img.src=URL.createObjectURL(blob);
  }catch{img.alt='Photo unavailable. Refresh to try again.'}
}));
async function refresh(){
  const a=await api('/account');
  admin=a.role==='admin';
  issued=!!a.issued;
  $('login').hidden=true;
  $('portal').hidden=$('exit').hidden=false;
  $('role').textContent=admin?'Pilot organizer':'Household';
  $('title').textContent=admin?'Pilot households':a.name;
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
  if(admin) $('ready').textContent=a.homes.filter(h=>h.approved && h.issued).length+' of '+a.homes.length+' households have an approved sender and a TV package.';
  $('tv').hidden=admin;
  $('gallery').hidden=admin&&!a.original;
  $('gallery').querySelector('h2').textContent=admin?'My family’s archive':'Photos';
  if(a.original) $('note').textContent='Keep your existing number. Use a different Telnyx number for each additional household on the same messaging profile.';
  $('revoke').hidden=!issued;
  $('issued').textContent=issued?'A TV package has been issued.':'No TV package issued.';
  $('list').replaceChildren();
  for(const entry of admin?a.homes:a.senders){
    const row=node('div',null,'row'), info=node('div');
    info.append(node('b',entry.name),node('span',entry.number));
    if(admin) info.append(node('span',entry.approved+' approved · '+(entry.issued?'TV package issued':'Awaiting TV package')));
    row.append(info);
    if(entry.id==='original') row.append(node('span','Protected'));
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
  if(!admin||a.original)await photos();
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
$('zip').onclick=action(async()=>{
  if(issued&&!confirm('Downloading a new package disconnects the previous TV package. Continue?'))return;
  const url=URL.createObjectURL(await api('/roku','POST',undefined,true));
  const link=node('a');link.href=url;link.download='FamilyFrame-Pilot.zip';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
  await refresh();
});
