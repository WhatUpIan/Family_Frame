// Owner-only Business controls. Card and slide artwork are drawn locally.
function frameVenue({loadAsset,objectURL,release,refreshPromos,updateQueue,notice}){
  const days=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
  const base='/business';
  const reviewers=venueReviewers();
  const tidy=value=>value.trim().replace(/\s+/g,' ');
  const phone=value=>value.replace(/^\+1(\d{3})(\d{3})(\d{4})$/,'($1) $2-$3');
  const canvasBlob=canvas=>new Promise((resolve,reject)=>canvas.toBlob(blob=>{
    if(blob)resolve(blob);
    else reject(new Error('Could not prepare the image. Please try again.'));
  },'image/png'));
  let generation=0, number=null, savedHours=0, drawing=null, ready=false, draft=null;

  // Keep setup reachable from Photos on first login and from each tool after
  // a step. The guide has no stored progress or inferred TV safety state.
  const guide=$('businessGuide');
  let offeredGuide=false;
  $('signup').after(guide);
  function visit(tab,target,panel){
    if(guide.hidden)return;
    $(tab).click();
    const control=$(target);
    $(panel || target).scrollIntoView({block:panel?'start':'center'});
    control.focus();
    return control;
  }
  function openTool(trigger,tab,target){
    const dialog=$(trigger.getAttribute('aria-controls'));
    const control=visit(tab,target);
    if(!control || control.disabled)return;
    control.click();
    // The preview button is briefly disabled while it loads, so the browser
    // may lose its native return-focus target when the dialog opens.
    if(dialog.open)dialog.addEventListener('close',()=>{
      if(!guide.hidden && (document.activeElement===document.body || dialog.contains(document.activeElement))){
        (control.disabled?trigger:control).focus();
      }
    },{once:true});
  }
  $('guideScreens').onclick=()=>$('devices').childElementCount?
    visit('tvTab','checkScreens','tv'):visit('tvTab','digits','connect');
  $('guideReview').onclick=()=>visit('reviewTab','checkQueue','review');
  $('guideCard').onclick=event=>openTool(event.currentTarget,'studioTab','previewGuest');
  $('guideDesign').onclick=event=>openTool(event.currentTarget,'studioTab','createSlide');
  $('guidePreview').onclick=event=>openTool(event.currentTarget,'photosTab','tryShow');

  for(const close of $('venue').querySelectorAll('[data-close-venue]')){
    close.onclick=()=>close.closest('dialog').close();
  }
  function clear(){
    ++generation;
    guide.hidden=true;
    guide.open=false;
    number=null;
    ready=false;
    drawing=null;
    reviewers.clear();
    clearPlan();
    endPrint();
    for(const dialog of $('venue').querySelectorAll('dialog[open]'))dialog.close();
    for(const canvas of $('venue').querySelectorAll('canvas'))canvas.width=canvas.width;
    for(const form of $('venue').querySelectorAll('form'))form.reset();
    for(const id of ['guestLine','expiryStatus','guestCardHelp','designError','planError','planName'])$(id).textContent='';
    $('guestCard').removeAttribute('aria-label');
    $('downloadGuest').disabled=$('printGuest').disabled=true;
    $('venue').hidden=true;
  }
  function setup(settings){
    number=settings.number;
    guide.open=loginMode==='activate' && !offeredGuide;
    offeredGuide=true;
    guide.hidden=false;
    $('venue').hidden=false;
    $('guestLine').textContent=number?phone(number):'Number unavailable';
    savedHours=settings.expiry_hours;
    setHours(savedHours);
    const current=generation;
    document.fonts.ready.then(()=>{
      if(current!==generation)return;
      drawVenueSlide($('templateSample'),'sunset','This Saturday','Open mic night','Sign up at the counter');
      previewDesign();
    });
    if(!$('studio').hidden)prepareCard();
  }
  function setHours(hours){
    const input=$('expiryHours');
    if(!Array.from(input.options).some(option=>Number(option.value)===hours)){
      input.add(new Option('After '+countLabel(hours,'hour'),hours));
    }
    input.value=hours;
  }
  function syncHours(hours){
    // A background check must not undo an unsaved change.
    if(Number($('expiryHours').value)===savedHours && hours!==savedHours){
      setHours(hours);
      $('expiryStatus').textContent='';
    }
    savedHours=hours;
  }
  $('expiryHours').onchange=()=>$('expiryStatus').textContent='';
  $('expiryForm').onsubmit=action(async()=>{
    const current=generation, hours=Number($('expiryHours').value);
    await api(base+'/expiry','PUT',{hours});
    if(current!==generation)return;
    savedHours=hours;
    $('expiryStatus').textContent=hours?
      'Saved. New approvals and restores stay for '+countLabel(hours,'hour')+'.':
      'Saved. New approvals and restores stay until you remove them.';
    await updateQueue();
  });

  // The server supplies the QR for this authenticated frame. No credentials,
  // account links, pairing codes or attendee details belong on this card.
  function drawCard(qr,wordmark){
    const canvas=$('guestCard'), ctx=canvas.getContext('2d');
    canvas.setAttribute('aria-label','Text a photo to '+number+'. Staff review it before public display.');
    ctx.fillStyle='#fff8ee';
    ctx.fillRect(0,0,1200,1800);
    ctx.fillStyle='#ff491f';
    ctx.fillRect(0,0,1200,24);
    ctx.drawImage(wordmark,423,85,354,70);
    const write=(text,y,size,weight=600,ink='#101010')=>{
      ctx.fillStyle=ink;
      ctx.font=weight+' '+size+'px "DM Sans",sans-serif';
      ctx.textAlign='center';
      ctx.fillText(text,600,y,1070);
    };
    write('Share a photo',300,121,850);
    write('Scan to open Messages',381,56,600);
    ctx.imageSmoothingEnabled=false;
    ctx.drawImage(qr,(1200-qr.naturalWidth)/2,436);
    ctx.imageSmoothingEnabled=true;
    write('Or text',1310,50,650);
    write(phone(number),1423,112,850);
    if($('storeChoices').hidden){
      write('Attach a photo. No account needed.',1520,53,650);
      write('We review every photo before it goes on screen.',1615,44);
    }else{
      write('Read framelee.com/terms and text FRAMELEE AGREE.',1513,40,750);
      write('Then send a photo for review. Text FRAMELEE OFF',1570,40);
      write('to withdraw from Amazon Appstore screens.',1620,40);
    }
    write('Only share photos you have permission to show.',1678,44);
    write('Message and data rates may apply.',1754,38,500,'#625e59');
    $('guestThumb').getContext('2d').drawImage(canvas,0,0,360,540);
  }
  async function renderCard(current){
    let qr;
    try{
      qr=await loadAsset(await api(base+'/guest-qr','GET',undefined,true));
      if(current!==generation)return;
      const mark=new Image();
      mark.src='./brand/wordmark-on-light.svg';
      await Promise.all([mark.decode(),document.fonts.ready]);
      if(current!==generation)return;
      drawCard(qr,mark);
      ready=true;
      $('guestCard').hidden=false;
      $('downloadGuest').disabled=$('printGuest').disabled=false;
      $('guestCardHelp').textContent='Print at 4 × 6 in. Scan once to check the number before setting the card out.';
    }catch(e){
      if(current===generation)$('guestCardHelp').textContent=e.message+' Close and reopen the card to retry.';
    }finally{
      if(qr)release(qr.src);
      if(current===generation)drawing=null;
    }
  }
  function prepareCard(){
    if(!number || ready || drawing)return;
    $('guestCard').hidden=true;
    $('guestCardHelp').textContent='Preparing your guest card…';
    drawing=renderCard(generation);
  }
  $('studioTab').addEventListener('click',prepareCard);
  $('previewGuest').onclick=()=>{
    prepareCard();
    $('guestCardDialog').showModal();
  };
  $('downloadGuest').onclick=action(async()=>{
    if(!ready)return;
    const current=generation;
    try{
      const blob=await canvasBlob($('guestCard'));
      if(current!==generation)return;
      const link=node('a');
      link.href=objectURL(blob);
      link.download='Framelee-guest-card.png';
      link.click();
      setTimeout(()=>release(link.href),30000);
    }catch(e){if(current===generation)$('guestCardHelp').textContent=e.message;}
  });
  function endPrint(){
    document.body.classList.remove('print-card');
    document.querySelector('body > .guest-print')?.remove();
  }
  window.addEventListener('afterprint',endPrint);
  $('printGuest').onclick=()=>{
    if(!ready)return;
    endPrint();
    const sheet=node('canvas',null,'guest-print');
    sheet.width=1200;
    sheet.height=1800;
    sheet.getContext('2d').drawImage($('guestCard'),0,0);
    document.body.append(sheet);
    document.body.classList.add('print-card');
    try{window.print();}
    catch{
      endPrint();
      $('guestCardHelp').textContent='Printing is unavailable here. Download the PNG to print it later.';
    }
  };

  function previewDesign(){
    const headline=tidy($('designHeadline').value);
    drawVenueSlide($('slideCanvas'),$('chooseTemplate').value,tidy($('designKicker').value),
      headline || 'Your headline',tidy($('designDetail').value));
  }
  $('createSlide').onclick=()=>{
    $('designError').textContent='';
    previewDesign();
    $('designDialog').showModal();
  };
  $('uploadShortcut').onclick=()=>{
    $('promoForm').scrollIntoView({block:'center'});
    $('promoTitle').focus({preventScroll:true});
  };
  $('designForm').oninput=previewDesign;
  $('designForm').onsubmit=action(async()=>{
    const current=generation, title=tidy($('designHeadline').value);
    if(!title){$('designError').textContent='Add a headline before publishing.';return;}
    try{
      await document.fonts.ready;
      if(current!==generation || !$('designDialog').open)return;
      previewDesign();
      const blob=await canvasBlob($('slideCanvas'));
      if(current!==generation || !$('designDialog').open)return;
      openPlan({title,blob,designer:true});
    }catch(e){if(current===generation)$('designError').textContent=e.message;}
  });

  // A schedule is saved in the same request as the artwork, even on first publish.
  const zones=$('planZone');
  const localZone=Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const common=['America/New_York','America/Chicago','America/Denver','America/Phoenix',
    'America/Los_Angeles','America/Anchorage','Pacific/Honolulu','UTC'];
  const allZones=Intl.supportedValuesOf?.('timeZone') || [];
  for(const zone of new Set([localZone,...common,...allZones])){
    zones.add(new Option(zone.replaceAll('_',' '),zone));
  }
  const checks=days.map((name,i)=>{
    const label=node('label'), input=node('input');
    input.type='checkbox';
    input.value=i;
    label.append(input,node('span',name));
    $('planDays').append(label);
    return input;
  });
  function showClock(){
    try{
      const clock=new Intl.DateTimeFormat(undefined,{timeZone:zones.value,weekday:'short',
        hour:'numeric',minute:'2-digit',timeZoneName:'short'}).format();
      $('localClock').textContent='Local time · '+clock;
    }catch{$('localClock').textContent='Times follow the selected time zone.';}
  }
  function planControls(){
    const scheduled=$('useSchedule').checked;
    $('planFields').hidden=$('planFields').disabled=!scheduled;
    $('alwaysHelp').hidden=scheduled;
    $('planSave').textContent=draft?.id?'Save timing':$('planPaused').checked?'Save paused':
      scheduled?'Schedule slide':'Publish now';
    if(scheduled)showClock();
  }
  $('useSchedule').onchange=$('planPaused').onchange=planControls;
  zones.onchange=showClock;
  function clearPlan(){
    if(draft?.url)release(draft.url);
    draft=null;
    $('planImage').removeAttribute('src');
    $('planSave').disabled=$('planCancel').disabled=false;
  }
  function openPlan(entry){
    clearPlan();
    draft=entry;
    $('planForm').reset();
    $('planName').textContent=entry.title;
    if(entry.blob)entry.url=objectURL(entry.blob);
    const src=entry.url || entry.preview;
    $('planImage').hidden=!src;
    if(src)$('planImage').src=src;
    $('planError').textContent=entry.invalid_schedule?
      'The previous schedule could not be read. Set a new schedule or keep this slide paused.':'';
    $('planTitle').textContent=entry.id?'Slide timing':'Publish slide';
    $('planPaused').checked=entry.active===false || !!entry.invalid_schedule;
    const rule=entry.schedule;
    $('useSchedule').checked=!!rule;
    const zone=rule?.timezone || localZone;
    zones.value=zone;
    if(!zones.value){zones.add(new Option(zone,zone));zones.value=zone;}
    checks.forEach((input,i)=>input.checked=!rule || rule.weekdays.includes(i));
    $('planFirst').value=rule?.start_date || '';
    $('planLast').value=rule?.end_date || '';
    $('planStart').value=rule?.start_time || '';
    $('planEnd').value=rule?.end_time || '';
    planControls();
    $('planDialog').showModal();
    $('planDialog').scrollTop=0;
  }
  $('planDialog').oncancel=event=>{if($('planSave').disabled)event.preventDefault();};
  $('planDialog').onclose=()=>{if(!$('planDialog').open)clearPlan();};
  function readSchedule(){
    if(!$('useSchedule').checked)return null;
    const weekdays=checks.filter(check=>check.checked).map(check=>Number(check.value));
    if(!weekdays.length)throw new Error('Select at least one day to show this slide.');
    const first=$('planFirst').value, last=$('planLast').value;
    if(first && last && first>last)throw new Error('Choose a last day on or after the first day.');
    const start=$('planStart').value, end=$('planEnd').value;
    if((start || end) && (!start || !end || start===end))
      throw new Error('Choose two different times or leave both blank for all day.');
    return {timezone:zones.value,weekdays,start_date:first || null,end_date:last || null,
      start_time:start || null,end_time:end || null};
  }
  $('planForm').onsubmit=async event=>{
    event.preventDefault();
    if(!draft || $('planSave').disabled)return;
    const current=generation, entry=draft;
    $('planSave').disabled=$('planCancel').disabled=true;
    $('planError').textContent='';
    try{
      const active=!$('planPaused').checked, schedule=readSchedule();
      if(entry.id){
        await api(base+'/promotions/'+entry.id,'PUT',{active,schedule,version:entry.version});
      }else{
        const query=new URLSearchParams({title:entry.title,active});
        if(schedule)query.set('schedule',JSON.stringify(schedule));
        await api(base+'/promotions?'+query,'POST',entry.blob);
      }
      if(current!==generation)return;
      $('planDialog').close();
      if(entry.designer){$('designDialog').close();$('designForm').reset();}
      else if(!entry.id)$('promoForm').reset();
      notice(entry.id?'Slide timing saved.':!active?'Slide saved and paused.':
        schedule?'Slide scheduled. It will play during the selected hours.':
        'Published. TVs will pick up this slide on their next refresh.');
    }catch(e){
      if(current===generation)$('planError').textContent=e.message;
      return;
    }finally{
      if(current===generation)$('planSave').disabled=$('planCancel').disabled=false;
    }
    try{await refreshPromos();}
    catch{if(current===generation)notice('Saved. Refresh to see the latest list of slides.');}
  };
  function describe(rule){
    if(!rule)return '';
    const repeats=rule.weekdays.length===7?'Every day':rule.weekdays.map(d=>days[d]).join(', ');
    const hours=rule.start_time?rule.start_time+'–'+rule.end_time+(rule.start_time>rule.end_time?' overnight':''):'All day';
    const since=rule.start_date?'From '+rule.start_date:'';
    const until=rule.end_date?'Through '+rule.end_date:'';
    return [repeats+' · '+hours,rule.timezone.replaceAll('_',' '),since,until].filter(Boolean).join('\n');
  }
  return {setup,clear,syncHours,describe,edit:openPlan,upload:(title,blob)=>openPlan({title,blob})};
}

