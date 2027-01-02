// Read only when an operator opens Messaging. Discard stale responses and drafts on exit.
function frameMessaging(active){
  let serial=0, data=null;
  const money=cents=>(cents/100).toLocaleString('en-US',{style:'currency',currency:'USD'});
  const ongoing=run=>active() && run===serial;
  const fields={paused:'smsPaused',receipts:'smsReceipts',invites:'smsInvites'};
  const path='/admin/messaging';
  function reset(){
    ++serial;
    data=null;
    $('smsData').hidden=true;
    $('smsRefresh').disabled=false;
    $('smsFields').disabled=true;
    $('smsForm').reset();
    for(const id of ['smsBadge','smsReason','smsOptIns','smsOptOuts','smsReserved','smsLimit','smsCounts',
                     'smsBlocked','smsEstimate','smsLimitsNote','smsExample','smsExampleNote','smsTemplate',
                     'smsNotice','smsSaved','smsHistory'])$(id).replaceChildren();
    $('smsMeter').value=0;
  }
  function preview(){
    const sample=data?.examples[$('smsTemplate').selectedIndex];
    if(!sample)return;
    $('smsExample').textContent=sample.text;
    $('smsExampleNote').textContent={
      'Opt-in confirmation':'Sent once after the subscriber texts FRAMELEE UPDATES from their own phone.',
      'Photo receipt':'One per accepted photo message. A gallery may still require review.',
      'One-time invitation':'Only with separate permission for this invitation. This sample link cannot activate an account.',
      'Help':'Requested with FRAMELEE HELP. Standard HELP, STOP and START replies are managed by the provider.'
    }[sample.kind] || '';
  }
  function draw(result){
    data=result;
    const {settings,month}=data;
    $('smsBadge').textContent=data.ready?'Available':!data.released?'Release locked':settings.paused?'Paused':'Unavailable';
    $('smsReason').textContent=!data.released
      ?'Automatic texts are off pending carrier approval and a separate release. Incoming photos still work. No messages are waiting to be sent.'
      :!data.configured?'Check the approved campaign, sending numbers and service configuration.'
      :settings.paused?'An administrator paused automatic texts. Incoming photos still work.'
      :data.ready?'Only eligible numbers and permitted service messages can send.':'Check the remaining budget and the selected message types.';
    $('smsOptIns').textContent=data.subscribed;
    $('smsOptOuts').textContent=data.stopped;
    $('smsReserved').textContent=money(month.reserved_cents);
    $('smsLimit').textContent='reserved of '+money(settings.cap_cents);
    $('smsMeter').max=Math.max(settings.cap_cents,1);
    $('smsMeter').value=month.reserved_cents;
    $('smsCounts').textContent=month.attempted+' · '+month.delivered;
    $('smsBlocked').textContent=month.failed+' · '+month.blocked;
    $('smsEstimate').textContent='Each attempted segment reserves '+money(data.cents_per_segment)+', even if delivery fails. For provider charges, see Costs.';
    for(const [key,id] of Object.entries(fields))$(id).checked=settings[key];
    $('smsBudget').value=(settings.cap_cents/100).toFixed(2);
    $('smsLimitsNote').textContent=(data.released?'':'Saving cannot unlock sending. ')+
      'Set $0 to block all system texts. The limit excludes incoming photos, line rental and carrier replies.';
    $('smsTemplate').replaceChildren(...data.examples.map(row=>new Option(row.kind,row.kind)));
    preview();
    const history=$('smsHistory');
    history.replaceChildren();
    if(!data.recent.length)history.append(node('p','No messaging activity yet.'));
    for(const row of data.recent){
      const el=node('div',null,'admLogRow');
      const item=node('div',row.kind);
      if(row.ending)item.append(node('small','••• ••• '+row.ending));
      const detail=node('div',row.status);
      if(row.detail)detail.append(node('small',row.detail));
      const time=node('time',new Date(row.at*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}));
      if(row.segments)time.append(node('small',money(row.cents)+' reserved'));
      el.append(item,detail,time);
      history.append(el);
    }
    $('smsData').hidden=false;
    $('smsFields').disabled=false;
    $('smsNotice').textContent='';
    $('autoText').disabled=!data.invitations;
    if(!data.invitations && $('delivery').value==='telnyx'){
      $('delivery').value='link';
      $('consent').checked=false;
      deliveryMode();
    }
  }
  async function load(){
    if(!active())return;
    reset();
    const run=serial;
    $('smsRefresh').disabled=true;
    $('smsNotice').textContent='Reading messaging settings…';
    try{
      const result=await adminRequest(path);
      if(ongoing(run))draw(result);
    }catch{
      if(ongoing(run))$('smsNotice').textContent='Couldn’t read messaging settings. Refresh to try again.';
    }finally{
      if(ongoing(run))$('smsRefresh').disabled=false;
    }
  }
  $('smsRefresh').onclick=load;
  $('smsTemplate').onchange=preview;
  $('smsForm').onsubmit=async e=>{
    e.preventDefault();
    if(!active() || !data || $('smsFields').disabled)return;
    const changes={version:data.settings.version,cap_cents:Math.round($('smsBudget').valueAsNumber*100)};
    for(const [key,id] of Object.entries(fields))changes[key]=$(id).checked;
    const run=++serial;
    $('smsFields').disabled=$('smsRefresh').disabled=true;
    $('smsSaved').textContent='Saving…';
    try{
      const result=await adminRequest(path,'PUT',changes);
      if(!ongoing(run))return;
      draw(result);
      $('smsSaved').textContent=result.ready?'Messaging settings saved.':'Settings saved. Automatic texts are off.';
    }catch(error){
      if(!ongoing(run))return;
      $('smsSaved').textContent='Couldn’t confirm your changes. Refresh status before trying again.';
    }finally{
      if(ongoing(run))$('smsRefresh').disabled=false;
    }
  };
  return {load,reset};
}
