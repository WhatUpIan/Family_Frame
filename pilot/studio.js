// Business controls use the same authenticated household session as the photo gallery.
function frameStudio(){
  const base='/business';
  const copy=Object.fromEntries(['sendHow','sendHint','emptyHint'].map(id=>[id,$(id).textContent]));
  let active=false, savedLogo=null, logo=null, background=null, generation=0;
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
      'Return to Personal? All connected TVs will show your family gallery. Make sure every display is private. Business photos, reviews and slides will stay saved.':
      'Switch to Business? Anyone can text this number. Only reviewed photos and your promotions will appear. Your family gallery and sender list stay saved. Wait for every TV to refresh before showing it in public.';
    if(!confirm(warning))return;
    await api('/mode','PUT',{mode:active?'personal':'business'});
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
    const file=$('logoFile').files[0];
    if(logo && logo!==savedLogo)release(logo.src);
    logo=savedLogo;
    try{
      if(file){
        const next=await loadAsset(validate(file));
        if($('logoFile').files[0]===file)logo=next;
        else release(next.src);
      }
    }catch(e){ $('logoFile').value=''; error(e); }
    preview();
  };
  function notice(message){
    $('studioStatus').textContent=message;
    $('studioStatus').scrollIntoView({block:'nearest'});
  }
  $('branding').onsubmit=action(async()=>{
    const file=$('logoFile').files[0];
    if(!file && !savedLogo)throw new Error('Choose a logo to use as your watermark.');
    if(file){
      await api(base+'/logo','PUT',validate(file));
      if(savedLogo)release(savedLogo.src);
      savedLogo=logo;
      $('logoFile').value='';
      $('removeLogo').hidden=false;
    }
    await api(base,'PUT',{corner:$('corner').value,scale:+$('scale').value,opacity:+$('opacity').value});
    notice('Watermark saved. Your TVs will update on their next refresh.');
  });
  $('removeLogo').onclick=action(async()=>{
    if(!confirm('Remove the watermark from your TV photos?'))return;
    await api(base+'/logo','DELETE');
    if(logo)release(logo.src);
    if(savedLogo)release(savedLogo.src);
    savedLogo=logo=null;
    $('logoFile').value='';
    $('removeLogo').hidden=true;
    preview();
    notice('Watermark removed.');
  });
  $('rotation').onsubmit=action(async()=>{
    await api(base+'/rotation','PUT',{frequency:+$('frequency').value});
    notice('Rotation saved. Any remaining promotions play at the end of the slideshow.');
  });
  $('promoForm').onsubmit=action(async()=>{
    const title=$('promoTitle').value.trim();
    if(!title)throw new Error('Give your promotion a title.');
    await api(base+'/promotions?title='+encodeURIComponent(title),'POST',validate($('promoFile').files[0]));
    $('promoForm').reset();
    await refreshPromos();
    notice('Published. This slide will appear on your TVs at the next refresh.');
  });
  const observer=new IntersectionObserver(entries=>{
    for(const entry of entries)if(entry.isIntersecting){
      observer.unobserve(entry.target);
      fetchImage(entry.target);
    }
  },{rootMargin:'200px'});
  async function fetchImage(img){
    try{
      const blob=await api(img.dataset.path,'GET',undefined,true);
      if(!img.isConnected)return;
      img.src=objectURL(blob);
      await img.decode();
      const approve=img.closest('article')?.querySelector('.approve');
      if(approve)approve.disabled=false;
    }catch{ img.alt='Image unavailable. Refresh to try again.'; }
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
    clearCards('promos');
    for(const item of items){
      const path=base+'/promotions/'+item.id;
      const card=node('article',null,'promo');
      const info=node('div');
      info.append(node('strong',item.title),node('p',item.active?'Active':'Paused'),
        button(item.active?'Pause':'Resume',async()=>{
          await api(path,'PUT',{active:!item.active});
          await refreshPromos();
        }),button('Delete',async()=>{
          if(!confirm('Permanently delete “'+item.title+'” from this frame?'))return;
          await api(path,'DELETE');
          await refreshPromos();
        }));
      card.append(thumbnail(path,item.title),info);
      $('promos').append(card);
    }
  }
  async function refreshPromos(){
    promotions((await api(base)).promotions);
  }
  function reviews(state){
    // Retain any caption edits on other cards when one review is submitted.
    const drafts=new Map(Array.from($('requests').querySelectorAll('input'),el=>[el.dataset.key,el.value]));
    clearCards('requests');
    const n=state.pending.length;
    $('badge').textContent=n;
    const warning=state.low_space?'Storage is low. New submissions are paused. Contact your administrator. ':
      n+state.processing>=state.capacity?'Inbox full. Review photos to accept new submissions. ':'';
    $('queueStatus').textContent=warning+(n?countLabel(n,'photo')+' awaiting review.':'You’re all caught up.')+
      (state.processing?' Processing '+state.processing+' more. Refresh in a moment.':'');
    for(const item of state.pending){
      const path=base+'/review/'+item.id;
      const card=node('article',null,'panel pad');
      const label=node('label','Public caption');
      const caption=node('input');
      caption.maxLength=100;
      caption.dataset.key=item.id;
      caption.value=drafts.get(item.id)??item.caption;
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
      const approve=button('Approve',async()=>{
        await api(path,'POST',{caption:caption.value});
        await refresh();
      });
      approve.disabled=true;
      approve.className='approve';
      const reject=button('Reject',async()=>{
        if(!confirm('Reject and permanently discard this submission?'))return;
        await api(path,'DELETE');
        await refresh();
      });
      card.append(inspect,label,approve,reject);
      $('requests').append(card);
    }
  }
  $('inspect').onclose=()=>$('reviewPhoto').removeAttribute('src');
  $('checkQueue').onclick=action(refresh);

  async function setup(a){
    active=a.mode==='business';
    const current=++generation;
    observer.disconnect();
    for(const url of urls)release(url);
    savedLogo=logo=background=null;
    $('branding').reset();
    $('promoForm').reset();
    $('studioStatus').textContent='';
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
    $('sendHint').textContent=active?'Open Review and refresh the queue to approve new photos for display.':copy.sendHint;
    $('emptyHint').textContent=active?'Approve a guest submission in Review or publish a promotional slide under Business.':copy.emptyHint;
    if(!active){
      clearCards('requests');
      clearCards('promos');
      preview();
      return;
    }
    const settings=await api(base);
    if(current!==generation)return;
    for(const name of ['scale','opacity','corner','frequency'])$(name).value=settings[name];
    $('removeLogo').hidden=!settings.logo;
    reviews(settings);
    promotions(settings.promotions);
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
  return {setup,contactHint,previewPhoto};
}