// Owner controls only. The one-time URL is never added to the reviewer list.
function venueReviewers(){
  const path='/business/reviewers';
  const panel=$('staffTools');
  let generation=0, request=0, invitation=null;
  $('reviewerAddress').textContent=document.querySelector('link[rel="canonical"]').href+'staff/';
  function dismiss(){
    invitation=null;
    $('reviewerInvite').hidden=$('manualReviewer').hidden=true;
    $('reviewerForm').hidden=false;
    for(const id of ['reviewerInviteTitle','manualReviewer','reviewerCopy'])$(id).textContent='';
  }
  function clear(){
    ++generation;
    ++request;
    panel.open=false;
    dismiss();
    $('reviewerName').value=$('reviewerStatus').textContent='';
    $('reviewerList').replaceChildren();
  }
  async function list(){
    if(!panel.open)return;
    const run=++request;
    try{
      const {reviewers}=await api(path);
      if(run!==request || !panel.open)return;
      $('reviewerList').replaceChildren();
      for(const reviewer of reviewers){
        const {id,name,username,state,expires}=reviewer;
        const row=node('div',null,'row'), info=node('div');
        const detail=state==='active'?'Active · '+username:
          state==='expired'?'Invitation expired':'Invite expires '+new Date(expires*1000).toLocaleString();
        info.append(node('strong',name),node('span',detail));
        const revoke=button('Revoke',async()=>{
          if(!confirm('Revoke review access for '+name+'? This ends their session and invalidates their login and invitation.'))return;
          const current=generation;
          await api(path+'/'+id,'DELETE');
          if(current!==generation)return;
          if(invitation?.reviewer.id===id)dismiss();
          $('reviewerStatus').textContent='Access revoked for '+name+'.';
          await list();
        });
        revoke.setAttribute('aria-label','Revoke review access for '+name);
        row.append(info,revoke);
        $('reviewerList').append(row);
      }
      if(!reviewers.length)$('reviewerList').append(node('p','No staff reviewers yet.'));
      if(invitation && !reviewers.some(item=>item.id===invitation.reviewer.id && item.state==='invited'))dismiss();
    }catch(e){if(run===request)$('reviewerStatus').textContent=e.message;}
  }
  panel.ontoggle=()=>{if(panel.open)list();else clear();};
  $('reloadReviewers').onclick=action(list);
  $('reviewerForm').onsubmit=action(async()=>{
    const current=generation;
    const name=$('reviewerName').value.trim();
    if(!name){$('reviewerStatus').textContent='Enter the reviewer’s name.';return;}
    ++request;
    $('reviewerStatus').textContent='';
    try{
      const data=await api(path,'POST',{name});
      if(current!==generation || !panel.open)return;
      invitation=data;
      $('reviewerName').value='';
      $('reviewerForm').hidden=true;
      $('reviewerInvite').hidden=false;
      $('reviewerInviteTitle').textContent='Private invitation for '+data.reviewer.name;
      $('copyReviewer').focus({preventScroll:true});
      await list();
    }catch(e){if(current===generation)$('reviewerStatus').textContent=e.message;}
  });
  $('copyReviewer').onclick=action(async()=>{
    const data=invitation;
    if(!data)return;
    const link=new URL(data.link,document.baseURI).href;
    try{
      await navigator.clipboard.writeText(link);
      if(data===invitation)$('reviewerCopy').textContent='Link copied. Share it only with '+data.reviewer.name+'.';
    }catch{
      if(data!==invitation)return;
      $('reviewerCopy').textContent='Select and copy this private link.';
      $('manualReviewer').textContent=link;
      $('manualReviewer').hidden=false;
    }
  });
  $('doneReviewer').onclick=()=>{dismiss();$('reviewerName').focus();};
  $('sections').addEventListener('click',event=>{
    if(!event.target.closest('#studioTab') && panel.open)clear();
  });
  return {clear};
}

