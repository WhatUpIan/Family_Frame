// Both views use small, authenticated previews. Keep the owner's session and the
// recipient's review credential in separate callers, never in image URLs.
function familyTiles(grid, thumbnail) {
  let loading=0;
  const waiting=new Set();
  const observer=new IntersectionObserver(entries=>{
    for(const {target,isIntersecting} of entries){
      if(isIntersecting)waiting.add(target);
      else waiting.delete(target);
    }
    load();
  },{rootMargin:'180px 0px'});
  function load(){
    while(waiting.size && loading<3){
      const img=waiting.values().next().value;
      waiting.delete(img);
      observer.unobserve(img);
      if(!grid.contains(img))continue;
      ++loading;
      thumbnail(img.dataset.view).then(blob=>{
        if(grid.contains(img))img.src=URL.createObjectURL(blob);
      }).catch(()=>{
        img.alt='Preview unavailable';
      }).finally(()=>{--loading;load();});
    }
  }
  function clear(){
    observer.disconnect();
    waiting.clear();
    for(const img of grid.querySelectorAll('img[src]')){
      URL.revokeObjectURL(img.src);
      img.removeAttribute('src');
    }
    grid.replaceChildren();
  }
  function add(photo, index, status, selectable=true){
    const label=document.createElement('label'), img=document.createElement('img');
    const checkbox=document.createElement('input'), text=document.createElement('span');
    const state=document.createElement('strong');
    checkbox.type='checkbox';
    checkbox.autocomplete='off';
    checkbox.value=photo.id;
    checkbox.disabled=!selectable;
    img.dataset.view=photo.view || photo.id;
    img.alt='';
    text.textContent=photo.caption || 'Photo '+index;
    state.textContent=status;
    label.append(checkbox,img,text,state);
    if(photo.sender){
      const sender=document.createElement('span');
      sender.textContent=photo.sender;
      label.append(sender);
    }
    grid.append(label);
    observer.observe(img);
  }
  return {clear,add};
}

