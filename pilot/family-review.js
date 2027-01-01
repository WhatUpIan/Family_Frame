// Strip the private fragment synchronously, before the page loads its other
// assets. A link preview must never consume the invitation by just opening it.
(()=>{
  let close;
  function openLink(){
    const token=location.hash.slice(1);
    try{history.replaceState(null,'',location.pathname);}
    catch{location.replace(location.pathname);return;}
    close?.();
    close=reviewSession(token);
  }
  // Following a second invitation in this tab is a same-document navigation.
  window.addEventListener('hashchange',openLink);
  openLink();
})();

function reviewSession(token){
  let session='', review=null, closed=false, submitting=false, checking=false;
  let expiry=0, alarm, timer, tiles;
  const requestScope=new AbortController();
  const el=id=>document.getElementById(id);
  const dialog=()=>el('reviewConfirmation');
  async function request(path,body){
    const headers={};
    if(body)headers['Content-Type']='application/json';
    if(session)headers['X-Framelee-Review']=session;
    const response=await fetch('./family/review/'+path,{
      method:body?'POST':'GET',headers,body:JSON.stringify(body),
      mode:'same-origin',credentials:'omit',redirect:'error',cache:'no-store',
      referrerPolicy:'no-referrer',signal:requestScope.signal
    });
    if(!response.ok){
      // A successful decision retires the session. A late poll or thumbnail
      // can already be denied while the decision receipt is on its way.
      if((!submitting || path==='decide') && [401,403,409,410,412,428].includes(response.status))end();
      throw new Error('Review unavailable');
    }
    return path.startsWith('thumbnail/')?response.blob():response.json();
  }
  function end(reason='This invitation was used, canceled or expired.',receipt=''){
    if(closed)return;
    closed=true;
    token=session='';
    review=null;
    clearTimeout(timer);
    clearTimeout(alarm);
    requestScope.abort();
    tiles?.clear();
    if(!el('reviewClosed'))return;
    if(dialog().open)dialog().close();
    for(const id of ['reviewStart','reviewWaiting','reviewChoices'])el(id).hidden=true;
    for(const id of ['reviewCode','reviewNumberLabel','reviewNotice','reviewSummary'])el(id).textContent='';
    for(const box of document.querySelectorAll('input:checked'))box.checked=false;
    if(receipt)el('reviewResult').textContent=receipt;
    else el('reviewReason').textContent=reason;
    const target=el(receipt?'reviewDone':'reviewClosed');
    target.hidden=false;
    target.querySelector('h2').focus();
  }
  const options={signal:requestScope.signal};
  window.addEventListener('pagehide',()=>end('Leaving the page ended this private session.'),options);
  function until(expires){
    expiry=expires*1000;
    clearTimeout(alarm);
    alarm=setTimeout(()=>end('The time for this review has ended.'),Math.max(0,expiry-Date.now()));
    return new Date(expiry).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'});
  }
  async function claim(){
    if(closed || !token)return;
    const oneTime=token;
    token='';
    el('reviewOpen').disabled=true;
    try{
      const data=await request('claim',{token:oneTime});
      if(closed)return;
      session=data.session;
      el('reviewStart').hidden=true;
      el('reviewCode').textContent=data.code;
      el('reviewDeadline').textContent='Match by '+until(data.expires)+'. Waiting for the owner…';
      el('reviewWaiting').hidden=false;
      el('reviewMatch').focus();
      check();
    }catch{end('This review couldn’t be opened. Check your connection.');}
  }
  async function check(){
    if(closed || checking || submitting || !session)return;
    if(Date.now()>=expiry)return end('The time for this review has ended.');
    clearTimeout(timer);
    checking=true;
    try{
      const data=await request('status');
      if(closed || submitting)return;
      el('reviewNotice').textContent='';
      if(data.verified){
        if(review && data.version!==review.version)return end('The family sharing rules changed.');
        if(!review)show(data);
        el('reviewChoices').hidden=document.hidden;
      }else if(review)end();
    }catch{
      if(!closed && !submitting)el('reviewNotice').textContent='Checking your connection. We’ll try again shortly.';
    }finally{
      checking=false;
      if(!closed && !submitting)timer=setTimeout(check,review?4500:2100);
    }
  }
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden && review){
      if(dialog().open)dialog().close();
      el('reviewChoices').hidden=true;
    }else if(!document.hidden)check();
  },options);
  function show(data){
    review=data;
    el('reviewWaiting').hidden=true;
    el('reviewCode').textContent='';
    el('reviewExpires').textContent='Ends at '+until(data.expires);
    el('reviewNumber').hidden=!(data.can_enable_future || data.future);
    if(!el('reviewNumber').hidden){
      el('reviewNumberLabel').textContent=(data.future?'Stop sharing future photos texted from ':
        'Also share future photos I text to this family from ')+'the approved number ending in '+data.number_suffix+'.';
    }
    el('reviewAgreement').hidden=data.agreed;
    el('reviewRules').textContent=data.rules;
    el('reviewPermissionText').textContent=data.permission;
    el('reviewAll').hidden=!data.photos.some(p=>!p.shared);
    el('reviewChoices').hidden=document.hidden;
    data.photos.forEach((p,i)=>tiles.add(p,i+1,p.shared?'Stop sharing':'Share'));
    update();
    el('reviewHeading').focus();
  }
  function choices(){
    const selected=new Set([...el('reviewGrid').querySelectorAll('input:checked')].map(box=>box.value));
    const share=[], decline=[], withdraw=[];
    for(const photo of review.photos){
      if(photo.shared){
        if(selected.has(photo.id))withdraw.push(photo.id);
      }else (selected.has(photo.id)?share:decline).push(photo.id);
    }
    const future=el('reviewFuture').checked?!review.future:null;
    return {version:review.version,share,decline,withdraw,future};
  }
  function update(){
    const {share,decline,withdraw,future}=choices();
    const needsPermission=!!(share.length || future);
    el('reviewRulesBox').hidden=!needsPermission;
    el('reviewCount').textContent=share.length+' to share · '+decline.length+' to decline · '+withdraw.length+' to stop';
    el('reviewAll').textContent=decline.length?'Select all private photos':'Clear private selection';
    el('reviewSubmit').disabled=needsPermission &&
      ((!review.agreed && !el('reviewAgree').checked) || !el('reviewPermission').checked);
  }
  function changed(){
    el('reviewPermission').checked=false;
    update();
  }
  function summarize(){
    const {share,decline,withdraw,future}=choices();
    const kept=review.photos.length-share.length-decline.length-withdraw.length;
    const actions=[];
    if(share.length)actions.push('Share '+share.length);
    if(decline.length)actions.push('Decline '+decline.length+' unchecked');
    if(withdraw.length)actions.push('Stop sharing '+withdraw.length);
    if(kept)actions.push('Keep '+kept+' shared');
    const next=future===null?'No change to future sharing.':
      future?'Also share future photo texts from this number.':'Stop sharing future photo texts from this number.';
    el('reviewSummary').textContent=actions.join(' · ')+'. '+next;
    dialog().showModal();
  }
  async function submit(){
    if(submitting || closed || el('reviewSubmit').disabled)return;
    const body=choices();
    const grants=!!(body.share.length || body.future);
    body.agree=grants && !review.agreed && el('reviewAgree').checked;
    body.permission=grants && el('reviewPermission').checked;
    const kept=review.photos.filter(p=>p.shared).length-body.withdraw.length;
    const uncertain='We couldn’t confirm your choices. Check with the owner before trying again.';
    submitting=true;
    clearTimeout(timer);
    // The server decides whether submission was timely. The review deadline
    // must not cancel a receipt already on its way back to this browser.
    clearTimeout(alarm);
    alarm=setTimeout(()=>end(uncertain),30000);
    dialog().close();
    tiles.clear();
    el('reviewChoices').hidden=true;
    el('reviewNotice').textContent='Saving your choices…';
    try{
      const result=await request('decide',body);
      const counts=[];
      if(result.shared)counts.push(result.shared+' newly shared');
      if(kept)counts.push(kept+' kept shared');
      if(result.declined)counts.push(result.declined+' declined');
      if(result.withdrawn)counts.push(result.withdrawn+' withdrawn');
      const future=result.future?' Future sharing is on.':body.future===false?' Future sharing is off.':'';
      end('',counts.join(' · ')+'.'+future);
    }catch{end(uncertain);}
  }
  function start(){
    if(closed)return;
    el('reviewDone').hidden=el('reviewClosed').hidden=true;
    el('reviewOpen').disabled=false;
    el('reviewResult').textContent=el('reviewReason').textContent='';
    if(!/^[A-Za-z0-9_-]{43}$/.test(token))return end('Open the complete private link from the family owner.');
    tiles=familyTiles(el('reviewGrid'),id=>request('thumbnail/'+id));
    el('reviewStart').hidden=false;
    el('reviewOpen').onclick=claim;
    el('reviewCheck').onclick=check;
    el('reviewGrid').onchange=el('reviewFuture').onchange=changed;
    el('reviewAgree').onchange=el('reviewPermission').onchange=update;
    el('reviewAll').onclick=()=>{
      const all=choices().decline.length>0;
      el('reviewGrid').querySelectorAll('input').forEach((box,i)=>{
        if(!review.photos[i].shared)box.checked=all;
      });
      changed();
    };
    el('reviewSubmit').onclick=summarize;
    el('reviewBack').onclick=()=>dialog().close();
    el('reviewConfirm').onclick=submit;
  }
  if(typeof familyTiles==='function')start();
  else document.addEventListener('DOMContentLoaded',start,options);
  return end;
}