// Draw the same 1920 × 1080 composition at thumbnail size and at export size.
function drawVenueSlide(canvas,theme,kicker,headline,detail){
  const ctx=canvas.getContext('2d'), scale=canvas.width/1920;
  ctx.setTransform(scale,0,0,scale,0,0);
  const circle=(x,y,r,color)=>{
    ctx.fillStyle=color;
    ctx.beginPath();
    ctx.arc(x,y,r,0,Math.PI*2);
    ctx.fill();
  };
  const fill=(path,color)=>{ctx.fillStyle=color;ctx.fill(new Path2D(path));};
  const stroke=(path,color,width)=>{
    ctx.strokeStyle=color;
    ctx.lineWidth=width;
    ctx.stroke(new Path2D(path));
  };
  const star=(x,y,s,color)=>{
    ctx.save();
    ctx.translate(x,y);
    ctx.scale(s,s);
    fill('M0 -1Q.08 -.08 1 0Q.08 .08 0 1Q-.08 .08 -1 0Q-.08 -.08 0 -1Z',color);
    ctx.restore();
  };
  const colors={
    sunset:['#fff0d5','#361d20','#9b3819','#f15325'],
    night:['#1b1340','#fff2da','#dbbefd','#ff916d'],
    garden:['#123d35','#fff5dd','#d1e9ae','#ffab98']
  };
  const [paper,ink,accent,mark]=colors[theme];
  ctx.fillStyle=paper;
  ctx.fillRect(0,0,1920,1080);
  const arch='M1180 955V461A310 310 0 0 1 1800 461V955Z';
  if(theme==='night'){
    for(let i=0;i<10;i++){
      ctx.beginPath();
      ctx.arc(1515,542,450-i*19,0,Math.PI*2);
      ctx.strokeStyle=i%3===0?'#9076f6':'#503686';
      ctx.lineWidth=7;
      ctx.stroke();
    }
    circle(1515,542,262,'#0f0a27');
    circle(1515,542,195,mark);
    circle(1515,542,167,'#ff7b72');
    circle(1515,542,28,paper);
    for(const [x,y,s] of [[1180,294,79],[1758,239,125],[1690,355,36],[1247,825,106],[1804,758,56]]){
      star(x,y,s,ink);
    }
  }else if(theme==='garden'){
    fill(arch,'#d0e5ad');
    stroke('M1453 955Q1622 681 1488 420',paper,28);
    fill('M1520 816Q1271 820 1250 582Q1492 596 1520 816Z',paper);
    fill('M1549 718Q1721 698 1740 530Q1560 543 1549 718Z','#30785a');
    fill('M1476 955Q1543 807 1739 757Q1720 923 1476 955Z','#207651');
    ctx.save();
    ctx.translate(1482,412);
    for(let petal=0;petal<12;petal++){
      ctx.rotate(Math.PI/6);
      ctx.beginPath();
      ctx.ellipse(0,-106,45,96,0,0,Math.PI*2);
      ctx.fillStyle='#ff785b';
      ctx.fill();
    }
    ctx.restore();
    circle(1482,412,85,'#ffd861');
    circle(1482,412,45,paper);
    star(1715,402,46,paper);
    star(1272,504,42,paper);
  }else{
    ctx.save();
    ctx.clip(new Path2D(arch));
    const sky=ctx.createLinearGradient(0,140,0,780);
    sky.addColorStop(0,'#ff9c6f');
    sky.addColorStop(1,'#ffdd83');
    fill(arch,sky);
    circle(1520,480,190,'#fff3b0');
    fill('M1170 462Q1375 466 1577 680L1810 745V965H1170Z','#ff8643');
    fill('M1170 646C1444 674 1592 508 1810 523V965H1170Z','#f35329');
    fill('M1170 653C1438 664 1528 843 1810 795V965H1170Z','#c33228');
    fill('M1170 889Q1454 912 1810 698V965H1170Z','#802338');
    ctx.restore();
    stroke('M1245 362Q1280 355 1304 378Q1316 347 1353 338M1344 425Q1375 418 1398 439Q1412 410 1446 406',ink,10);
    star(1786,185,69,mark);
    star(1165,720,58,ink);
  }

  // Keep text within the left column and above the Roku caption area. Long
  // unbroken words may wrap, but the preview never truncates the public copy.
  function fit(text,weight,maximum,lineLimit){
    if(!text)return {lines:[],step:0};
    const width=955;
    for(let size=maximum;size>=20;size-=2){
      const font=weight+' '+size+'px "DM Sans",sans-serif';
      ctx.font=font;
      const lines=[];
      let line='';
      for(const word of text.split(' ')){
        const next=line?line+' '+word:word;
        if(ctx.measureText(next).width<=width){line=next;continue;}
        if(line)lines.push(line);
        line='';
        for(const character of word){
          if(ctx.measureText(line+character).width>width){lines.push(line);line='';}
          line+=character;
        }
      }
      if(line)lines.push(line);
      if(lines.length<=lineLimit || size===20){
        return {lines,font,step:Math.round(size*(weight>750?1.04:1.2))};
      }
    }
  }
  const blocks=[
    {...fit(kicker,700,50,1),color:accent},
    {...fit(headline,850,138,3),color:ink},
    {...fit(detail,550,52,3),color:ink}
  ].filter(block=>block.lines.length);
  const height=blocks.reduce((sum,block)=>sum+block.step*block.lines.length+24,0);
  let y=500-height/2;
  ctx.fillStyle=mark;
  ctx.fillRect(132,y-41,118,12);
  ctx.textAlign='left';
  ctx.textBaseline='middle';
  for(const block of blocks){
    ctx.fillStyle=block.color;
    ctx.font=block.font;
    for(const line of block.lines){
      ctx.fillText(line,126,y+block.step/2,955);
      y+=block.step;
    }
    y+=24;
  }
}
