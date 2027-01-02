function frameInbox(){
  const panel=$('inquiryPanel'), list=$('inboxList'), status=$('inboxStatus');
  const previous=$('prevRequests'), next=$('nextRequests');
  const kind=$('requestKind'), state=$('requestState'), reference=$('requestRef');
  const labels={personal:'Personal',business:'Business',both:'Undecided',account:'Account',photos:'Photos',
    tv:'TV help',venue:'Business help',privacy:'Privacy',other:'Other'};
  const states={new:'New',reviewing:'In review',invited:'Invited',closed:'Closed'};
  let page=1, revision=0, account=null, dirty=new Set();
  let marker='', polling=false;
  function reset(){
    ++revision;
    dirty.clear();
    account=null;
    panel.hidden=true;
    panel.open=false;
    list.replaceChildren();
    marker=status.textContent=$('newRequests').textContent=$('openRequests').textContent=reference.value='';
    $('inboxUpdate').hidden=true;
    previous.parentElement.hidden=true;
    page=1;
    state.value='open';
    kind.value='all';
  }
  function setup(a){
    if(a.role!=='admin')return reset();
    account=a;
    panel.hidden=false;
    if(!dirty.size)load();
  }
  function counts(data){
    if(typeof desk!=='undefined')desk?.onInbox(data);
    $('openRequests').textContent=data.open+' open'+(data.stored>=data.limit-20?' · Almost full':'');
    $('newRequests').textContent=data.new?'· '+data.new+' new':'';
  }
  async function check(){
    if(!account || !admin || document.hidden || polling)return;
    const job=revision;
    polling=true;
    try{
      const data=await api('/inquiries?summary=true');
      if(job!==revision || !account || !admin)return;
      counts(data);
      if(marker && marker!==data.revision)$('inboxUpdate').hidden=false;
    }catch{
      if(job===revision){
        $('openRequests').textContent='Refresh needed';
        if(typeof desk!=='undefined')desk?.onInbox(null);
      }
    }finally{polling=false;}
  }
  setInterval(check,60000);
  document.addEventListener('visibilitychange',check);
  async function load(){
    if(!account || !admin)return;
    const job=++revision;
    const params=new URLSearchParams({kind:kind.value,state:state.value,page,summary:!panel.open});
    if(/^[0-9a-f]{1,10}$/i.test(reference.value.trim()))params.set('reference',reference.value.trim());
    try{
      const data=await api('/inquiries?'+params);
      if(job!==revision || !account || !admin || dirty.size)return;
      counts(data);
      if(!panel.open || !data.items)return;
      marker=data.revision;
      $('inboxUpdate').hidden=true;
      if(page>data.pages){
        page=data.pages;
        return load();
      }
      list.replaceChildren();
      for(const row of data.items)list.append(ticket(row));
      previous.parentElement.hidden=data.pages<=1;
      $('pageRequests').textContent='Page '+page+' of '+data.pages;
      next.disabled=page>=data.pages;
      previous.disabled=page<=1;
      const shown=data.pages>1?data.items.length+' of '+countLabel(data.total,'request'):countLabel(data.total,'request');
      status.textContent=data.total?shown+' shown · '+data.stored+' of '+data.limit+' inbox spaces used.':'No requests here yet.';
    }catch(e){
      if(job===revision){
        if(typeof desk!=='undefined')desk?.onInbox(null);
        $('openRequests').textContent='Refresh needed';
        status.textContent=e.message;
      }
    }
  }
  function discardDrafts(except){
    if([...dirty].some(id=>id!==except) && !confirm('Discard unsaved changes to other requests?'))return false;
    dirty.clear();
    return true;
  }
  function ticket(row){
    const card=node('details',null,'ticket');
    const summary=node('summary',row.name);
    const topic=(row.kind==='access'?'Access · ':'Support · ')+labels[row.topic];
    const label=row.active?'Activated':states[row.state];
    summary.append(node('span',topic+' · '+label));
    const meta=node('div',null,'ticketDetails');
    const since=new Date(row.created*1000).toLocaleString();
    const email=node('a',row.email);
    email.href='mailto:'+encodeURIComponent(row.email).replace('%40','@')+'?subject='+encodeURIComponent('Framelee · '+row.reference);
    meta.append(email,node('p',since+' · '+row.reference,'hint'));
    const message=node('p',row.message||'No additional message.','ticketMessage');
    card.append(summary,meta,message);
    if(row.home){
      const frame=account.homes.find(h=>h.id===row.home);
      card.append(node('small','Linked frame · '+(frame?.name||'Existing frame')+' · '+(row.active?'Active':frame?.invitation?.state||'Invited')));
    }
    const labelNote=node('label','Private organizer note');
    const note=node('textarea',null,'ticketNote');
    note.value=row.note;
    note.maxLength=800;
    note.rows=2;
    labelNote.append(note);
    const bar=node('div',null,'ticketActions');
    const stateLabel=node('label','Status');
    const choice=node('select');
    for(const [id,text] of Object.entries(states)){
      if(id!=='invited'||row.state==='invited')choice.add(new Option(text,id,false,row.state===id));
    }
    stateLabel.append(choice);
    note.oninput=choice.onchange=()=>{
      if(note.value===row.note && choice.value===row.state)dirty.delete(row.id);
      else dirty.add(row.id);
    };
    const save=button('Save',async()=>{
      if(!discardDrafts(row.id))return;
      try{
        await api('/inquiries/'+row.id,'PUT',{state:choice.value,note:note.value,version:row.version});
      }catch(e){
        dirty.add(row.id);
        throw e;
      }
      await load();
    });
    save.className='outline';
    bar.append(stateLabel,save);
    if(row.kind==='access' && !row.home && row.state!=='closed'){
      if(account.homes.length<account.limit){
        const start=button('Prepare invitation',()=>{
          if(dirty.size)throw new Error('Save your changes before preparing an invitation.');
          prepareRequest(row);
        });
        start.className='';
        bar.append(start);
      }else card.append(node('p','The pilot is full. Keep this request on the waiting list.','hint'));
    }
    const discard=button('Delete request',async()=>{
      if(!confirm('Remove this request and its notes from the inbox? Any frame and account will be preserved.'))return;
      if(!discardDrafts(row.id))return;
      await api('/inquiries/'+row.id+'?version='+row.version,'DELETE');
      await load();
    });
    discard.classList.add('discard');
    bar.append(discard);
    card.append(labelNote,bar);
    return card;
  }
  function reload(target=1){
    if(!discardDrafts())return;
    page=target;
    return load();
  }
  panel.ontoggle=()=>{if(panel.open && !dirty.size)load();};
  kind.onchange=state.onchange=()=>reload();
  $('inboxReload').onclick=()=>{reference.value='';reload();};
  $('inboxSearch').onclick=()=>{
    if(reference.value && !/^[0-9a-f]{1,10}$/i.test(reference.value.trim())){
      status.textContent='Enter the reference printed on the receipt.';
      reference.focus();
      return;
    }
    if(reference.value.trim())kind.value=state.value='all';
    reload();
  };
  reference.onkeydown=event=>{if(event.key==='Enter')$('inboxSearch').click();};
  previous.onclick=()=>reload(page-1);
  next.onclick=()=>reload(page+1);
  function find(code){
    if(!account || !admin || !discardDrafts())return;
    reference.value=code;
    kind.value=state.value='all';
    page=1;
    load();
  }
  return {setup,reset,find};
}
