// A sender can contribute by text. This panel never creates owner credentials.
function messagesDraft(number, text) {
  const ios=/iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform==='MacIntel' && navigator.maxTouchPoints>1);
  return 'sms:'+number+(ios?'&':'?')+'body='+encodeURIComponent(text);
}

function frameSenders(){
  const dialog=$('senderEditor');
  const name=$('senderName');
  const contacts=new Map();
  let active=null, number='', personal=false, saving=false;
  const phone=/^\+[1-9]\d{7,14}$/;

  function empty(){
    active=null;
    name.value='';
    $('senderDraft').removeAttribute('href');
    for(const id of ['senderHeading','senderNumber','senderError','senderInstructions','stepsStatus']){
      $(id).textContent='';
    }
  }
  function setup(frame){
    if(dialog.open)dialog.close();
    empty();
    contacts.clear();
    $('senderStatus').textContent='';
    personal=frame?.mode==='personal';
    number=personal && phone.test(frame.number)?frame.number:'';
    $('savePhotoContact').hidden=!number;
  }
  function buttons(){
    $('saveSenderName').disabled=saving || !name.value.trim() || name.value.trim()===active?.name;
    $('stopSender').disabled=$('closeSender').disabled=name.disabled=saving;
  }
  function open(entry){
    if(!personal || saving || dialog.open || section!=='people')return;
    active=entry;
    $('senderHeading').textContent=name.value=entry.name;
    $('senderNumber').textContent=entry.number;
    $('stepsStatus').textContent='Review the draft in Messages before sending.';
    const instructions='You can send photos to our Framelee! Text a picture to '+number+
      ' from this phone. Add a short caption if you like. Private screens can show your photos. '+
      'Ask me for a private review link to choose what to share on family TV apps. '+
      'Text FRAMELEE OFF to the frame to stop sharing linked photos. Read framelee.com/help#family-tv-sharing.';
    $('senderInstructions').textContent=instructions;
    const draft=$('senderDraft');
    draft.closest('section').hidden=!number || !phone.test(entry.number);
    if(!draft.closest('section').hidden)draft.href=messagesDraft(entry.number,instructions);
    buttons();
    dialog.showModal();
  }
  function manage(entry){
    const edit=button('Manage',()=>open(entry));
    edit.setAttribute('aria-haspopup','dialog');
    edit.setAttribute('aria-label','Manage sender '+entry.name);
    contacts.set(entry.number,edit);
    return edit;
  }
  $('savePhotoContact').onclick=()=>{
    if(!number)return;
    // Keep all editable names out of the vCard and the downloaded filename.
    const suffix=number.slice(-4);
    const lines=['BEGIN:VCARD','VERSION:3.0','N:Framelee;Photos '+suffix+';;;',
      'FN:Framelee Photos '+suffix,'TEL;TYPE=CELL:'+number,'END:VCARD',''];
    const url=URL.createObjectURL(new Blob([lines.join('\r\n')],{type:'text/vcard;charset=utf-8'}));
    const link=node('a');
    link.href=url;
    link.download='Framelee-'+suffix+'.vcf';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(()=>URL.revokeObjectURL(url),60000);
    $('copyStatus').textContent='Open the contact file on your phone and choose Save.';
  };
  $('shareSteps').onclick=async()=>{
    const target=active;
    try{
      await navigator.clipboard.writeText($('senderInstructions').textContent);
      if(active===target)$('stepsStatus').textContent='Photo instructions copied.';
    }catch{
      if(active===target)$('stepsStatus').textContent='Select the instructions above and copy them manually.';
    }
  };
  $('closeSender').onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(saving)e.preventDefault();};
  dialog.onclose=()=>{if(!dialog.open)empty();};
  name.oninput=buttons;

  async function change(remove){
    if(!active || saving || (!remove && $('saveSenderName').disabled))return;
    const entry=active;
    if(remove && !confirm('Stop accepting new photos from '+entry.name+' ('+entry.number+')? They’ll lose access to earlier choices. Existing photos and sharing choices will stay in place.'))return;
    const body={number:entry.number, previous:entry.name, name:remove?entry.name:name.value.trim()};
    $('senderError').textContent='';
    saving=true;
    buttons();
    try{
      await api(remove?'/senders/remove':'/senders',remove?'POST':'PATCH',body);
    }catch(e){
      if(active===entry)$('senderError').textContent=e.message;
      return;
    }finally{
      saving=false;
      buttons();
    }
    if(active!==entry)return;
    dialog.close();
    try{
      await refresh();
      if(!personal)return;
      $('senderStatus').textContent=remove?'Sender removed. Existing photos and sharing choices are unchanged.':
        'Name updated for future photos. Send a new invitation for a new review.';
      (contacts.get(entry.number) || $('reloadHomes')).focus();
    }catch(e){error(e);}
  }
  $('senderForm').onsubmit=e=>{e.preventDefault();change(false);};
  $('stopSender').onclick=()=>change(true);
  return {setup,manage,added:phone=>contacts.get(phone)?.click()};
}
