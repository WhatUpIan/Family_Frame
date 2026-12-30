// Business controls use the same authenticated household session as the photo gallery.
function frameStudio(){
  const base='/business';
  const copy=Object.fromEntries(['sendHow','sendHint','emptyHint'].map(id=>[id,$(id).textContent]));
  let active=false, savedLogo=null, logo=null, background=null, generation=0;
  let number=null, timer, reviewRequest=0, promoRequest=0, promoSnapshot='';
  const cards=new Map();
  const urls=new Set();
  const objectURL=blob=>{
    const url=URL.createObjectURL(blob);
    urls.add(url);
    return url;
  };
  function release(url){
    if(urls.delete(url)) URL.revokeObjectURL(url);
  }
  function contactHint(){
    $('contactHint').textContent=$('newMode').value==='business'?
      'This person will manage approvals, branding and slides. Every photo they text also needs approval.':
      'This cellphone will be approved to send photos. Double-check it before sharing gallery access.';
  }
  $('newMode').onchange=contactHint;
  $('switchMode').onclick=action(async()=>{
    const warning=active?
      'Return to Personal? TVs set to “Follow this frame” or “Personal only” will show family photos. “Business only” TVs go dark when they refresh. Take down guest cards and check that every display is private first. Staff sessions end and Business content stays saved.':
      'Switch to Business? Anyone can text this number. Only reviewed photos and your promotions will appear. Your family gallery and sender list stay saved. Wait for every TV to refresh before showing it in public.';
    if(!confirm(warning))return;
    const change=await api('/mode','PUT',{mode:active?'personal':'business'});
    frameMode=change.mode;
    await refresh();
    $('currentMode').scrollIntoView({block:'nearest'});
  });

  async function loadAsset(blob){
    const img=new Image();
    img.src=objectURL(blob);
    try { await img.decode(); return img; }
    catch { release(img.src); throw new Error('Could not preview this image. Try a PNG or JPEG.'); }
  }
  function preview(){
    const ctx=$('mockup').getContext('2d'), w=960, h=540;
    const scale=Number($('scale').value), opacity=Number($('opacity').value);
    $('scaleValue').textContent=scale+'%';
    $('opacityValue').textContent=opacity+'%';
    ctx.fillStyle='#24221f';
    ctx.fillRect(0,0,w,h);
    if(background){
      const fit=Math.min(w/background.width,h/background.height);
      const width=background.width*fit, height=background.height*fit;
      ctx.drawImage(background,(w-width)/2,(h-height)/2,width,height);
    }else{
      const gradient=ctx.createLinearGradient(0,0,w,h);
      gradient.addColorStop(0,'#c05020');
      gradient.addColorStop(1,'#3e1c1d');
      ctx.fillStyle=gradient;
      ctx.fillRect(0,0,w,h);
      ctx.textAlign='center';
      ctx.fillStyle='#fff8ee';
      ctx.font='700 44px "DM Sans",sans-serif';
      ctx.fillText('Watermark preview',w/2,h/2+12);
    }
    if(!logo)return;
    const corner=$('corner').value, fit=Math.min(w*scale/100/logo.width,h/5/logo.height);
    const width=logo.width*fit, height=logo.height*fit;
    const x=corner.endsWith('left')?30:w-30-width;
    const y=corner.startsWith('top')?30:h-height-(x===30?117.5:48);
    ctx.globalAlpha=opacity/100;
    ctx.drawImage(logo,x,y,width,height);
    ctx.globalAlpha=1;
  }
  for(const id of ['corner','scale','opacity'])$(id).oninput=preview;
  function validate(file){
    if(file.size>10*1024*1024)throw new Error('Choose an image under 10 MB.');
    return file;
  }
  $('logoFile').onchange=async()=>{
    const current=generation;
    const file=$('logoFile').files[0];
    if(logo && logo!==savedLogo)release(logo.src);
    logo=savedLogo;
    try{
      if(file){
        const next=await loadAsset(validate(file));
        if(current===generation && $('logoFile').files[0]===file)logo=next;
        else release(next.src);
      }
    }catch(e){ if(current===generation){$('logoFile').value=''; error(e);} }
    preview();
  };
  function notice(message){
    $('studioStatus').textContent=message;
    $('studioStatus').scrollIntoView({block:'nearest'});
  }
  $('branding').onsubmit=action(async()=>{
    const current=generation;
    const file=$('logoFile').files[0];
    if(!file && !savedLogo)throw new Error('Choose a logo to use as your watermark.');
    if(file){
      await api(base+'/logo','PUT',validate(file));
      if(current!==generation)return;
      if(savedLogo)release(savedLogo.src);
      savedLogo=logo;
      $('logoFile').value='';
      $('removeLogo').hidden=false;
    }
    await api(base,'PUT',{corner:$('corner').value,scale:+$('scale').value,opacity:+$('opacity').value});
    if(current===generation)notice('Watermark saved. Your TVs will update on their next refresh.');
  });
  $('removeLogo').onclick=action(async()=>{
    if(!confirm('Remove the watermark from your TV photos?'))return;
    const current=generation;
    await api(base+'/logo','DELETE');
    if(current!==generation)return;
    if(logo)release(logo.src);
    if(savedLogo)release(savedLogo.src);
    savedLogo=logo=null;
    $('logoFile').value='';
    $('removeLogo').hidden=true;
    preview();
    notice('Watermark removed.');
  });
  $('rotation').onsubmit=action(async()=>{
    const current=generation;
    await api(base+'/rotation','PUT',{frequency:+$('frequency').value});
    if(current===generation)notice('Rotation saved. Any remaining promotions play at the end of the slideshow.');
  });
  const venue=frameVenue({loadAsset,objectURL,release,refreshPromos,updateQueue,notice});
  $('promoForm').querySelector('button').textContent='Review & publish →';
  $('promoForm').onsubmit=action(async()=>{
    const title=$('promoTitle').value.trim();
    if(!title)throw new Error('Give your promotion a title.');
    venue.upload(title,validate($('promoFile').files[0]));
  });
  const observer=new IntersectionObserver(entries=>{
    for(const entry of entries)if(entry.isIntersecting){
      observer.unobserve(entry.target);
      fetchImage(entry.target);
    }
  },{rootMargin:'200px'});
  async function fetchImage(img){
    if(!img.isConnected || img.dataset.loading || img.src)return;
    img.dataset.loading='yes';
    const current=generation;
    try{
      const blob=await api(img.dataset.path,'GET',undefined,true);
      if(current!==generation || !img.isConnected)return;
      img.src=objectURL(blob);
      await img.decode();
      if(current!==generation || !img.isConnected)return;
      const card=img.closest('article'), approve=card?.querySelector('.approve');
      if(approve && !card.dataset.busy)approve.disabled=false;
    }catch{
      release(img.src);
      img.removeAttribute('src');
      img.alt='Image unavailable. Refresh to try again.';
    }finally{delete img.dataset.loading;}
  }
  function thumbnail(path,alt){
    const img=node('img');
    img.alt=alt;
    img.dataset.path=path;
    observer.observe(img);
    return img;
  }
  function clearCards(id){
    for(const img of $(id).querySelectorAll('img')){
      observer.unobserve(img);
      release(img.src);
    }
    $(id).replaceChildren();
  }
  function promotions(items){
    const count=items.filter(item=>item.eligible).length;
    $('rotationSummary').hidden=!items.length;
    $('rotationSummary').textContent=count+' of '+countLabel(items.length,'promotion')+' in rotation';
    $('emptyHint').textContent=items.length?
      (count?'Your promotions can play on their own. Choose Preview slideshow to see them.':'Your promotions are paused or outside their scheduled hours. Check Business to make changes.'):
      'Approve a guest submission in Review or publish a promotional slide under Business.';
    const snapshot=JSON.stringify(items);
    if(promoSnapshot===snapshot)return;
    promoSnapshot=snapshot;
    clearCards('promos');
    for(const item of items){
      const path=base+'/promotions/'+item.id;
      const card=node('article',null,'promo');
      const picture=thumbnail(path,item.title);
      const timing=button('Schedule',()=>venue.edit({...item,preview:picture.src}));
      timing.classList.add('planButton');
      const state=item.invalid_schedule?'Check schedule':!item.active?'Paused':item.eligible?'In rotation':'Outside schedule';
      const info=node('div');
      info.append(node('strong',item.title),node('p',state,item.eligible?'onRotation':item.invalid_schedule?'promoProblem':''),
        node('p',venue.describe(item.schedule),'promotionRule'),timing,
        button(item.active?'Pause':'Resume',async()=>{
          const current=generation;
          await api(path,'PUT',{active:!item.active,version:item.version});
          if(current===generation)await refreshPromos();
        }),button('Delete',async()=>{
          if(!confirm('Permanently delete “'+item.title+'” from this frame?'))return;
          const current=generation;
          await api(path+'?version='+encodeURIComponent(item.version),'DELETE');
          if(current===generation)await refreshPromos();
        }));
      card.append(picture,info);
      $('promos').append(card);
    }
  }
  async function refreshPromos(){
    const current=++promoRequest;
    const state=await api(base);
    if(current===promoRequest && belongs(state))promotions(state.promotions);
  }
  function addReview(item){
    const path=base+'/review/'+item.id;
    const card=node('article',null,'panel pad');
    const label=node('label','Public caption');
    const caption=node('input');
    caption.maxLength=100;
    caption.dataset.key=item.id;
    caption.value=item.caption || '';
    label.append(caption);
    const picture=thumbnail(path,'Guest submission');
    const inspect=button('',async()=>{
      if(!picture.naturalWidth)return;
      $('reviewPhoto').src=picture.src;
      $('inspect').showModal();
    });
    inspect.className='inspect';
    inspect.setAttribute('aria-label','Enlarge guest photo');
    inspect.append(picture);
    const approve=button('Approve',()=>decide(true));
    approve.disabled=true;
    approve.className='approve';
    const reject=button('Reject',()=>decide(false));
    async function decide(publish){
      if(!publish && !confirm('Reject and permanently discard this submission?'))return;
      const current=generation;
      const other=publish ? reject : approve;
      card.dataset.busy='yes';
      other.disabled=true;
      let handled=false;
      try{
        if(publish)await api(path,'POST',{caption:caption.value});
        else await api(path,'DELETE');
      }catch(e){
        if(current!==generation)return;
        if(e.status!==404)throw e;
        handled=true;
      }finally{
        delete card.dataset.busy;
        other.disabled=!publish && !picture.naturalWidth;
      }
      if(current!==generation)return;
      ++reviewRequest;
      removeReview(item.id);
      await refresh();
      if(handled && current===generation)$('queueStatus').textContent='Someone already reviewed this photo. '+$('queueStatus').textContent;
    }
    card.append(inspect,label,approve,reject);
    if(!$('storeChoices').hidden){
      card.append(node('p',item.store_allowed?'Sender agreed to Appstore sharing. Check your own sharing choice before approving.':
        'No Appstore permission. Approval is for existing screens only.','hint'));
    }
    if(item.can_block){
      const block=button('Block guest',async()=>{
        if(card.dataset.busy || !confirm(blockNotice))return;
        const current=generation;
        approve.disabled=reject.disabled=true;
        try{
          await api(path+'/block','POST');
          if(generation===current)await refresh();
        }finally{
          approve.disabled=!picture.naturalWidth;
          reject.disabled=false;
        }
      });
      card.append(block);
    }
    $('requests').append(card);
    cards.set(item.id,{card,picture});
  }
  function removeReview(key){
    const entry=cards.get(key);
    if(!entry)return;
    const {card,picture}=entry;
    const focused=card.contains(document.activeElement);
    const sibling=card.nextElementSibling || card.previousElementSibling;
    if(picture.src && $('reviewPhoto').src===picture.src)$('inspect').close();
    observer.unobserve(picture);
    release(picture.src);
    card.remove();
    cards.delete(key);
    if(focused)(sibling?.querySelector('.inspect') || $('checkQueue')).focus({preventScroll:true});
  }
  function reviews(state){
    // Append arrivals in place. Existing inputs, focus, selection, image URLs
    // and an open inspection dialog survive both manual and automatic checks.
    const pending=new Set(state.pending.map(item=>item.id));
    for(const key of cards.keys())if(!pending.has(key))removeReview(key);
    for(const item of state.pending)if(!cards.has(item.id))addReview(item);
    venue.syncHours(state.expiry_hours);
    const n=state.pending.length;
    $('badge').textContent=n;
    const warning=state.low_space?'Storage is low. New submissions are paused. Contact your administrator. ':
      n+state.processing>=state.capacity?'Inbox full. Review photos to accept new submissions. ':'';
    const status=warning+(n?countLabel(n,'photo')+' awaiting review.':'You’re all caught up.')+
      (state.processing?' Processing '+state.processing+' more.':'')+' Updates automatically.'+
      (state.expiry_hours?' New approvals move to Removed photos after '+countLabel(state.expiry_hours,'hour')+'.':'');
    if($('queueStatus').textContent!==status)$('queueStatus').textContent=status;
  }
  function belongs(state){
    if(!active)return false;
    if(state.number===number)return true;
    clear();
    error(new Error('Your active frame changed. Reload to see its dashboard.'));
    return false;
  }
  function schedulePoll(){
    clearTimeout(timer);
    if(active && !document.hidden)timer=setTimeout(updateQueue,section==='review'?8000:30000);
  }
  async function updateQueue(){
    clearTimeout(timer);
    if(!active || document.hidden)return;
    const request=++reviewRequest;
    const promos=section==='studio'?++promoRequest:null;
    try{
      const state=await api(promos?base:base+'/review');
      if(request===reviewRequest && belongs(state)){
        reviews(state);
        if(promos===promoRequest)promotions(state.promotions);
      }
    }catch(e){
      if(request!==reviewRequest)return;
      if([401,403,409].includes(e.status)){clear();error(e);return;}
      $('queueStatus').textContent='Couldn’t check for new photos. We’ll retry automatically.';
    }finally{
      if(request===reviewRequest)schedulePoll();
    }
  }
  $('inspect').onclose=()=>$('reviewPhoto').removeAttribute('src');
  $('checkQueue').onclick=action(async()=>{
    for(const {picture} of cards.values())if(!picture.src)observer.observe(picture);
    await updateQueue();
  });
  $('reviewTab').addEventListener('click',updateQueue);
  $('studioTab').addEventListener('click',()=>queueMicrotask(updateQueue));
  document.addEventListener('visibilitychange',updateQueue);
  function clear(){
    active=false;
    number=null;
    ++generation;
    ++reviewRequest;
    ++promoRequest;
    promoSnapshot='';
    venue.clear();
    clearTimeout(timer);
    if($('inspect').open)$('inspect').close();
    $('reviewPhoto').removeAttribute('src');
    observer.disconnect();
    cards.clear();
    clearCards('requests');
    clearCards('promos');
    for(const url of urls)release(url);
    savedLogo=logo=background=null;
    $('branding').reset();
    $('promoForm').reset();
    $('rotation').reset();
    $('studioStatus').textContent='';
    $('queueStatus').textContent='';
    $('badge').textContent='0';
    $('reviewTab').hidden=$('tools').hidden=true;
    preview();
  }
  async function setup(a){
    const same=active && a.mode==='business' && a.number===number;
    if(!same)clear();
    active=a.mode==='business';
    number=active?a.number:null;
    const current=generation;
    $('enrollMode').hidden=!admin;
    contactHint();
    $('reviewTab').hidden=$('tools').hidden=!active;
    $('peopleTab').hidden=active;
    if(!admin && ((section==='people' && active) || (section==='review' && !active)))section='gallery';
    $('studioName').textContent=active?'Business':'Frame mode';
    $('currentMode').textContent=active?'Business mode':'Personal mode';
    $('switchMode').textContent=active?'Switch to Personal':'Switch to Business';
    $('modeHelp').textContent=active?
      'Anyone can text this number. Approve guest photos in Review. Your Personal gallery stays private.':
      'Only approved senders can add photos. For a public display, switch to Business to review guest photos, add your logo and publish promotional slides. Each mode has its own gallery.';
    $('sendHow').textContent=active?'Guests can text a photo and a short caption to this number.':copy.sendHow;
    $('sendHint').textContent=active?'Open Review to approve guest photos. The queue updates automatically.':copy.sendHint;
    $('addAction').textContent=active?'Text a photo':'Add photos';
    if(!active){
      $('rotationSummary').hidden=true;
      $('rotationSummary').textContent='';
      $('emptyHint').textContent=copy.emptyHint;
      return;
    }
    const queue=++reviewRequest, promos=++promoRequest;
    const settings=await api(base);
    if(current!==generation || !belongs(settings))return;
    if(!same)venue.setup(settings);
    if(queue===reviewRequest){reviews(settings);schedulePoll();}
    if(promos===promoRequest)promotions(settings.promotions);
    if(same)return;
    for(const name of ['scale','opacity','corner','frequency'])$(name).value=settings[name];
    $('removeLogo').hidden=!settings.logo;
    if(settings.logo){
      const img=await loadAsset(await api(base+'/logo','GET',undefined,true));
      if(current!==generation){release(img.src);return;}
      savedLogo=logo=img;
    }
    preview();
  }
  function previewPhoto(img){
    if(!active || !img.src)return;
    const current=generation;
    img.decode().then(()=>{
      if(current===generation && img.isConnected){background=img;preview();}
    }).catch(()=>{});
  }
  return {setup,contactHint,previewPhoto,clear,updateQueue};
}
