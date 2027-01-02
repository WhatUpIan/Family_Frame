// All amounts in this view are operator records, never customer charges.
function frameCosts(){
  let active=false, version=0, report=null, publish=null, editing=null;
  const dialog=$('costDialog'), form=$('costForm'), select=$('costMonth');
  const fields={line:'costLine',part:'costPart',carrier:'costCarrier',hosting:'costHosting',
    budget:'costBudget',reserve:'costReserve'};
  const kinds={lines:'Lines · monthly total',messaging:'Messaging · monthly total',hosting:'Hosting · monthly total',
    one_off:'One-off expense',processing:'Processing fee',funding:'Top-up',credit:'Account credit'};
  const sources={receipt:'Confirmed total',estimate:'Estimate',telnyx:'Telnyx account',unknown:'Missing'};
  const statuses={unchecked:'Not checked',unconfigured:'Not configured',timeout:'Timed out',denied:'Access denied',
    limited:'Rate limited',unavailable:'Unavailable',mismatch:'Check line assignments and profile',
    invalid:'Unrecognized result',currency:'Unsupported currency',not_started:'Month just started'};
  const gaps={lines:'Line rental',messaging:'Messaging',hosting:'Hosting',inventory:'Eligible line count',
    carrier:'Carrier fees',coverage:'Message coverage',stale:'Updated Telnyx usage'};
  const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:6});
  const usd=n=>n==null?'Unknown':dollars.format(n);
  const month=value=>new Date(value+'-01T00:00:00Z').toLocaleString('en-US',{month:'short',year:'numeric',timeZone:'UTC'});
  const day=value=>new Date(value*1000).toISOString().slice(0,10);
  const time=value=>new Date(value*1000).toISOString().slice(0,16).replace('T',' ')+' UTC';
  const count=(n,label)=>n.toLocaleString('en-US')+' '+label+(n===1?'':'s');
  const detail=(title,sub)=>{
    const box=node('div');
    box.append(node('strong',title));
    if(sub)box.append(node('p',sub));
    return box;
  };
  function row(left,right){
    const line=node('div',null,'costRow');
    line.append(typeof left==='string'?node('span',left):left, typeof right==='string'?node('strong',right):right);
    return line;
  }
  function closeEditor(){
    editing=null;
    if(dialog.open)dialog.close();
    form.reset();
    $('costReceipts').replaceChildren();
    $('costDialogTitle').textContent=$('costProblem').textContent='';
    $('costSave').disabled=$('costCancel').disabled=$('costFields').disabled=false;
    $('costSave').textContent='Save month';
  }
  function clear(){
    report=null;
    closeEditor();
    select.replaceChildren();
    $('costReport').hidden=true;
    for(const id of ['costStatus','costBudgetSummary','costAccount','costCompare','costGaps',
      'costUsageTitle','costLedger','costAssumption','costHomes'])$(id).replaceChildren();
  }
  function reset(){
    ++version;
    active=false;
    publish=null;
    $('costView').hidden=true;
    clear();
  }
  function busy(loading){
    $('costRefresh').disabled=$('costReload').disabled=loading;
    select.disabled=$('costRecord').disabled=$('costEdit').disabled=loading || !report;
  }
  function budget(selected){
    const box=$('costBudgetSummary'), settings=selected.book.settings;
    const labels=[month(selected.month),selected.partial?'Partial cost':'Tracked cost'];
    if(selected.estimated)labels.push('Includes estimates');
    box.replaceChildren(node('h3',labels.join(' · ')),node('strong',usd(selected.total),'costAmount'));
    if(selected.total!=null && settings.budget>0){
      const bar=node('progress');
      bar.max=settings.budget;
      bar.value=Math.min(settings.budget,selected.total);
      bar.setAttribute('aria-label','Monthly budget used');
      box.append(bar);
    }
    const remaining=selected.remaining;
    const label=remaining<0?'Over budget':selected.partial?'Left before missing costs':'Budget left';
    box.append(row('Monthly budget',usd(settings.budget)),
      row(label,remaining==null?'Unknown':usd(Math.abs(remaining))),
      row('Expenses from receipts',selected.confirmed==null?'None entered':usd(selected.confirmed)));
    const gap=$('costGaps');
    gap.replaceChildren();
    if(selected.gaps.length)gap.append(node('p','Missing or incomplete · '+selected.gaps.map(k=>gaps[k]).join(', '),'costWarning'));
    if(remaining!=null && remaining<=0)gap.append(node('p','Tracked costs have reached the budget.','costWarning'));
  }
  function account(){
    // The current balance and next renewal never belong to the comparison month.
    const box=$('costAccount'), current=report.months[0], s=report.summary;
    const {balance,inventory,messaging}=current.provider;
    box.replaceChildren(node('p',s.updated_at?'Last check · '+time(s.updated_at):'No saved check this month.'),
      row('Balance',statuses[balance.status] || usd(s.balance)),
      row('Eligible numbers',statuses[inventory.status] || count(s.eligible,'line')),
      row('Assigned now',count(current.assigned,'line')),
      row(s.spares==null && current.spares!=null?'Locally listed spares':'Eligible spares',
        current.spares==null?'Unknown':count(current.spares,'line')+' · '+usd(current.spare_cost)),
      row('Estimated line renewal',usd(s.renewal)),
      row('After renewal',usd(s.headroom)));
    if(inventory.status!=='ok')box.append(node('p','Line estimates use current assignments and any locally listed spares. Refresh to verify availability.','costHint'));
    if(messaging.status!=='ok')box.append(row('Account messaging',statuses[messaging.status]));
    if(s.eligible!=null && s.eligible!==current.assigned+s.spares)
      box.append(node('p','Some assigned lines are missing from the eligible list.','costWarning'));
    if(s.headroom!=null && s.headroom<current.book.settings.reserve)
      box.append(node('p','Renewal would leave less than the '+usd(current.book.settings.reserve)+' reserve.','costWarning'));
    if(s.balance!=null && report.sampled_at-s.updated_at>86400)
      box.append(node('p','The balance is over a day old. Refresh Telnyx before relying on it.','costWarning'));
  }
  function comparison(){
    const box=$('costCompare');
    box.replaceChildren();
    function pair(label,make){
      const line=node('div',null,'costMatch');
      line.append(node('span',label),...report.months.map(make));
      box.append(line);
    }
    pair('USD',m=>node('strong',month(m.month)));
    for(const [key,label] of Object.entries({lines:'Line rental',messaging:'Messaging',hosting:'Hosting'})){
      pair(label,m=>detail(usd(m[key].amount),sources[m[key].source]));
    }
    for(const [key,label] of Object.entries({one_off:'One-off expenses',processing:'Processing fees'})){
      pair(label,m=>node('strong',m[key]==null?'None entered':usd(m[key])));
    }
    pair('Tracked costs',m=>detail(usd(m.total),m.partial?'Partial':m.estimated?'Includes estimates':'Recorded'));
  }
  function selectedMonth(){
    if(!report)return;
    const selected=report.months.find(m=>m.month===select.value);
    if(!selected)return;
    budget(selected);
    const {book,usage,provider}=selected, settings=book.settings, meter=provider.messaging;
    $('costUsageTitle').textContent='Receipts · '+month(selected.month);
    const ledger=$('costLedger');
    ledger.replaceChildren(node('p',selected.saved_at?'Last saved · '+time(selected.saved_at):'No edits saved for this month.'));
    for(const entry of book.entries)
      ledger.append(row(detail(kinds[entry.kind],'Received '+entry.received),usd(entry.amount)));
    if(!book.entries.length)ledger.append(node('p','No receipts recorded. Add a monthly total, expense or account funding.','costHint'));
    if(meter.status==='ok'){
      ledger.append(row(detail('Telnyx account messaging',count(meter.records,'record')+' · checked '+time(meter.checked_at)),usd(meter.amount)));
      ledger.append(node('p','Provider window · '+time(meter.start)+' to '+time(meter.end)+' (exclusive, rounded to whole hours).'+
        (selected.messaging.source==='receipt'?' Your confirmed total replaces this amount.':''),'costHint'));
    }else ledger.append(row('Telnyx account messaging',statuses[meter.status]));
    const title=month(selected.month)+' · '+usage.reporting+' of '+usage.homes.length+' households reporting';
    const fees=settings.carrier==null?'carrier fees unknown':usd(settings.carrier)+' carrier fee';
    $('costAssumption').textContent=title+'. Estimates use '+usd(settings.part)+' per part, '+fees+
      ' and '+usd(settings.line)+' per line for a full month.';
    const homes=$('costHomes');
    homes.replaceChildren();
    if(!usage.homes.length)homes.append(node('p','No households yet.','costHint'));
    for(const h of usage.homes){
      const coverage=h.messages==null?'No coverage':h.partial?'Partial from '+day(h.since):'Tracking active';
      const ref=h.home==='original'?'Original household':'ID ending '+h.home.slice(-6);
      homes.append(row(detail(h.name,ref+' · '+coverage),
        detail(h.messages==null?'Unknown':count(h.messages,'message'),h.estimate==null?'':usd(h.estimate)+' messaging estimate')));
    }
  }
  function render(data,choice,message){
    report=data;
    select.replaceChildren(...data.months.map(m=>new Option(month(m.month),m.month)));
    if(data.months.some(m=>m.month===choice))select.value=choice;
    selectedMonth();
    account();
    comparison();
    $('costReport').hidden=false;
    $('costStatus').textContent=message;
    busy(false);
    if(publish)publish(data.summary);
  }
  async function load(provider=false){
    if(!active || dialog.open)return;
    const id=++version, choice=select.value;
    busy(true);
    $('costStatus').textContent=provider?'Checking Telnyx…':'Loading costs…';
    try{
      const data=await adminRequest(provider?'/admin/costs/refresh':'/admin/costs',provider?'POST':'GET');
      if(id!==version)return;
      const checked=Object.values(data.months[0].provider).every(item=>item.status==='ok')
        && data.months[1].provider.messaging.status==='ok';
      render(data,choice,provider?(checked?'Telnyx refreshed.':'Check finished. Some Telnyx data is unavailable.'):'');
    }catch(e){
      if(id!==version)return;
      clear();
      busy(false);
      $('costStatus').textContent=e.status===429?'A Telnyx check is running. Reload costs in a moment.':
        'Couldn’t load costs. Reload to try again.';
      if(publish)publish(null);
    }
  }
  function setup(account,onSummary){
    reset();
    if(account?.role!=='admin')return;
    active=true;
    publish=onSummary;
    $('costView').hidden=false;
    return load();
  }
  function amount(input,value){
    input.type='number';
    input.inputMode='decimal';
    input.min='0';
    input.max='1000000';
    input.step='0.000001';
    input.value=value??'';
    input.placeholder='Unknown';
  }
  function addReceipt(entry){
    const list=$('costReceipts');
    if(!editing || list.children.length>=60)return;
    const line=node('div',null,'costReceipt');
    function field(title,tag,name){
      const label=node('label',title), input=node(tag);
      input.required=true;
      input.name=name;
      label.append(input);
      line.append(label);
      return input;
    }
    const kind=field('Type','select','kind');
    for(const [key,label] of Object.entries(kinds))kind.add(new Option(label,key));
    kind.value=entry?.kind??'one_off';
    amount(field('USD','input','amount'),entry?.amount);
    const date=field('Received','input','received');
    date.type='date';
    date.max=day(report.sampled_at);
    date.value=entry?.received??date.max;
    const remove=node('button','Remove');
    remove.type='button';
    remove.onclick=()=>{
      line.remove();
      $('costAdd').disabled=false;
      $('costAdd').focus();
    };
    line.append(remove);
    list.append(line);
    $('costAdd').disabled=list.children.length>=60;
    return kind;
  }
  function edit(receipt=false){
    if(!active || !report || editing || select.disabled)return;
    editing=report.months.find(m=>m.month===select.value);
    if(!editing)return;
    $('costDialogTitle').textContent='Edit '+month(editing.month)+' costs';
    for(const [key,id] of Object.entries(fields))amount($(id),editing.book.settings[key]);
    $('costAdd').disabled=false;
    for(const entry of editing.book.entries)addReceipt(entry);
    dialog.showModal();
    if(receipt)(addReceipt() || $('costReceipts').querySelector('select')).focus();
  }
  form.onsubmit=async event=>{
    event.preventDefault();
    if(!editing || !active || !dialog.open || $('costSave').disabled)return;
    const entries=[], settings={};
    for(const [key,id] of Object.entries(fields))settings[key]=$(id).value===''?null:Number($(id).value);
    for(const line of $('costReceipts').children){
      const kind=line.querySelector('select').value;
      if(['lines','messaging','hosting'].includes(kind) && entries.some(e=>e.kind===kind)){
        $('costProblem').textContent='Use just one total for each monthly service.';
        line.querySelector('select').focus();
        return;
      }
      entries.push({kind, amount:Number(line.querySelector('[name=amount]').value),
        received:line.querySelector('[name=received]').value});
    }
    const id=++version, choice=editing.month;
    const body={revision:editing.book.revision, settings, entries};
    $('costSave').disabled=$('costCancel').disabled=$('costFields').disabled=true;
    $('costSave').textContent='Saving…';
    $('costProblem').textContent='';
    try{
      const data=await adminRequest('/admin/costs/'+choice,'PUT',body);
      if(id!==version)return;
      closeEditor();
      render(data,choice,month(choice)+' costs saved.');
    }catch(e){
      if(id!==version)return;
      if([401,403,412].includes(e.status)){
        if(publish)publish(null);
        reset();
        return;
      }
      $('costSave').textContent='Save month';
      $('costCancel').disabled=$('costFields').disabled=false;
      $('costSave').disabled=e.status!==422;
      $('costProblem').textContent=e.status===409?'This month changed in another window. Cancel and reload costs before editing.':
        e.status===422?'Check amounts, dates and the selected month.':'Save unconfirmed. Cancel and reload costs before editing.';
    }
  };
  dialog.oncancel=event=>{
    event.preventDefault();
    if(!$('costCancel').disabled)closeEditor();
  };
  $('costCancel').onclick=closeEditor;
  $('costAdd').onclick=()=>addReceipt()?.focus();
  $('costEdit').onclick=()=>edit();
  $('costRecord').onclick=()=>edit(true);
  $('costRefresh').onclick=()=>load(true);
  $('costReload').onclick=()=>load();
  select.onchange=()=>{
    $('costStatus').textContent='';
    selectedMonth();
  };
  return {setup,reset};
}
