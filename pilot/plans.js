// Optional household usage. A plan read must never hold up the gallery.
function framePlans(){
  let account=null, request=0, pending=null;
  const dialog=$('grantDialog'), select=$('nextPlan'), confirm=$('confirmPlan');
  const protection='This household keeps permanent complimentary access.';
  const comparison='The proposed amounts are for comparison only.';

  function clearDialog(){
    pending=null;
    if(dialog.open)dialog.close();
    select.replaceChildren();
    for(const id of ['grantHome','grantProtection','grantPreview'])$(id).textContent='';
  }
  function reset(){
    ++request;
    account=null;
    clearDialog();
    for(const id of ['householdPlan','planAdmin']){
      $(id).hidden=true;
      $(id).open=false;
    }
    for(const id of ['ownerPlanName','ownerProtection','ownerUsage','planAccess','planComparison','planOver','planStatus','planRows']){
      $(id).replaceChildren();
    }
  }
  function usage(p){
    const tvs=p.tvs==null?'TV count unavailable':countLabel(p.tvs,'paired TV');
    const photos=p.photos==null?'Photo count unavailable':countLabel(p.photos,'active photo');
    return tvs+' · '+photos;
  }
  function proposed(p){
    return 'Proposed for '+p.name+' · '+countLabel(p.proposed_tvs,'TV')+' · '+
      p.proposed_photos.toLocaleString('en-US')+' photos';
  }
  function above(p){
    return p.tvs>p.proposed_tvs || p.photos>p.proposed_photos;
  }
  function source(p){
    if(p.source==='administrator')return 'Assigned by an administrator';
    return p.grandfathered?'Included before Framelee 4.0':'Assigned at enrollment';
  }
  function showOwner(p){
    $('ownerPlanName').textContent=p?p.name:'Plan unavailable';
    $('ownerProtection').textContent=p?.grandfathered?'Grandfathered':'No charge';
    $('ownerUsage').textContent=p?usage(p):'';
    $('planAccess').textContent='No charge. Billing is off.'+(p && p.source!=='grandfathered'?' '+source(p)+'.':'');
    if(p?.grandfathered)$('planAccess').textContent+=' '+protection;
    $('planComparison').textContent=p?proposed(p):'Usage unavailable';
    $('planOver').textContent=!p?'Refresh usage to try again. Your gallery is still available.':
      above(p)?'You’re above a proposed amount. You can keep adding photos and pairing TVs at no charge.':
      comparison+' Going over won’t interrupt your frame.';
  }
  function showAdmin(data,homes){
    const plans=new Map(data.homes.map(p=>[p.home,p]));
    const ready=data.complete && homes.length===plans.size &&
      homes.every(home=>plans.has(home.id) && !plans.get(home.id).unavailable);
    $('planRows').replaceChildren();
    for(const home of homes){
      const p=plans.get(home.id);
      const row=node('article'), identity=node('div');
      row.dataset.home=home.id;
      identity.append(node('h3',home.name),node('p',home.number));
      row.append(identity);
      if(!p || p.unavailable){
        row.append(node('p','Plan unavailable.'));
      }else{
        const label=node('div'), counts=node('div');
        label.append(node('strong',p.name), node('p',source(p)));
        if(p.grandfathered)label.append(node('span','Grandfathered','planBadge'));
        counts.append(node('strong',usage(p)),node('p',proposed(p)));
        if(above(p))counts.append(node('p','Above proposed usage · no charge','planAbove'));
        row.append(label,counts);
        if(home.status==='unavailable' || p.photos==null){
          row.append(node('p','Gallery unavailable'));
        }else if(ready){
          const change=node('button','Change plan','outline');
          change.setAttribute('aria-haspopup','dialog');
          change.setAttribute('aria-label','Change plan for '+home.name);
          change.onclick=()=>openDialog(home,p,data.catalog);
          row.append(change);
        }
      }
      $('planRows').append(row);
    }
    if(!data.complete)return 'Plan records are incomplete. Compare them with a verified backup before enrolling households or changing plans.';
    return ready?'':'The household list changed. Refresh plans to continue.';
  }
  async function load(message='',homes=null){
    if(!account || dialog.open)return;
    const id=++request, overview=account.role==='admin';
    const reload=overview?$('reloadPlans'):$('refreshPlan');
    reload.disabled=true;
    try{
      // Setup already has a fresh account. On refresh, include enrollments
      // and changes in gallery availability made since the last dashboard load.
      if(overview && !homes){
        const latest=await api('/account');
        if(id!==request)return;
        homes=latest.homes;
      }
      const data=await api(overview?'/plans':'/plan');
      if(id!==request)return;
      if(overview){
        const warning=showAdmin(data,homes);
        $('planStatus').textContent=[message,warning].filter(Boolean).join(' ');
      }else showOwner(data);
    }catch{
      if(id!==request)return;
      if(overview){
        $('planRows').replaceChildren();
        $('planStatus').textContent=(message?message+' ':'')+'Plans unavailable. Try refreshing.';
      }else showOwner(null);
    }finally{
      if(id===request)reload.disabled=false;
    }
  }
  function setup(a){
    account=a;
    const overview=a.role==='admin';
    $('planAdmin').hidden=!overview;
    $('householdPlan').hidden=overview;
    if(!overview && !$('ownerPlanName').textContent)$('ownerPlanName').textContent='Checking…';
    load('',a.homes);
  }
  function openDialog(home,plan,catalog){
    if(!account || account.role!=='admin' || $('reloadPlans').disabled)return;
    pending={home,plan,catalog};
    $('grantHome').textContent=home.name+' · '+home.number;
    $('grantProtection').textContent=plan.grandfathered?protection:'';
    select.replaceChildren(...catalog.map(p=>new Option(p.name,p.plan)));
    select.value=plan.plan;
    select.disabled=$('cancelPlan').disabled=false;
    preview();
    dialog.showModal();
  }
  function preview(){
    const next=pending.catalog.find(p=>p.plan===select.value);
    confirm.disabled=!next || next.plan===pending.plan.plan;
    $('grantPreview').textContent=confirm.disabled?'Current plan · '+pending.plan.name:
      pending.plan.name+' → '+next.name+'. '+proposed(next)+'.';
  }
  select.onchange=preview;
  $('cancelPlan').onclick=clearDialog;
  dialog.oncancel=event=>{
    event.preventDefault();
    if(!$('cancelPlan').disabled)clearDialog();
  };
  $('grantForm').onsubmit=async event=>{
    event.preventDefault();
    if(!pending || confirm.disabled || !dialog.open)return;
    const job=pending, {home,plan}=job, choice=select.value;
    const label=select.selectedOptions[0].textContent;
    select.disabled=confirm.disabled=$('cancelPlan').disabled=true;
    let message;
    try{
      await api('/homes/'+encodeURIComponent(home.id)+'/plan','PUT',{plan:choice,revision:plan.revision});
      message=home.name+' now has '+label+'. No charge.';
    }catch(e){
      message=e.status===409?'The plan changed in another window. Review the latest plan before trying again.':
        'Couldn’t confirm the change. Check the current plan before trying again.';
    }
    if(job!==pending)return;
    clearDialog();
    $('planStatus').textContent=message;
    await load(message);
    if(typeof desk!=='undefined')desk?.planChanged(home.id);
    if(account?.role==='admin')$('reloadPlans').focus({preventScroll:true});
  };
  $('refreshPlan').onclick=$('reloadPlans').onclick=()=>load();
  function check(){
    if(account?.role==='owner' && !$('refreshPlan').disabled)load();
  }
  function focusHome(id){
    if(account?.role!=='admin')return;
    const row=Array.from($('planRows').children).find(row=>row.dataset.home===id);
    if(!row)return;
    row.tabIndex=-1;
    (row.querySelector('button')||row).focus();
    row.scrollIntoView({block:'center'});
  }
  return {setup,reset,check,focusHome};
}
