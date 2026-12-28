// State is scoped to the active frame. A preview never checks in as a device.
function frameDisplays(){
  const fields=Object.keys(choices);
  const form=$('screenForm'), edit=$('screenDialog'), player=$('slidePlayer');
  const layouts=['smart','fit','fill','pair'];
  const frames=['none','white','oak','walnut','gold','instant','holiday'];
  const surrounds=['blur','linen','black'];
  const durations=[10,15,30,60];
  let household=null, data=null, selectedScreen=null, serial=0, request=0;
  let playing=false, cursor=0, showing=[], preview=null, playerSerial=0;
  let objectUrl='', nextTimer, fadeTimer, safetyTimer;
  const zones=Intl.supportedValuesOf?.('timeZone')||[];
  const defaultZone=Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC';
  for(const name of new Set([defaultZone,'UTC',...zones])){
    $('zoneChoices').append(new Option(name,name));
  }
  for(const key of fields){
    const label=node('label', key[0].toUpperCase()+key.slice(1));
    const input=node('select');
    input.id='screen-'+key;
    choices[key].forEach((title,i)=>input.add(new Option(title,i)));
    label.append(input);
    $('screenStyle').append(label);
  }

  function reset(){
    ++serial;
    ++request;
    selectedScreen=null;
    household=data=null;
    if(edit.open)edit.close();
    stopPlayer();
    $('devices').replaceChildren();
    $('pauseAll').hidden=$('tvNotice').hidden=true;
    $('pairStatus').textContent='';
  }
  async function setup(a){
    const turn=++serial;
    household=a;
    await check(turn,true);
    if(turn===serial && scanned && $('digits').value)$('tv').before($('connect'));
  }
  async function check(turn=serial,report=false){
    if(!household || admin)return;
    const job=++request;
    try {
      const fresh=await api('/displays');
      if(job!==request || turn!==serial || !household || admin)return;
      if(fresh.business!==(household.mode==='business')){
        reset();
        clearPhotos();
        if(!refreshing)await refresh();
        else if(report)throw new Error('Your frame changed. Refresh before continuing.');
        return;
      }
      data=fresh;
      draw();
    }catch(e){
      if(report)throw e;
    }
  }
  function when(timestamp){
    if(!timestamp)return 'Waiting for a check-in';
    const delta=Math.max(0,Math.floor(Date.now()/1000)-timestamp);
    if(delta<120)return 'Checked in just now';
    if(delta<3600)return 'Checked in '+Math.floor(delta/60)+' min ago';
    if(delta<86400)return 'Checked in '+Math.floor(delta/3600)+' h ago';
    return 'Last check-in '+new Date(timestamp*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
  }
  function listName(id){
    return data.playlists.find(item=>item.id===id)?.name||'Playlist unavailable';
  }
  function draw(){
    const rows=data.screens, count=rows.length;
    const connected=rows.some(d=>!d.legacy || d.seen);
    if(household && connected!==household.connected){
      household.connected=connected;
      setupFlow(household);
    }
    const label=data.blanked?'Resume all TVs':'Pause all TVs';
    $('pauseGroup').textContent=$('pauseAll').textContent=label;
    $('pauseGroup').hidden=!count && !data.blanked;
    $('pauseAll').hidden=!data.blanked && !(data.business && count);
    $('tvNotice').hidden=!data.blanked;
    $('tvNotice').textContent='All TVs are paused. Connected screens will go dark on their next refresh. Your photos are still here.';
    $('frameStatus').textContent=data.blanked?'All TVs paused':count?
      rows.map(d=>d.name+(d.reason?' · '+d.reason:'')).join(' / '):'No paired TVs yet';
    $('manageTVs').textContent=count?'Manage TVs':'Connect a TV';
    $('frameStatus').classList.toggle('paired',!!count && !data.blanked);
    const stat=$('metrics').children[2];
    if(stat){
      stat.querySelector('strong').textContent=count;
      stat.querySelector('span').textContent='TV connections';
    }
    const focus=document.activeElement?.dataset.screenFocus;
    $('devices').replaceChildren();
    for(const d of rows){
      const card=node('article',null,'screenCard');
      const info=node('div');
      const heading=node('div',null,'screenTitle');
      heading.append(node('h3',d.name));
      if(d.reason)heading.append(node('span',d.reason,'screenBadge'));
      const platform=d.platform || (d.legacy?'Roku':'TV');
      const line=node('p',platform+' · '+when(d.seen),'screenTime');
      line.classList.toggle('recentlySeen',d.seen>0 && Date.now()/1000-d.seen<120);
      if(d.seen)line.title=new Date(d.seen*1000).toLocaleString();
      const options=[];
      if(d.audience!=='follow')options.push(d.audience==='personal'?'Personal only':'Business only');
      if(!data.business)options.push(listName(d.selection??data.default));
      options.push(d.style?'Custom style':d.id==='legacy'?'Remote settings':'Default style');
      if(d.quiet)options.push('Quiet '+d.quiet.start+'–'+d.quiet.end+' · '+d.quiet.zone);
      info.append(heading,line,node('p',options.join(' · '),'hint'));
      const bar=node('div',null,'screenActions');
      const control=(label,fn,variant='plain')=>{
        const el=button(label,fn);
        el.className=variant;
        el.dataset.screenFocus=d.id+label;
        el.setAttribute('aria-label',label+' · '+d.name);
        bar.append(el);
      };
      control('Preview',()=>startPlayer(d),'outline');
      control('Settings',()=>configure(d),'outline');
      control(d.blanked?'Resume':'Pause',()=>save(d,{blanked:!d.blanked}));
      if(!d.legacy)control('Disconnect',async()=>{
        if(!confirm('Disconnect '+d.name+'? You’ll need a new code to pair it again.'))return;
        await api('/devices/'+d.id,'DELETE');
        await refresh();
      });
      card.append(info,bar);
      $('devices').append(card);
    }
    if(focus)[...$('devices').querySelectorAll('button')].find(el=>el.dataset.screenFocus===focus)?.focus({preventScroll:true});
    $('issued').textContent=!count?'Connect your first TV below.':'';
  }
  async function toggle(){
    if(!data)return;
    const blanked=!data.blanked;
    if(!blanked && !confirm('Resume playback on all TVs? Individual pauses, mode locks and quiet hours still apply.'))return;
    await api('/displays','PUT',{context:data.context,blanked});
    await check(serial,true);
  }
  $('pauseAll').onclick=$('pauseGroup').onclick=action(toggle);
  $('checkScreens').onclick=action(()=>check(serial,true));

  function audienceHint(){
    const audience=$('screenAudience').value;
    $('audienceHelp').textContent=audience==='follow'?
      'This TV changes galleries when you switch modes. Choose Business only for public spaces.':
      'This TV goes dark when the frame switches to '+(audience==='business'?'Personal':'Business')+' mode.';
  }
  function showFields(){
    const active=$('quietToggle').checked;
    $('quietFields').hidden=!active;
    for(const input of $('quietFields').querySelectorAll('input')) input.disabled=!active;
    $('screenStyle').hidden=!$('customStyle').checked;
    audienceHint();
  }
  $('quietToggle').onchange=$('customStyle').onchange=showFields;
  $('screenAudience').onchange=audienceHint;
  function defaultStyle(d){
    return d?.id==='legacy'?[0,0,0,0,0]:data.style?.options||[0,0,0,0,0];
  }
  function configure(d){
    selectedScreen=d;
    $('screenName').value=d.name;
    $('screenAudience').value=d.audience;
    const source=$('screenSource');
    $('sourceRow').hidden=data.business;
    source.replaceChildren(new Option('Frame default · '+listName(data.default),'inherit'));
    for(const item of data.playlists)source.add(new Option(item.name,item.id));
    if(d.selection!=null && !data.playlists.some(p=>p.id===d.selection)){
      source.add(new Option('Unavailable · no photos',d.selection));
    }
    source.value=d.selection??'inherit';
    $('screenPause').checked=d.blanked;
    $('quietToggle').checked=!!d.quiet;
    $('quietStart').value=d.quiet?.start||'22:00';
    $('quietEnd').value=d.quiet?.end||'07:00';
    $('quietZone').value=d.quiet?.zone||defaultZone;
    $('customStyle').checked=!!d.style;
    fields.forEach((key,i)=>$('screen-'+key).selectedIndex=d.style?.[key]??defaultStyle(d)[i]);
    $('screenHint').textContent=d.legacy?
      'This controls every TV using this older package. Slideshow styles require Roku 2.5.':
      'Settings apply when this TV next requests its slideshow.';
    $('screenError').textContent='';
    showFields();
    edit.showModal();
  }
  async function save(d,changes){
    const {name,selection,style,quiet,blanked,audience,revision}=d;
    await api('/displays/'+d.id,'PUT',{context:data.context,name,selection,style,quiet,blanked,audience,revision,...changes});
    await check(serial,true);
  }
  $('closeScreen').onclick=()=>edit.close();
  form.onsubmit=action(async()=>{
    const d=selectedScreen;
    const quiet=$('quietToggle').checked?{start:$('quietStart').value,end:$('quietEnd').value,zone:$('quietZone').value.trim()}:null;
    const style=$('customStyle').checked?Object.fromEntries(fields.map(k=>[k,$('screen-'+k).selectedIndex])):null;
    const selection=$('screenSource').value;
    const audience=$('screenAudience').value;
    if(quiet && quiet.start===quiet.end){
      $('screenError').textContent='Choose two different times for quiet hours.';
      return;
    }
    if(d.audience==='business' && audience!=='business' &&
       !confirm('This TV will be allowed to show Personal photos. Is it in a private space?'))return;
    try{
      await save(d,{
        name:$('screenName').value.trim(),blanked:$('screenPause').checked,audience,quiet,style,
        selection:data.business?d.selection:selection==='inherit'?null:selection
      });
      edit.close();
    }catch(e){
      $('screenError').textContent=e.status===422?'Check the time and time zone. Choose a city from the list.':e.message;
      if(e.status===409)await check();
    }
  });

  function clearImage(){
    if(objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl='';
    $('viewerImage').removeAttribute('src');
    $('viewerImage').alt='';
    $('viewerImage').hidden=$('viewerCaption').hidden=true;
    $('viewerCaption').firstElementChild.textContent=$('viewerCaption').lastElementChild.textContent='';
  }
  function stopPlayer(){
    ++playerSerial;
    if(player.classList.contains('expanded') && document.fullscreenElement===document.documentElement)
      document.exitFullscreen().catch(()=>{});
    player.classList.remove('expanded');
    $('viewerFull').textContent='Full screen';
    if(player.open)player.close();
    clearTimeout(safetyTimer);
    clearTimeout(nextTimer);
    clearTimeout(fadeTimer);
    clearImage();
    preview=null;
    playing=false;
    showing=[];
    $('viewerName').textContent='';
  }
  function schedule(){
    clearTimeout(nextTimer);
    $('playSlides').textContent=playing?'Pause':'Play';
    if(playing && preview && showing.length>1){
      nextTimer=setTimeout(()=>showSlide(1),durations[preview.options[4]]*1000);
    }
  }
  function query(){
    return new URLSearchParams({screen:preview.id,pair:String(preview.options[0]===3),mode:preview.mode});
  }
  function watchPreview(){
    clearTimeout(safetyTimer);
    const currentPreview=preview;
    safetyTimer=setTimeout(async()=>{
      if(!currentPreview || preview!==currentPreview || !player.open)return;
      try{
        const fresh=await api('/displays/preview?'+query());
        if(preview!==currentPreview)return;
        if(fresh.blanked || (objectUrl && !fresh.photos.some(p=>p.id===showing[cursor]?.id))){
          stopPlayer();
          await check();
          return;
        }
        watchPreview();
      }catch(e){
        if(preview!==currentPreview)return;
        stopPlayer();
        if(e.status===409)clearPhotos();
        await check();
      }
    },8000);
  }
  async function showSlide(offset){
    if(!preview || !player.open)return;
    clearTimeout(nextTimer);
    clearTimeout(fadeTimer);
    const job=++playerSerial;
    const [layout,frame,surround,caption]=preview.options;
    const params=query();
    const status=$('viewerMessage');
    if(!showing.length)status.textContent='Preparing the slideshow…';
    const previous=showing[cursor]?.id;
    try {
      const current=await api('/displays/preview?'+params);
      if(job!==playerSerial)return;
      showing=current.blanked?[]:current.photos;
      const enabled=showing.length>1;
      $('prevSlide').disabled=$('playSlides').disabled=$('nextSlide').disabled=!enabled;
      if(!showing.length){
        clearImage();
        status.textContent=current.blanked?'This TV is paused or outside its playback schedule.':'No photos or slides in this playlist yet.';
        $('viewerCount').textContent='No slides';
        return;
      }
      const saved=showing.findIndex(item=>item.id===previous);
      cursor=saved<0?0:(saved+offset+showing.length)%showing.length;
      const pic=showing[cursor];
      const url=new URLSearchParams({screen:preview.id,mode:preview.mode,layout:layouts[layout],frame:frames[frame],bg:surrounds[surround]});
      const blob=await api('/displays/preview/'+pic.id+'?'+url,'GET',undefined,true);
      if(job!==playerSerial)return;
      clearImage();
      objectUrl=URL.createObjectURL(blob);
      const image=$('viewerImage');
      image.alt=pic.caption||pic.sender||'Slide';
      image.src=objectUrl;
      image.hidden=false;
      watchPreview();
      status.textContent='';
      $('viewerCount').textContent=(cursor+1)+' / '+showing.length;
      const plate=$('viewerCaption');
      plate.hidden=caption===2 || !(pic.sender || pic.caption);
      plate.firstElementChild.textContent=pic.sender;
      plate.lastElementChild.textContent=pic.caption;
      if(caption===0)fadeTimer=setTimeout(()=>plate.hidden=true,4000);
      schedule();
    }catch(e){
      if(job!==playerSerial)return;
      clearImage();
      if(e.status===409){
        stopPlayer();
        clearPhotos();
        await check();
        return;
      }
      status.textContent=e.status===404?'This slide has changed. Reopen the preview to update.':e.message;
      playing=false;
      schedule();
    }
  }
  function startPlayer(d=null,draft=false){
    const options=draft?fields.map(k=>$(k).selectedIndex):
      d?.style?fields.map(k=>d.style[k]):defaultStyle(d);
    preview={id:d?.id||'',options,mode:household.mode};
    playing=!matchMedia('(prefers-reduced-motion: reduce)').matches;
    $('viewerKind').textContent=draft?'Unsaved style preview':'Slideshow preview';
    $('viewerName').textContent=d?.name||household.name;
    $('viewerCount').textContent='';
    $('viewerFull').hidden=false;
    player.showModal();
    return showSlide(0);
  }
  $('tryShow').onclick=action(()=>startPlayer());
  $('sampleStyle').onclick=action(()=>startPlayer(null,true));
  $('closePlayer').onclick=stopPlayer;
  player.onclose=()=>{if(!player.open)stopPlayer();};
  $('prevSlide').onclick=()=>showSlide(-1);
  $('nextSlide').onclick=()=>showSlide(1);
  $('playSlides').onclick=()=>{playing=!playing;schedule();};
  $('viewerFull').onclick=action(async()=>{
    const expand=player.classList.toggle('expanded');
    $('viewerFull').textContent=expand?'Exit full screen':'Full screen';
    if(document.fullscreenEnabled){
      if(!expand && document.fullscreenElement)await document.exitFullscreen().catch(()=>{});
      else if(expand && !document.fullscreenElement)await document.documentElement.requestFullscreen().catch(()=>{});
    }
  });
  document.addEventListener('fullscreenchange',()=>{
    if(!document.fullscreenElement){
      player.classList.remove('expanded');
      $('viewerFull').textContent='Full screen';
    }
  });
  player.addEventListener('keydown',event=>{
    if(event.key==='ArrowLeft' || event.key==='ArrowRight'){
      event.preventDefault();
      if(showing.length>1)showSlide(event.key==='ArrowLeft'?-1:1);
    }
  });
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden && player.open)stopPlayer();
  });
  return {setup,reset,check};
}