function frameSharing(){
  const tiles=familyTiles($('familyGrid'),view=>library.reviewPhoto(view));
  const pageSize=100;
  let tab='', page=null, generation=0, timer, busy=false, upload=null, uploadRun=0;
  let task='', offset=0, handoff='', pending=null;
  const meta=()=>({context:page.context,version:page.version});
  const deadline=expires=>new Date(expires*1000).toLocaleString(undefined,{dateStyle:'short',timeStyle:'short'});
  function notice(message, failed=false){
    $('familyStatus').textContent=message;
    $('familyStatus').classList.toggle('familyError',failed);
  }
  function clearUpload(){
    ++uploadRun;
    upload=null;
    $('familyUpload').checked=false;
    $('familyUpload').disabled=$('uploadChoice').hidden=$('uploadRules').hidden=true;
    $('uploadScope').textContent='Uploads stay off family TV apps unless you choose to share them.';
  }
  async function uploadChoices(){
    clearUpload();
    const current=uploadRun;
    try{
      const data=await api('/family?status_only=true');
      if(current!==uploadRun || !$('sendPhoto').open || frameMode!=='personal')return;
      if(!data.agreed){
        $('uploadRules').hidden=false;
        return;
      }
      upload={version:data.version,context:data.context};
      $('uploadChoice').hidden=false;
      $('familyUpload').disabled=$('fileDrop').disabled;
      $('uploadScope').textContent='Agreement saved. Choose separately for each batch.';
    }catch{
      // Private uploads remain available if sharing cannot be checked.
    }
  }
  function takeUpload(){
    const choice=$('familyUpload').checked && !$('familyUpload').disabled?upload:null;
    $('familyUpload').checked=false;
    return choice;
  }
  $('uploadRules').onclick=()=>{
    $('sendPhoto').close();
    $('sharingTab').click();
    $('familyTitle').focus();
  };
  function hideLink(){
    handoff='';
    $('familyHandoff').hidden=true;
    $('familyLink').value='';
    $('familyFor').textContent=$('familyCopyStatus').textContent='';
    const img=$('familyQR');
    if(img.src)URL.revokeObjectURL(img.src);
    img.removeAttribute('src');
  }
  function showLink(result){
    const request=page.invitations.find(item=>item.id===result.id && item.state==='waiting');
    if(!request)return;
    handoff=result.id;
    $('familyFor').textContent='For '+request.name+' · '+request.number+' · Expires '+deadline(result.expires);
    $('familyLink').value=result.url;
    const pixels=Uint8Array.from(atob(result.qr),c=>c.charCodeAt(0));
    $('familyQR').src=URL.createObjectURL(new Blob([pixels],{type:'image/png'}));
    $('familyHandoff').hidden=false;
    $('handoffHeading').focus();
  }
  $('familyDismiss').onclick=()=>{
    hideLink();
    $('requestsHeading').focus();
  };
  $('familyCopy').onclick=async()=>{
    const current=handoff;
    try{
      await navigator.clipboard.writeText($('familyLink').value);
      if(current===handoff)$('familyCopyStatus').textContent='Private link copied.';
    }catch{
      if(current!==handoff)return;
      $('familyLink').select();
      $('familyCopyStatus').textContent='Copy the selected link using your device menu.';
    }
  };

  function closePicker(){
    task='';
    tiles.clear();
    $('familyPicker').hidden=true;
    $('familyMember').replaceChildren();
    $('familySearch').value=$('familyNumberText').textContent='';
    $('familyPermission').checked=$('familyConfirmNumber').checked=false;
    $('familyApply').disabled=true;
    for(const id of ['familyReview','familyInvite','familyManage'])$(id).setAttribute('aria-expanded','false');
  }
  function clearView(){
    ++generation;
    clearTimeout(timer);
    page=pending=null;
    busy=false;
    $('sharing').inert=$('pairForm').inert=false;
    $('pairCancelTV').hidden=true;
    $('familyActions').hidden=$('familyAgreement').hidden=$('familyAgreed').hidden=$('familyOpen').hidden=true;
    $('familyRequests').replaceChildren();
    $('familyScreens').replaceChildren();
    $('familyCounts').textContent='';
    notice('');
    hideLink();
    closePicker();
  }
  function reset(){
    tab='';
    clearView();
    clearUpload();
    $('pairStatus').textContent='';
  }
  function show(next){
    if(next===tab && next!=='sharing')return;
    if(tab==='sharing' || tab==='televisions')clearView();
    tab=next;
    if(tab==='sharing')read();
    if(tab==='televisions')poll();
  }
  function failed(e){
    clearView();
    const message=e.status?'Sharing is unavailable. Refresh to check this family.':'Check your connection and refresh to continue.';
    if(tab==='sharing')notice(message,true);
    else if(tab==='televisions')$('pairStatus').textContent=message;
  }
  async function read(message='',result=null,warning=false){
    clearView();
    const current=generation;
    notice('Checking sharing…');
    try{
      const data=await api('/family');
      if(current!==generation)return;
      page=data;
      const total=page.photos.length;
      const amazon=page.photos.filter(p=>p.shared && p.scope==='amazon').length;
      $('familyCounts').textContent=total?page.photos.filter(p=>p.shared).length+' of '+total+' shared'+
        (amazon?' · '+amazon+' Amazon only':''):'No saved photos yet';
      $('familyRules').textContent=page.rules;
      $('familyPermissionText').textContent=page.permission;
      $('familyActions').hidden=false;
      $('familyReview').disabled=$('familyManage').disabled=$('familyInvite').disabled=!total;
      displayScreens();
      invitations();
      notice(message,warning);
      if(result)showLink(result);
      else if(message)$('familyStatus').focus();
      schedule();
    }catch(e){if(current===generation)failed(e);}
  }
  $('familyRefresh').onclick=()=>read('Sharing updated.');
  function schedule(){
    clearTimeout(timer);
    const waiting=pending || page?.invitations.length || page?.screens.some(s=>s.request);
    if(!document.hidden && (waiting || tab==='sharing'))timer=setTimeout(poll,waiting?2300:25000);
  }
  async function poll(){
    if(busy || document.hidden || (tab!=='sharing' && tab!=='televisions'))return;
    const current=generation;
    try{
      const latest=await api('/family?status_only=true');
      if(current!==generation || busy)return;
      const previous=page || pending;
      if(previous && (latest.context!==previous.context || latest.version!==previous.version))return holdPortal();
      if(tab==='televisions')pairProgress(latest);
      if(page){
        // A finished review changes the available photos. A claimed link only
        // changes the active requests, so don't reload a whole gallery to poll it.
        if(page.invitations.some(old=>!latest.invitations.some(r=>r.id===old.id))){
          return read('A review ended. Check the current sharing choices.');
        }
        const changed=JSON.stringify(page.invitations)!==JSON.stringify(latest.invitations);
        const screens=JSON.stringify(page.screens)!==JSON.stringify(latest.screens) || page.agreed!==latest.agreed;
        if(!page.agreed && latest.agreed)notice('Choose the photos you want to share.');
        else if(!latest.agreed && page.screens.some(s=>s.request) && !latest.screens.some(s=>s.request))
          notice('TV request ended or expired. No agreement was saved.');
        Object.assign(page,latest);
        if(screens)displayScreens();
        if(changed)invitations();
      }
      schedule();
    }catch(e){
      if(current!==generation || busy)return;
      if(e.status && e.status<500)return failed(e);
      if(handoff && page.invitations.some(r=>r.id===handoff && r.expires*1000<=Date.now()))hideLink();
      schedule();
    }
  }
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden)clearTimeout(timer);
    else if(page || pending)poll();
  });
  window.addEventListener('pagehide',()=>{reset();resetStorePair();});
  window.addEventListener('pageshow',e=>{
    if(e.persisted && !$('portal').hidden && !admin && frameMode==='personal')show(section);
  });

  // Invalidate reads that started before this action, including a status poll.
  async function save(path,body,message){
    if(busy || !page)return;
    busy=$('sharing').inert=true;
    const current=++generation;
    try{
      const result=await api('/family/'+path,'POST',body);
      if(current!==generation)return;
      busy=$('sharing').inert=false;
      if(path==='agree'){
        page.agreed=true;
        displayScreens();
        notice(message);
        (task?$('familyTask'):$('familyStatus')).focus();
        return poll();
      }
      await read(message,path==='invite'?result:null);
    }catch(e){
      if(current!==generation)return;
      busy=$('sharing').inert=false;
      if(path==='verify' && e.status===403){
        notice(e.message,true);
        $('familyStatus').focus();
        return poll();
      }
      if(e.status===401 || e.status===412)return failed(e);
      await read(e.message+' Review the current choices.',null,true);
    }
  }
  function displayScreens(){
    $('familyAgreed').hidden=!page.agreed;
    $('familyAgreement').hidden=page.agreed;
    $('familyScreens').replaceChildren();
    if(task)selection();
    if(page.agreed)return;
    const waiting=page.screens.find(s=>s.request);
    if(!waiting && page.screens.length)$('familyScreens').append(node('p','Or finish on a TV in front of you. Only start a request if you control its remote.','hint'));
    const names=page.screens.map(s=>s.name.normalize('NFKC').trim().replace(/\s+/g,' ').toLocaleLowerCase());
    const ambiguous=new Set(page.screens.filter((_,i)=>names.indexOf(names[i])!==names.lastIndexOf(names[i])));
    if(!waiting && ambiguous.size)$('familyScreens').append(node('p',
      'Some TVs have the same name. Give each a different name in TVs & slideshow → Settings before choosing a remote.','hint'));
    for(const screen of waiting?[waiting]:page.screens){
      if(screen.pending && !screen.request)continue;
      const row=node('div',null,'familyHeading');
      const control=node('button',screen.request?'Cancel TV request':'Review on TV','outline');
      control.setAttribute('aria-label',control.textContent+' · '+screen.name);
      control.disabled=!screen.request && ambiguous.has(screen);
      row.append(node('strong',screen.name+(screen.request?' · Waiting until '+deadline(screen.expires):'')),control);
      control.onclick=()=>{
        if(screen.request)return save('tv/'+screen.request+'/cancel',meta(),'TV request canceled.');
        if(confirm('Allow the remote on '+screen.name+' to agree for you for up to two minutes? No photos will be selected.'))
          save('tv',{...meta(),screen:screen.id,revision:screen.revision},'Review the rules on '+screen.name+'.');
      };
      $('familyScreens').append(row);
    }
  }
  $('familyAgree').onclick=()=>save('agree',meta(),'Choose the photos you want to share.');
  function pairProgress(data){
    const current=data.screens.find(s=>s.pending && s.request);
    if(current)return watchPair(current,data,current.name);
    if(!pending)return;
    pending=null;
    $('pairCancelTV').hidden=true;
    $('pairForm').inert=false;
    $('pairStatus').textContent=data.agreed?'Agreement saved. Check your TV. Choose photos when you’re ready.':
      'Request declined, canceled or expired. Check the TV for a new code.';
    $('pairSharing').hidden=!data.agreed;
    if(data.agreed)setTimeout(()=>{displays.check();plans?.check();},4500);
  }
  function watchPair(request,offer,name){
    ++generation;
    pending={context:offer.context,version:offer.version,request:request.request};
    resetStorePair();
    $('pairForm').inert=true;
    $('pairCancelTV').hidden=false;
    $('pairStatus').textContent='Waiting for '+name+' until '+deadline(request.expires)+'. Use the remote to review the rules.';
    schedule();
  }
  $('pairCancelTV').onclick=action(async()=>{
    if(!pending)return;
    const {request,context,version}=pending;
    const current=++generation;
    try{
      await api('/family/tv/'+request+'/cancel','POST',{context,version});
      if(current!==generation)return;
      pending=null;
      $('pairCancelTV').hidden=true;
      $('pairForm').inert=false;
      $('pairStatus').textContent='TV request canceled. Check the TV for a new code.';
    }finally{if(current===generation)poll();}
  });

  function invitations(){
    const requests=$('familyRequests');
    requests.replaceChildren();
    $('familyOpen').hidden=!page.invitations.length;
    if(!page.invitations.some(r=>r.id===handoff && r.state==='waiting'))hideLink();
    for(const r of page.invitations){
      const card=node('article');
      const person=r.name+' · '+r.number;
      const state={waiting:'Waiting to open',claimed:'Match the code',verified:'Review in progress'}[r.state];
      const body={context:page.context,id:r.id};
      card.append(node('strong',person),node('p',countLabel(r.count,'photo')+' · '+state+' · Expires '+deadline(r.expires)));
      if(r.confirm_number)card.append(node('p','This member can also choose future sharing from this number.','hint'));
      if(r.state==='claimed'){
        const form=node('form'), label=node('label','Read the six digits directly from this person’s screen');
        const code=node('input'), verify=node('button','Match code');
        code.inputMode='numeric';
        code.autocomplete='off';
        code.name='code';
        code.pattern='[0-9]{6}';
        code.required=true;
        verify.type='submit';
        verify.setAttribute('aria-label','Match code · '+person);
        label.append(code);
        form.append(label,verify);
        form.onsubmit=e=>{
          e.preventDefault();
          const value=code.value;
          code.value='';
          save('verify',{...body,code:value},'Code matched. Only the invited photos are available for review.');
        };
        card.append(form);
      }
      const cancel=node('button','End invitation','plain');
      cancel.dataset.cancel='';
      cancel.setAttribute('aria-label','End invitation · '+person);
      cancel.onclick=()=>{
        if(confirm('End this invitation for '+person+'? The link and any open review will stop working.'))
          save('cancel',body,'Invitation ended. No photos were deleted.');
      };
      card.append(cancel);
      requests.append(card);
    }
  }

  const chosen=()=>[...$('familyGrid').querySelectorAll('input:enabled:checked')];
  const eligible=photo=>task==='invite'?photo.can_invite && photo.invite_members.includes($('familyMember').value):
    task==='share'?photo.can_share:photo.can_withdraw;
  function selection(){
    const count=chosen().length;
    const share=task==='share';
    $('familyRead').hidden=!share || page.agreed;
    $('familyPicked').textContent=count+' selected';
    $('familyApply').textContent=task==='invite'?'Create private link':share?'Share '+countLabel(count,'photo'):'Stop sharing';
    $('familyApply').disabled=!count || (share && (!page.agreed || !$('familyPermission').checked));
    const all=$('familyGrid').querySelectorAll('input:enabled').length;
    $('familySelectAll').disabled=!all;
    $('familySelectAll').textContent=count && count===all?'Clear selection':'Select all available';
  }
  function draw(start=0){
    offset=start;
    tiles.clear();
    $('familyPermission').checked=false;
    const member=$('familyMember').value;
    $('familyBrowse').hidden=task==='invite' && !member;
    $('familyNumber').hidden=task!=='invite' || !member;
    if($('familyBrowse').hidden)return;
    const filter=$('familyFilter').value;
    const words=$('familySearch').value.trim().toLocaleLowerCase().split(/\s+/);
    const group=page.photos.filter(photo=>{
      if(task==='withdraw' && !photo.shared)return false;
      if(filter==='eligible'?!eligible(photo):filter!=='all' && photo.scope!==filter)return false;
      const label=(photo.sender+' '+photo.caption).toLocaleLowerCase();
      return words.every(term=>label.includes(term));
    });
    const items=group.slice(offset,offset+pageSize);
    for(const [i,photo] of items.entries()){
      let status=photo.shared?(photo.scope==='amazon'?'Amazon only':'Shared'):'Private';
      if(photo.reserved)status+=' · In review';
      else if(photo.member)status+=' · Member choice';
      else if(photo.protected && !photo.shared)status+=' · Opted out';
      tiles.add(photo,offset+i+1,status,eligible(photo));
    }
    $('familyMatches').textContent=group.length?(offset+1)+'–'+(offset+items.length)+' of '+countLabel(group.length,'photo')+
      ' · '+items.filter(eligible).length+' available':
      task==='withdraw'?'No matching shared photos.':'No matching photos.';
    $('familyPages').hidden=group.length<=pageSize;
    $('familyPrevious').disabled=!offset;
    $('familyNext').disabled=offset+items.length>=group.length;
    selection();
  }
  function pick(action,id){
    closePicker();
    task=action;
    $(id).setAttribute('aria-expanded','true');
    $('familyTask').textContent=$(id).textContent;
    $('familyPicker').hidden=false;
    $('familyCheck').hidden=action!=='share';
    $('familyInstructions').textContent={
      share:'Choose only photos you may share. A name alone doesn’t prove who sent a photo. Amazon-only photos stay that way unless you select them here.',
      invite:'Pick an approved sender and the photos they may see. Stop your own sharing first. Only that member can approve photos they previously declined or withdrew.',
      withdraw:'Stop showing selected photos on store TV apps. To change a member’s choice, invite that person to review it again.'
    }[action];
    $('familyRecipient').hidden=action!=='invite';
    if(action==='invite'){
      const select=$('familyMember');
      select.add(new Option('Choose a member',''));
      for(const member of page.members)select.add(new Option(member.name+' · '+member.number,page.member_ids[member.number]));
      select.disabled=!page.members.length;
      $('familyNoMembers').hidden=!!page.members.length;
    }
    $('familyFilter').value='all';
    draw();
    $('familyTask').focus();
    $('familyPicker').scrollIntoView({block:'start'});
  }
  $('familyReview').onclick=()=>pick('share','familyReview');
  $('familyManage').onclick=()=>pick('withdraw','familyManage');
  $('familyInvite').onclick=()=>pick('invite','familyInvite');
  $('familySenders').onclick=()=>$('peopleTab').click();
  $('familyCancel').onclick=()=>{closePicker();$('familyTitle').focus();};
  $('familyRead').onclick=()=>$('familyAgree').focus();
  $('familyMember').onchange=()=>{
    $('familyConfirmNumber').checked=false;
    $('familyNumberText').textContent='Optional · I confirm '+$('familyMember').selectedOptions[0].text+
      ' is the intended sender and current number. Let them choose whether to share future photo texts from it.';
    draw();
  };
  $('familySearch').oninput=$('familyFilter').onchange=()=>draw();
  $('familyPrevious').onclick=()=>{draw(offset-pageSize);$('familySearch').focus();};
  $('familyNext').onclick=()=>{draw(offset+pageSize);$('familySearch').focus();};
  $('familyGrid').onchange=()=>{$('familyPermission').checked=false;selection();};
  $('familyPermission').onchange=selection;
  $('familySelectAll').onclick=()=>{
    const boxes=$('familyGrid').querySelectorAll('input:enabled');
    const all=chosen().length===boxes.length;
    for(const box of boxes)box.checked=!all;
    $('familyGrid').onchange();
  };
  $('familyApply').onclick=()=>{
    const ids=new Set(chosen().map(input=>input.value));
    const photos=page.photos.filter(p=>ids.has(p.id) && eligible(p)).map(({id,revision})=>({id,revision}));
    if(!photos.length || photos.length!==ids.size)return;
    if(task==='invite')return save('invite',{...meta(),photos,member:$('familyMember').value,
      confirm_number:$('familyConfirmNumber').checked},'Invitation ready. Match the code before allowing access.');
    const permission=task==='share' && $('familyPermission').checked;
    if(task==='share' && (!page.agreed || !permission))return;
    save('decide',{...meta(),photos,decision:task,permission},
      task==='share'?countLabel(photos.length,'photo')+' shared. Connected TV apps update on refresh.':
        'Stopped sharing '+countLabel(photos.length,'photo')+'. Your gallery hasn’t changed.');
  };
  return {show,reset,watchPair,uploadChoices,takeUpload,clearUpload};
}
