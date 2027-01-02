// Administrator-only tools for a signed-in operator. The API is authoritative.
// On a role or customer change retire every pending read, modal and private draft.
function frameAdminDesk(){
  const tabs=['Overview','Customers','Costs','Messaging','Activity','Enroll'];
  const root=$('admDesk'), confirmBox=$('admConfirm');
  const costs=typeof frameCosts==='function'?frameCosts():null;
  const currency=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
  const integer=new Intl.NumberFormat('en-US');
  const money=n=>Number.isFinite(n)?currency.format(n):'Unknown';
  const amount=n=>Number.isFinite(n)?integer.format(n):'Unknown';
  const stamp=n=>n?new Date(n*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'No check-in yet';
  const names={free:'Free',family_plus:'Family Plus',business:'Business'};
  const plan=p=>names[p] || 'Plan unavailable';
  const mode=h=>!h.available?'Gallery unavailable':h.mode==='personal'?'Personal':'Business';
  const status=h=>h.held?'Sign-in on hold':h.registered?'Registered':h.invitation;
  const chip=(label,style='')=>node('span',label,'admChip '+style);
  const grid=()=>node('div',null,'admGrid');
  const path=id=>'/admin/customers/'+encodeURIComponent(id);
  let account=null, view='Overview', homes=null, service, balance, tickets, warnings=[];
  let selected='', customer=null, pending=null, generation=0, directoryRun=0, detailRun=0, logRun=0;
  let draft='', busy=false, before=null, previousFocus=null, sessionRun=0;
  const active=()=>!!account && admin && profile.context==='admin' && !leaving;
  const messages=typeof frameMessaging==='function' && $('admMessaging')?frameMessaging(()=>active() && view==='Messaging'):null;
  if(!messages)tabs.splice(tabs.indexOf('Messaging'),1);
  function control(text,fn,cls='plain'){
    const btn=node('button',text,cls);
    btn.type='button';
    btn.onclick=()=>{if(active())fn(btn);};
    return btn;
  }
  function metric(value,caption){
    const result=node('div',null,'admValue');
    result.append(node('strong',value),node('span',caption));
    return result;
  }
  function line(label,value){
    const el=node('div',null,'admLine');
    el.append(node('span',label),node('strong',value));
    return el;
  }
  function card(title){
    const el=node('section',null,'panel admCard');
    el.append(node('h3',title));
    return el;
  }
  function toolbar(...actions){
    const el=node('div',null,'admActions');
    el.append(...actions);
    return el;
  }
  function openPanel(id){
    if(!active())return;
    if(view==='Enroll' && id!=='inventory')navigate('Overview');
    const el=$(id);
    el.open=true;
    el.querySelector('summary').focus({preventScroll:true});
    el.scrollIntoView({block:'start'});
  }
  function closeConfirm(){
    pending=null;
    if(confirmBox.open)confirmBox.close();
    for(const id of ['admPrompt','admTarget','admImpact','admApply'])$(id).textContent='';
  }
  function clearSelection(){
    ++detailRun;
    closeConfirm();
    customer=null;
    selected='';
    draft='';
    busy=false;
    $('admReturn').disabled=false;
    $('admDirectory').hidden=false;
    $('admRecord').hidden=true;
    $('admDetail').replaceChildren();
    $('admDetail').inert=false;
    $('admFeedback').textContent='';
    $('admReloadOne').disabled=false;
  }
  function reset(){
    ++generation;
    ++sessionRun;
    $('admSession').open=false;
    $('admSessionSummary').textContent=$('admExpires').textContent='';
    $('admShorten').disabled=false;
    ++directoryRun;
    ++logRun;
    account=homes=before=previousFocus=null;
    service=balance=tickets=undefined;
    warnings=[];
    clearSelection();
    costs?.reset();
    messages?.reset();
    $('admFind').value='';
    $('admStatus').value='all';
    $('admReload').disabled=$('admRefresh').disabled=$('admLogReload').disabled=false;
    for(const id of ['admService','admAlerts','admSpend','admAdoption','admList','admMatches',
                     'admHistory','admLogStatus','admScope'])$(id).replaceChildren();
    root.hidden=true;
    root.dataset.view=view='Overview';
    $('admMore').hidden=true;
  }
  function navigate(tab,focus=false){
    if(!active())return;
    root.dataset.view=view=tab;
    for(const name of tabs){
      $('adm'+name+'Tab').setAttribute('aria-pressed',name===tab);
      if(name!=='Enroll')$('adm'+name).hidden=name!==tab;
    }
    if(tab==='Messaging')messages?.load();
    else messages?.reset();
    if(tab==='Activity')historyPage();
    if(tab==='Customers' && !selected && homes===undefined)loadDirectory();
    if(focus){
      $('adm'+tab+'Tab').focus({preventScroll:true});
      $('admNav').scrollIntoView({block:'start'});
    }
  }
  function enroll(){
    navigate('Enroll');
    $('people').hidden=false;
    $('inventory').hidden=false;
  }
  for(const tab of tabs)$('adm'+tab+'Tab').onclick=()=>navigate(tab);

  function overview(){
    if(!active())return;
    const adoption=$('admAdoption'), spend=$('admSpend'), health=$('admService');
    const alerts=[];
    const notify=(text,btn,fn)=>alerts.push(toolbar(node('span',text),control(btn,fn)));
    const detail=msg=>notify(msg,'Check service',()=>openPanel('serviceHealth'));
    const ledger=msg=>notify(msg,'Review costs',()=>navigate('Costs',true));
    const inspect=(msg,filter)=>notify(msg,'View customers',()=>browse(filter));
    if(homes){
      const registered=homes.filter(h=>h.registered).length;
      const protectedCount=homes.filter(h=>h.grandfathered).length;
      const held=homes.filter(h=>h.held).length;
      const pendingCount=homes.filter(h=>!h.registered && !h.original).length;
      const inactive=homes.filter(h=>!h.available).length;
      const plansKnown=homes.every(h=>h.plan);
      const bar=node('div',null,'admCapacity');
      bar.setAttribute('aria-hidden','true');
      for(let slot=0;slot<account.limit;slot++)bar.append(node('span',null,slot<homes.length?'used':''));
      adoption.replaceChildren(metric(amount(homes.length)+' / '+account.limit,'frames enrolled'),bar,
        line('Owners with email sign-in',amount(registered)),line('Permanent complimentary access',plansKnown?amount(protectedCount):'Unknown'));
      const plans=node('div',null,'admFoot');
      for(const [key,label] of Object.entries(names)){
        plans.append(control(label+' · '+homes.filter(h=>h.plan===key).length,()=>browse('plan-'+key),'admChip'));
      }
      if(!plansKnown){
        plans.append(chip('Incomplete','warn'));
        notify('Check household plans before making changes.','Review plans',()=>openPanel('planAdmin'));
      }
      adoption.append(plans);
      if(held)inspect(countLabel(held,'owner')+' on sign-in hold.','held');
      if(inactive)inspect(inactive+(inactive===1?' gallery':' galleries')+' unavailable.','unavailable');
      if(pendingCount)inspect(countLabel(pendingCount,'owner')+' awaiting email setup.','waiting');
      if(homes.some(h=>h.paused))inspect('One or more TVs are paused.','paused');
    }else adoption.textContent=homes===null?'Reading households…':'Customer totals unavailable. Refresh to retry.';
    if(balance){
      const b=balance, month=new Date(b.month+'-01T00:00:00Z').toLocaleDateString('en-US',{month:'short',year:'numeric',timeZone:'UTC'});
      const label=month+' UTC · '+(b.partial?(b.estimated?'partial estimate':'partial'):b.estimated?'estimated':'recorded');
      const cost=metric(money(b.total),label);
      if(b.budget>0 && Number.isFinite(b.total)){
        const meter=node('progress');
        meter.max=b.budget;
        meter.value=Math.min(b.total,b.budget);
        meter.setAttribute('aria-label','Tracked costs against monthly budget');
        cost.append(meter);
      }
      spend.replaceChildren(cost,line('Monthly budget',money(b.budget)),line('Telnyx balance',money(b.balance)));
      if(b.updated_at)spend.append(node('p','Balance checked '+stamp(b.updated_at),'hint'));
      for(const warning of b.alerts)ledger(warning);
    }else{
      spend.textContent=balance===null?'Current costs unavailable.':'Checking costs…';
      if(balance===null)ledger('Couldn’t load this month’s costs.');
    }
    if(tickets?.open)notify(countLabel(tickets.open,'open request')+' in the inbox.','Open inbox',()=>openPanel('inquiryPanel'));
    if(tickets===null)notify('Inbox status is unavailable.','Open inbox',()=>openPanel('inquiryPanel'));
    if(homes===undefined)inspect('Customer status is unavailable.','all');
    if(service){
      const ready=service.frames.filter(f=>f.status==='ok');
      const recent=ready.reduce((n,f)=>n+f.screens.recent,0);
      const free=service.storage.free;
      const marker=service.snapshots.latest_at;
      health.replaceChildren(
        line('TVs seen in '+service.recent_seconds/60+' min',amount(recent)+(ready.length===service.frames.length?'':' · partial')),
        line('Volume free',free==null?'Unknown':(free/1073741824).toFixed(2)+' GB'),
        line('Spare lines on profile',balance?.spares==null?'Unchecked':amount(balance.spares)),
        line('Local snapshot marker',marker?stamp(marker):'None found'),
        node('p','A marker alone cannot verify a backup. Keep an encrypted copy off this volume and rehearse a restore.','hint'));
      for(const warning of warnings)detail(warning);
      if(marker && service.sampled_at-marker>7*86400)detail('Latest local snapshot marker is over a week old.');
    }else{
      health.textContent=service===null?'Service status unavailable.':'Checking service…';
      if(service===null)detail('Service health could not be checked.');
    }
    const checking=homes===null || [service,tickets,balance].includes(undefined);
    $('admAlerts').replaceChildren(...(alerts.length?alerts:[node('p',checking?'Checking your service…':'No alerts from the latest checks.')]));
  }
  function onHealth(data,alerts=[]){
    if(!active())return;
    service=data;
    warnings=alerts;
    overview();
  }
  function onInbox(data){
    if(!active())return;
    tickets=data;
    overview();
  }
  function readCosts(){
    const version=generation;
    if(!costs){balance=null;overview();return;}
    costs.setup(account,summary=>{if(active() && version===generation){balance=summary;overview();}});
  }
  function setup(a){
    if(a.role!=='admin')return reset();
    ++generation;
    account=a;
    root.hidden=false;
    if(selected)clearSelection();
    navigate(view);
    loadDirectory();
    readCosts();
    sessionInfo();
    overview();
  }
  async function sessionInfo(limit=false){
    if(!active())return;
    if(limit && !confirm('End this administrator login in this browser in 15 minutes or sooner? Other browsers and TVs will stay connected.'))return;
    const run=++sessionRun;
    const button=$('admShorten');
    button.disabled=true;
    $('admSettings').textContent=profile.email?'Review account settings':'Set up an email login';
    try{
      if(limit)await adminRequest('/security/admin/shorten','POST');
      if(run!==sessionRun || !active())return;
      const data=await adminRequest('/security');
      if(run!==sessionRun || !active())return;
      const others=data.other_sessions?countLabel(data.other_sessions,'other browser session')+' active':'Only this browser is signed in';
      $('admSessionSummary').textContent=others;
      $('admExpires').textContent=others+'. This session ends '+stamp(data.expires)+'.';
      button.disabled=data.expires<=Date.now()/1000+900;
      button.textContent=button.disabled?'Ends within 15 minutes':'Limit to 15 minutes';
    }catch{
      if(run!==sessionRun || !active())return;
      $('admSessionSummary').textContent='Check session';
      $('admExpires').textContent='Session timing unavailable. Sign out before leaving this computer.';
    }
  }
  $('admSession').ontoggle=()=>{if($('admSession').open)sessionInfo();};
  $('admShorten').onclick=()=>sessionInfo(true);
  $('admSettings').onclick=()=>{
    if(!active())return;
    if(profile.email)$('securityButton').click();
    else{$('signup').open=true;$('email').focus();}
  };
  $('admRefresh').onclick=()=>{
    if(!active())return;
    loadDirectory();
    inbox.setup(account);
    operations.setup(account);
    sessionInfo();
    readCosts();
  };
  $('admBrowse').onclick=()=>browse('all');
  $('admLedger').onclick=()=>navigate('Costs',true);
  $('admCheck').onclick=()=>openPanel('serviceHealth');
  $('admInbox').onclick=()=>openPanel('inquiryPanel');
  $('admPlans').onclick=()=>openPanel('planAdmin');
  $('admNumbers').onclick=()=>{enroll();openPanel('inventory');};
  // Always bind an action to its household ID. Display names may be identical.
  function browse(filter){
    if(!active() || busy)return;
    clearSelection();
    $('admFind').value='';
    $('admStatus').value=filter;
    navigate('Customers',true);
    directory();
  }
  function matches(h){
    const filter=$('admStatus').value, search=$('admFind').value.trim().toLowerCase();
    const digits=search.replace(/\D/g,'');
    const text=[h.name,h.number,h.email,h.id].filter(Boolean).join(' · ').toLowerCase();
    if(search && !text.includes(search) && !(digits && /^[+\s\d().-]+$/.test(search) && h.number.includes(digits)))return false;
    if(filter==='all')return true;
    if(filter.startsWith('plan-'))return h.plan===filter.slice(5);
    return {personal:h.mode==='personal',business:h.mode==='business',registered:h.registered,
      waiting:!h.registered && !h.original,held:h.held,paused:h.paused>0,
      unavailable:!h.available,legacy:h.grandfathered}[filter];
  }
  function directory(){
    const list=$('admList'), caption=$('admMatches');
    list.replaceChildren();
    if(!homes){
      caption.textContent=homes===null?'Reading customers…':'Customer list unavailable. Try refreshing.';
      return;
    }
    const filtered=homes.filter(matches);
    caption.textContent=!homes.length?'No customers enrolled yet.':!filtered.length?'No matches. Try another search or filter.':
      filtered.length+' of '+countLabel(homes.length,'household');
    for(const h of filtered){
      const row=node('article',null,'admRow');
      const identity=node('div'), state=node('div'), stats=node('div');
      identity.append(node('h3',h.name),node('p',h.number));
      if(h.email)identity.append(node('p',h.email));
      state.append(node('strong',mode(h)+' · '+plan(h.plan)),node('p',status(h),h.held?'admWarn':''));
      if(h.grandfathered)state.append(chip('Grandfathered'));
      stats.append(node('strong',countLabel(h.paired,'paired TV')),node('p',
        h.available?countLabel(h.photos,'photo')+(h.paused?' · '+h.paused+' paused':''):'Check service health'));
      const open=control('View customer',btn=>{
        previousFocus=btn;
        readCustomer(h.id,true);
      },'outline');
      open.setAttribute('aria-label','View '+h.name+' · '+h.number);
      row.append(identity,state,stats,open);
      list.append(row);
    }
  }
  function updateScope(){
    const filter=$('admScope'), last=filter.value;
    filter.replaceChildren(new Option('All activity',''));
    for(const h of homes || account.homes)filter.add(new Option(h.name+' · '+h.number,h.id));
    if(Array.from(filter.options).some(o=>o.value===last))filter.value=last;
  }
  function syncEnrollment(){
    if(!homes)return;
    const current=new Map(homes.map(h=>[h.id,h]));
    for(const entry of account.homes){
      const latest=current.get(entry.id);
      if(!latest)continue;
      entry.held=latest.held;
      entry.registered=latest.registered;
    }
    for(const row of $('list').children){
      const h=current.get(row.dataset.home);
      if(!h || h.original)continue;
      const state=row.querySelector('.inviteState'), prepare=row.querySelector('[data-invite]');
      const contact=account.homes.find(entry=>entry.id===h.id)?.invitation?.cell;
      if(state)state.textContent=h.held?'Sign-in on hold':h.invitation+(contact?' · '+contact:'');
      if(prepare)prepare.hidden=h.held || h.registered;
    }
  }
  function syncMetrics(){
    if(!homes)return;
    const complete=homes.every(h=>h.available);
    const sum=k=>homes.reduce((total,h)=>total+(h[k] || 0),0);
    const metrics=[complete?sum('photos'):'Unknown',complete?(sum('size')/1048576).toFixed(1)+' MB':'Unknown',
      sum('paired'),complete?sum('queued')+sum('pending'):'Unknown'];
    $('adminStats').querySelectorAll('#metrics strong').forEach((el,i)=>{el.textContent=metrics[i];});
    const modes=['personal','business'].map(k=>homes.filter(h=>h.mode===k).length);
    const offline=homes.length-modes[0]-modes[1];
    $('summary').textContent=homes.length+' of '+account.limit+' frames enrolled · '+modes[0]+' Personal · '+modes[1]+' Business'+
      (offline?' · '+offline+' unavailable':'');
    $('enrollJump').hidden=homes.length>=account.limit;
  }
  function planChanged(id){
    if(!active())return;
    loadDirectory();
    if(id===selected && !busy)readCustomer(id);
  }
  async function loadDirectory(){
    if(!active())return;
    const job=++directoryRun;
    $('admReload').disabled=$('admRefresh').disabled=true;
    if(!homes)homes=null;
    directory();
    try{
      const result=await adminRequest('/admin/customers');
      if(job!==directoryRun || !active())return;
      homes=result.homes;
      syncEnrollment();
      syncMetrics();
    }catch{
      if(job!==directoryRun || !active())return;
      homes=undefined;
    }finally{
      if(job===directoryRun && active()){
        $('admReload').disabled=$('admRefresh').disabled=false;
        updateScope();
        directory();
        overview();
      }
    }
  }
  $('admFind').oninput=$('admStatus').onchange=directory;
  $('admReload').onclick=loadDirectory;
  $('admReturn').onclick=()=>{
    if(busy)return;
    clearSelection();
    if(previousFocus?.isConnected)previousFocus.focus();
    else $('admFind').focus();
  };
  $('admReloadOne').onclick=()=>{if(selected && !busy)readCustomer(selected,true);};

  // Keep the editor and feedback for the right household, even after a slow response.
  function flash(text,failed=false){
    $('admFeedback').textContent=text;
    $('admFeedback').classList.toggle('admWarn',failed);
  }
  async function readCustomer(id,focus=false,message='',noteSaved=false){
    if(!active() || busy)return;
    const job=++detailRun;
    // The editor may be missing after a failed refresh. Keep the same customer's draft in memory.
    draft=noteSaved || selected!==id?'':($('admNote')?.value ?? draft);
    selected=id;
    customer=null;
    const panel=$('admDetail');
    panel.replaceChildren();
    $('admDirectory').hidden=true;
    $('admRecord').hidden=false;
    $('admReloadOne').disabled=true;
    flash('Reading customer…');
    if(focus)$('admReturn').focus();
    try{
      const h=await adminRequest(path(id));
      if(job!==detailRun || !active() || h.id!==id)return;
      customer=h;
      renderCustomer(h);
      $('admNote').value=draft;
      flash(message);
      if(focus && view==='Customers')$('admIdentity').focus();
    }catch{
      if(job!==detailRun || !active())return;
      customer=null;
      panel.replaceChildren();
      flash((message?message+' ':'')+'Couldn’t read this customer. Try refreshing.',true);
    }finally{
      if(job===detailRun)$('admReloadOne').disabled=false;
    }
  }
  function ask(h,action,impact,url,body,done,tv=''){
    if(!active() || customer!==h || busy || confirmBox.open)return;
    pending={h,url,body,done};
    $('admPrompt').textContent=action+'?';
    $('admTarget').textContent=[h.name,h.number,tv].filter(Boolean).join(' · ');
    $('admImpact').textContent=impact;
    $('admApply').textContent=action;
    confirmBox.showModal();
  }
  $('admCancel').onclick=closeConfirm;
  confirmBox.oncancel=event=>{event.preventDefault();closeConfirm();};
  $('admApply').onclick=()=>{
    if(!pending || !confirmBox.open)return;
    const change=pending;
    closeConfirm();
    save(change);
  };
  async function save({h,url,body,done},method='PUT'){
    if(!active() || customer!==h || busy)return;
    const job=detailRun;
    busy=true;
    $('admReturn').disabled=$('admDetail').inert=$('admReloadOne').disabled=true;
    flash('Saving…');
    $('admFeedback').focus({preventScroll:true});
    try{
      await adminRequest(path(h.id)+url,method,body);
      if(job!==detailRun || !active())return;
      $('admReturn').disabled=busy=false;
      loadDirectory();
      if(view==='Activity')historyPage();
      await readCustomer(h.id,false,done,method==='POST');
    }catch(e){
      if(job!==detailRun || !active())return;
      const message=e.status===409?'This record changed. Review the latest details before trying again.':
        'Couldn’t confirm the change. Refresh this customer before retrying.';
      if(e.status===409){
        $('admReturn').disabled=busy=false;
        await readCustomer(h.id,false,message);
      }else flash(message,true);
    }finally{
      if(job===detailRun){
        busy=false;
        $('admReturn').disabled=$('admReloadOne').disabled=false;
      }
      if(job===detailRun || !busy)$('admDetail').inert=false;
    }
  }
  function renderCustomer(h){
    const panel=$('admDetail');
    panel.inert=false;
    const head=node('div',null,'admHead'), title=node('h2',h.name);
    title.id='admIdentity';
    title.tabIndex=-1;
    head.append(title,chip(mode(h),h.available?'':'warn'));
    const top=grid(), signIn=card('Owner access'), usage=card('Plan & usage');
    signIn.append(line('Text photos to',h.number),line('Owner email',h.email || 'No email on file'),
      line('Sign-in',status(h)),line('Household ID',h.id));
    if(!h.original){
      const hold=h.held?'Restore sign-in':'Hold sign-in', actions=toolbar();
      if(h.registered && !h.held)actions.append(control('Help owner sign in',()=>access.open(h),'outline'));
      else if(!h.held && h.available)actions.append(control('Prepare invitation',()=>inviteCustomer(h),'outline'));
      const toggle=control(hold,()=>ask(h,hold,h.held?
        'The owner can sign in again with their saved credentials. Previous sessions stay signed out.':
        'This signs the owner out and blocks sign-in, activation and recovery. Paired TVs, staff access and incoming photos keep working.',
        '/hold',{held:!h.held,revision:h.revision_hold},h.held?'Sign-in restored. The owner can sign in again.':'Sign-in is on hold. TVs and incoming photos are unchanged.'));
      toggle.setAttribute('aria-haspopup','dialog');
      actions.append(toggle);
      signIn.append(actions);
    }else signIn.append(node('p','The original family is protected. Manage your login in Account settings.','hint'));
    usage.append(line('Current plan',plan(h.plan)),line('Active gallery',h.photos==null?'Unavailable':countLabel(h.photos,'photo')),
      line('Gallery size',h.size==null?'Unknown':(h.size/1048576).toFixed(1)+' MB'),
      line('Approved for Amazon',amount(h.amazon_approved)),line('Queued for delivery',amount(h.queued)));
    if(h.mode==='business')usage.append(line('Awaiting review',amount(h.pending)));
    usage.append(node('p',h.grandfathered?'Permanent complimentary access. Changes keep that protection.':'Billing is off. Plans never interrupt a frame.','hint'));
    usage.append(toolbar(control('Manage plan',()=>{openPanel('planAdmin');plans?.focusHome(h.id);}),
      control('Activity',()=>{updateScope();$('admScope').value=h.id;navigate('Activity',true);})));
    if(h.grant_history?.length){
      const history=node('details');
      history.append(node('summary','Recent plan changes'));
      for(const change of h.grant_history)history.append(line(stamp(change.changed),plan(change.previous)+' → '+plan(change.plan)));
      usage.append(history);
    }
    top.append(signIn,usage);
    const screens=card('TVs & playback');
    screens.id='admScreens';
    if(!h.available)screens.append(node('p','Gallery unavailable. Playback settings cannot be checked.','admWarn'),
      control('Check service',()=>openPanel('serviceHealth')));
    if(!h.screens.length)screens.append(node('p','No TVs connected yet.'));
    for(const s of h.screens)screens.append(screenRow(h,s));
    if(h.screens.length)screens.append(node('p','Changes apply on the next check-in. An offline TV may keep the last photo on screen.','hint'));
    const bottom=grid();
    bottom.append(notesPanel(h),supportPanel(h));
    panel.replaceChildren(head,top,screens,bottom);
  }
  function inviteCustomer(h){
    const entry=account.homes.find(row=>row.id===h.id);
    const button=Array.from($('list').querySelectorAll('button[data-invite]')).find(btn=>btn.dataset.invite===h.id);
    if(!entry || !button){
      flash('Refresh the enrollment list to check this invitation.',true);
      return;
    }
    enroll();
    button.click();
  }
  function screenRow(h,s){
    const row=node('article',null,'admRow admScreen'), text=node('div'), info=node('div');
    const name=s.name || 'TV';
    text.append(node('h4',name),node('p',[s.channel,s.platform].filter(Boolean).join(' · ')),
      node('p',s.seen?'Last seen '+stamp(s.seen):'No check-in yet'));
    const restrictions=[s.admin_paused?'Administrator pause':'',s.owner_paused?'Owner pause':'',s.all_paused?'All TVs paused':''].filter(Boolean);
    const message=restrictions.join(' · ') || s.reason || 'Ready for playback';
    info.append(node('strong',message,restrictions.length || s.reason?'admWarn':'admGood'));
    if(s.eligible!=null)info.append(node('p',countLabel(s.eligible,'eligible slide')+' · '+
      (s.audience==='follow'?'Follows gallery':s.audience==='business'?'Business only':'Personal only')));
    if(s.quiet)info.append(node('p','Quiet hours '+s.quiet.start+' – '+s.quiet.end+' · '+s.quiet.zone));
    row.append(text,info);
    if(s.can_pause){
      const action=s.admin_paused?'Resume this TV':'Pause this TV';
      const button=control(action,()=>ask(h,action,s.admin_paused?
        'Remove the administrator pause for this TV only. Owner settings and quiet hours still apply.':
        'Only this TV will pause on its next check-in. It stays paired. Other TVs and incoming photos are unaffected.',
        '/screens/'+encodeURIComponent(s.id),{paused:!s.admin_paused,revision:s.revision},
        s.admin_paused?'Administrator pause removed. Owner settings still apply.':'Paused this TV. It stays paired.',
        name+' · TV '+s.id.slice(-6)),'outline');
      button.setAttribute('aria-haspopup','dialog');
      text.append(node('p','TV '+s.id.slice(-6),'hint'));
      row.append(button);
    }else row.append(chip(s.channel==='Legacy'?'Older package':'Read only'));
    return row;
  }
  function notesPanel(h){
    const section=card('Private notes'), list=node('div'), form=node('form');
    const input=node('textarea'), caption=node('label','Add a support note');
    const submit=node('button','Save note','outline');
    list.id='admNotes';
    input.id='admNote';
    input.required=true;
    input.maxLength=800;
    input.rows=3;
    input.autocomplete='off';
    caption.append(input);
    submit.id='admSaveNote';
    form.append(caption,submit);
    form.onsubmit=event=>{
      event.preventDefault();
      if(!input.value.trim()){input.focus();return;}
      save({h,url:'/notes',body:{text:input.value.trim(),revision:h.revision},done:'Private note saved.'},'POST');
    };
    for(const note of h.notes){
      const entry=node('article');
      entry.append(node('small',stamp(note.created)),node('p',note.text));
      list.append(entry);
    }
    if(!h.notes.length)list.append(node('p','No notes yet.','hint'));
    section.append(node('p','Only administrators can read these. Leave out passwords, private codes and photo details.'),form,list);
    return section;
  }
  function supportPanel(h){
    const section=card('Support requests');
    if(!h.support.length){
      section.append(node('p',h.email?'No matching requests.':'An email login is needed to match requests.'),control('Open inbox',()=>openPanel('inquiryPanel')));
      return section;
    }
    section.append(node('p','Matches use the email supplied on a public form. Verify the sender before helping with access.'));
    for(const ticket of h.support){
      const link=control(ticket.reference,()=>{
        openPanel('inquiryPanel');
        inbox.find(ticket.reference);
      });
      section.append(toolbar(link,node('span',ticket.topic+' · '+ticket.state+' · '+stamp(ticket.updated))));
    }
    return section;
  }
  async function historyPage(more=false){
    if(!active())return;
    const run=++logRun, filter=$('admScope'), log=$('admHistory');
    const params=new URLSearchParams();
    if(filter.value)params.set('home',filter.value);
    if(more && before)params.set('before',before);
    if(!more)log.replaceChildren();
    $('admLogStatus').textContent='Reading activity…';
    $('admMore').hidden=$('admLogReload').disabled=true;
    try{
      const data=await adminRequest('/admin/history?'+params);
      if(run!==logRun || !active())return;
      const lookup=new Map((homes || account.homes).map(h=>[h.id,h]));
      for(const event of data.events){
        const row=node('article',null,'admLogRow'), label=node('div'), h=lookup.get(event.home);
        label.append(node('strong',event.kind));
        if(event.detail){
          const detail=['TV paused','TV resumed'].includes(event.kind)?'TV '+event.detail.slice(-6):event.detail;
          label.append(node('p',detail));
        }
        const subject=h?control(h.name+' · '+h.number,()=>{
          navigate('Customers',true);
          readCustomer(h.id,true);
        }):node('span',event.home?'Household':'Service');
        row.append(label,subject,node('time',stamp(event.at)));
        log.append(row);
        before=event.id;
      }
      $('admLogStatus').textContent=log.children.length?'':'No actions recorded yet.';
      $('admMore').hidden=!data.more;
    }catch{
      if(run===logRun)$('admLogStatus').textContent='Activity unavailable. Refresh to try again.';
    }finally{
      if(run===logRun)$('admLogReload').disabled=false;
    }
  }
  $('admLogReload').onclick=$('admScope').onchange=()=>historyPage();
  $('admMore').onclick=()=>historyPage(true);
  return {setup,reset,onHealth,onInbox,enroll,planChanged};
}
