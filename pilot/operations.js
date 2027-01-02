function frameOperations(){
  const panel=$('serviceHealth');
  let active=false, generation=0, reading=0, csv='';
  const fields=[
    ['personal_messages','Personal messages'],['personal_attachments','Personal attachments'],
    ['guest_messages','Guest messages'],['guest_attachments','Guest attachments'],
    ['approved','Guest photos approved'],['rejected','Guest photos rejected']
  ];
  const stamp=value=>value?new Date(value*1000).toLocaleString():'No record';
  const size=value=>{
    if(value==null)return 'Unavailable';
    const units=['B','KiB','MiB','GiB','TiB'];
    let index=0;
    while(value>=1024 && index<units.length-1){value/=1024;++index;}
    return value.toLocaleString(undefined,{maximumFractionDigits:index?1:0})+' '+units[index];
  };
  function metric(label,value,extra){
    const cell=node('div'), amount=node('dd',value);
    if(extra)amount.append(node('span',extra));
    cell.append(node('dt',label),amount);
    return cell;
  }
  function volumes(data){
    const {free,total,live,needed,room}=data.storage, local=data.snapshots;
    $('opsSpace').replaceChildren(metric('Volume free',size(free)),metric('Volume size',size(total)),
      metric('Live databases',size(live)),metric('Next snapshot estimate',size(needed)));
    $('opsMeterLabel').hidden=!(total>0 && free!=null);
    if(!$('opsMeterLabel').hidden){
      const used=Math.max(0,total-free);
      $('opsUsed').textContent=size(used)+' used across the volume · '+Math.round(100*used/total)+'%';
      const meter=$('opsMeter');
      meter.max=total;
      meter.optimum=0;
      meter.high=Math.max(0,total-(needed||0));
      meter.low=meter.high;
      meter.value=used;
    }
    $('opsReserve').textContent=room==null?'Couldn’t confirm available space. Check the volume before uploading.':
      room?'Enough room for another local snapshot at current sizes, including a 64 MiB reserve.':
      'Low free space. New uploads and guest submissions may pause. Expand the volume before taking another snapshot.';
    $('opsReserve').className=room?'opsOk':'opsAlert';
    $('opsSnapshots').textContent=local.count==null?'Couldn’t read local snapshot information.':
      !local.count?'No completed local snapshot found. Verify a backup before making service changes.':
      'Latest local snapshot marked complete on '+stamp(local.latest_at)+' · '+countLabel(local.count,'snapshot')+
        ' on this volume.'+(local.includes_registry?'':' This copy does not include the household registry.');
  }
  function inbox(title,info,sampled){
    const card=node('article');
    card.append(node('strong',title),node('p',info.queued+' queued · '+info.retrying+' retrying'));
    if(info.oldest)card.append(node('p','Oldest known arrival · '+stamp(info.oldest)));
    if(info.unknown_age)card.append(node('p',countLabel(info.unknown_age,'arrival')+' with unknown age.'));
    if(info.next_retry && info.next_retry>sampled)card.append(node('p','Next retry · '+stamp(info.next_retry)));
    if(info.since){
      card.append(node('p',info.completed+' completed · '+info.failed+' failed since '+stamp(info.since)));
      if(info.last_completed)card.append(node('p','Last completed · '+stamp(info.last_completed)));
      if(info.last_failed)card.append(node('p','Last failed · '+stamp(info.last_failed)));
    }else card.append(node('p','Download history is unavailable.'));
    if((info.oldest && sampled-info.oldest>900) || (info.last_failed && sampled-info.last_failed<86400)){
      card.append(node('p','Check free space and the service’s attachment error logs. Ask the sender to retry with a JPEG if needed.','opsAlert'));
    }
    return card;
  }
  function usageTable(data,frame){
    const table=node('table',null,'opsUsageTable'), head=table.createTHead().insertRow();
    table.setAttribute('aria-label','Monthly photo usage in UTC for '+(frame?frame.name:'all frames'));
    const body=table.createTBody();
    function column(label){
      const th=node('th',label);
      th.scope='col';
      head.append(th);
    }
    function row(label,value){
      const tr=body.insertRow(), th=node('th',label);
      th.scope='row';
      tr.append(th);
      for(const month of data.usage)tr.insertCell().textContent=value(month);
    }
    column('Recorded in UTC');
    for(const {month} of data.usage){
      const date=new Date(month+'-01T00:00:00Z');
      column(date.toLocaleDateString(undefined,{month:'short',year:'numeric',timeZone:'UTC',calendar:'gregory'}));
    }
    for(const [key,label] of fields){
      row(label,entry=>{
        const counts=frame?frame.usage.months[entry.month]:entry.counts;
        return counts?counts[key].toLocaleString():'—';
      });
    }
    if(!frame){
      row('Frames reporting',entry=>entry.reporting+' of '+data.frames.length);
      if(data.usage.some(entry=>entry.partial)){
        row('Midmonth starts',entry=>entry.reporting?entry.partial:'—');
      }
    }
    return table;
  }
  function monthly(data){
    const rows=data.usage || [];
    $('opsUsage').replaceChildren();
    if(rows.length)$('opsUsage').append(usageTable(data));
    $('opsCoverage').textContent=!rows.some(entry=>entry.reporting)?
      'No monthly tracking data available.':rows.some(entry=>entry.partial || entry.reporting<data.frames.length)?
      'History is partial. Totals include only the dates tracked on reporting frames. Expand a frame below to see when tracking began.':'';
    // Only server-generated UTC dates and integers enter the download.
    // No frame names, free text, identifiers or per-frame records.
    const keys=fields.map(([key])=>key);
    const checked=new Date(data.sampled_at*1000).toISOString();
    const lines=[['month_utc','sampled_at_utc','total_frames','reporting_frames','midmonth_starts',...keys]];
    for(const entry of rows){
      lines.push([entry.month,checked,data.frames.length,entry.reporting,entry.reporting?entry.partial:'',
        ...keys.map(key=>entry.counts?.[key]??'')]);
    }
    csv=rows.some(entry=>entry.reporting)?lines.map(line=>line.join(',')).join('\r\n')+'\r\n':'';
    $('opsCsv').disabled=!csv;
  }
  $('opsCsv').onclick=()=>{
    if(!active || !csv)return;
    const link=node('a');
    link.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
    link.download='Framelee-monthly-totals.csv';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  };
  function frameDetails(frame,data){
    const details=node('details'), title=node('summary',frame.name);
    details.append(title);
    if(frame.status!=='ok'){
      title.append(node('span','Data unavailable','opsAlert'));
      details.append(node('p','Refresh shortly. If this continues, check the gallery database and volume access.'));
      return details;
    }
    const {media,screens,mode}=frame;
    const queued=frame.inbox.personal.queued+frame.inbox.guests.queued;
    const retrying=frame.inbox.personal.retrying+frame.inbox.guests.retrying;
    const recentFailure=Object.values(frame.inbox).some(entry=>entry.last_failed && data.sampled_at-entry.last_failed<86400);
    title.append(node('span',(mode==='business'?'Business':'Personal')+' · '+size(frame.bytes)+' · '+
      queued+' queued'+(media.pending.count?' · '+media.pending.count+' in review':'')+
      ' · '+screens.paired+' paired'+(screens.paused?' · TVs paused':'')));
    if(retrying || recentFailure)title.append(node('span',retrying?retrying+' retrying':'Recent download failure','opsAlert'));
    details.append(node('h4','Media'));
    const grid=node('dl',null,'opsGrid');
    let count=0, bytes=0;
    for(const [key,label] of [['personal','Personal'],['personal_removed','Personal removed'],
      ['business','Business'],['business_removed','Business removed'],['pending','In review'],
      ['promotions','Promotions'],['logo','Watermark']]){
      grid.append(metric(label,media[key].count,size(media[key].bytes)));
      count+=media[key].count;
      bytes+=media[key].bytes;
    }
    grid.append(metric('All media',count,size(bytes)));
    details.append(grid,node('h4','Monthly photo usage'));
    if(frame.usage && data.usage){
      const since=new Date(frame.usage.since*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short',timeZone:'UTC'});
      details.append(usageTable(data,frame),node('p','Tracking started '+since+' UTC. Earlier usage is unknown.','hint'));
    }else details.append(node('p','Monthly tracking unavailable.','hint'));
    details.append(node('h4','Photo message downloads'));
    const messages=node('div',null,'opsMessages');
    messages.append(inbox('Personal',frame.inbox.personal,data.sampled_at),
      inbox('Guests',frame.inbox.guests,data.sampled_at));
    details.append(messages,node('p','Counts are per attachment. Earlier outcomes are unknown.','hint'));
    details.append(node('h4','TV activity'),
      node('p',countLabel(screens.paired,'paired TV')+(screens.legacy?' · Older package authorized':'')+
        ' · '+screens.recent+' checked in during the last '+countLabel(data.recent_seconds/60,'minute')+'.'));
    if(screens.last_seen)details.append(node('p','Latest check-in · '+stamp(screens.last_seen)));
    if(screens.paused)details.append(node('p','All TVs are paused. Resume them in TVs & slideshow.'));
    else if(!screens.recent)details.append(node('p','Expecting an active TV? Check its pairing and network connection.','hint'));
    return details;
  }
  function activity(data){
    const ok=data.frames.filter(f=>f.status==='ok'), warn=[];
    const queues=ok.flatMap(f=>Object.values(f.inbox));
    const recent=ok.reduce((total,f)=>total+f.screens.recent,0);
    const waiting=ok.reduce((total,f)=>total+f.media.pending.count,0);
    const sum=key=>queues.reduce((v,next)=>v+(next[key]||0),0);
    const missing=ok.length!==data.frames.length;
    const partial=missing || queues.some(info=>info.since==null);
    $('opsActivity').replaceChildren(
      metric('TVs checked in',recent,'Last '+countLabel(data.recent_seconds/60,'minute')),
      metric('Waiting for review',waiting,'Guest photos'),
      metric('Downloaded',sum('completed'),countLabel(sum('queued'),'attachment')+' queued'),
      metric('Failed downloads',sum('failed'),sum('retrying')+' currently retrying'));
    if(partial)warn.push('Some frame or download history is unavailable. The totals above are partial.');
    if(data.storage.room===false)warn.push('Free up storage before the next backup.');
    else if(data.storage.room==null)warn.push('Available storage could not be confirmed.');
    if(!data.snapshots.includes_registry)warn.push('No recent local snapshot with a household registry was found. Verify your backup.');
    for(const frame of ok){
      const jobs=Object.values(frame.inbox);
      if(jobs.some(job=>job.last_failed && data.sampled_at-job.last_failed<86400))
        warn.push(frame.name+' · A photo download failed in the past day. Check the frame details below.');
      if(jobs.some(job=>job.oldest && data.sampled_at-job.oldest>900))
        warn.push(frame.name+' · A photo has waited over 15 minutes. Check retries and available space.');
    }
    $('opsAttention').replaceChildren(...warn.map(text=>node('li',text)));
    $('opsAttention').hidden=!warn.length;
    const summary=$('opsOverview');
    summary.className=warn.length?'opsAlert':'';
    summary.textContent=warn.length?countLabel(warn.length,'notice'):size(data.storage.free)+' free';
    if(typeof desk!=='undefined')desk?.onHealth(data,warn);
  }
  async function read(){
    if(!active)return;
    const run=++reading;
    $('opsReload').disabled=true;
    $('opsCsv').disabled=true;
    csv='';
    $('opsError').textContent='';
    if($('opsReport').hidden)$('opsSample').textContent='Reading service status…';
    try{
      const data=await api('/operations');
      if(!active || run!==reading)return;
      volumes(data);
      activity(data);
      monthly(data);
      const rows=$('opsFrames');
      const expanded=new Set(Array.from(rows.children).filter(d=>d.open).map(d=>d.firstChild.firstChild.textContent));
      rows.replaceChildren();
      for(const frame of data.frames){
        const detail=frameDetails(frame,data);
        detail.open=expanded.has(frame.name);
        rows.append(detail);
      }
      if(!data.frames.length)rows.append(node('p','No frames enrolled yet.'));
      $('opsSample').textContent='Checked '+stamp(data.sampled_at);
      $('opsReport').hidden=false;
    }catch(e){
      if(run!==reading)return;
      $('opsOverview').textContent='Refresh needed';
      $('opsOverview').className='opsAlert';
      if($('opsReport').hidden)$('opsSample').textContent='Service information unavailable.';
      $('opsError').textContent=e.message;
      if(typeof desk!=='undefined')desk?.onHealth(null);
    }finally{if(run===reading)$('opsReload').disabled=false;}
  }
  $('opsCheck').onclick=async()=>{
    if(!active || $('opsCheck').disabled)return;
    const current=generation;
    $('opsCheck').disabled=true;
    $('opsResult').textContent='Checking live databases…';
    try{
      const result=await api('/operations/check','POST');
      if(current!==generation)return;
      const labels={passed:'Passed',too_large:'Size limit reached. Verify the backup offline.',
        busy:'Busy or timed out. Retry during a quiet period.',failed:'Couldn’t verify. Inspect storage and verify an independent backup.'};
      const list=node('ul');
      for(const row of result.databases){
        list.append(node('li',row.name+' · '+labels[row.status],row.status==='passed'?'opsOk':'opsAlert'));
      }
      $('opsResult').replaceChildren(node('p','Quick check · '+stamp(result.checked_at)),list);
    }catch(e){if(current===generation)$('opsResult').textContent=e.message;}
    finally{if(current===generation)$('opsCheck').disabled=false;}
  };
  panel.ontoggle=()=>{if(panel.open)read();};
  setInterval(()=>{if(active && !panel.open && !document.hidden && !$('opsReload').disabled)read();},90000);
  $('opsReload').onclick=read;
  function reset(){
    active=false;
    ++generation;
    ++reading;
    panel.open=false;
    panel.hidden=$('opsReport').hidden=true;
    csv='';
    $('opsCsv').disabled=true;
    $('opsUsage').replaceChildren();
    $('opsCoverage').textContent='';
    $('opsReload').disabled=$('opsCheck').disabled=false;
    $('opsOverview').className='';
    $('opsMeter').value=0;
    for(const id of ['opsOverview','opsActivity','opsUsed','opsAttention','opsSample','opsError','opsSpace','opsReserve','opsSnapshots','opsFrames','opsResult'])$(id).replaceChildren();
  }
  function setup(account){
    if(account.role!=='admin')return reset();
    active=true;
    panel.hidden=false;
    if(!$('opsOverview').textContent)$('opsOverview').textContent='Checking…';
    return read();
  }
  return {setup,reset};
}
