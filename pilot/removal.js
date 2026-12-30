// Every restore gets a visual check, including when a guest photo has no caption.
function removedPhotos(){
  const dialog=$('restorePhoto'), image=$('restoreImage');
  const list=$('deleted'), submit=$('confirmRestore'), cancel=$('cancelRestore');
  let item=null, generation=0, pending=false;
  function discard(img){
    if(img.src)URL.revokeObjectURL(img.src);
    img.removeAttribute('src');
  }
  const observer=new IntersectionObserver(entries=>{
    for(const {target:img,isIntersecting} of entries){
      if(!isIntersecting)continue;
      observer.unobserve(img);
      const current=generation;
      api('/removed/'+img.dataset.key+'?thumbnail=true','GET',undefined,true).then(blob=>{
        if(current===generation && img.isConnected)img.src=URL.createObjectURL(blob);
      }).catch(()=>{img.alt='Preview unavailable';});
    }
  },{rootMargin:'150px'});
  function dismiss(){
    $('blockRemoved').hidden=true;
    $('blockRemoved').disabled=false;
    submit.hidden=false;
    if(dialog.open)dialog.close();
    item=null;
    discard(image);
    $('restoreCaption').textContent=$('restoreMessage').textContent='';
    submit.disabled=true;
    pending=cancel.disabled=false;
  }
  function clear(){
    generation++;
    dismiss();
    observer.disconnect();
    for(const img of list.querySelectorAll('img'))discard(img);
    list.replaceChildren();
  }
  function summary(hours){
    if(hours===null)return 'The photo will return to your gallery and can appear on your TVs and in its previous albums.';
    const lifetime=hours?('It will expire again after '+(hours>=24?countLabel(hours/24,'day'):countLabel(hours,'hour'))+'.'):
      'It will stay available until you remove it.';
    return 'This photo can appear on public TVs immediately, without another review. '+lifetime;
  }
  async function review(photo,hours){
    dismiss();
    const current=item={key:photo.id,hours};
    $('restoreHeading').textContent=hours===null?'Restore this photo?':'Return this guest photo to TV?';
    $('restoreCaption').textContent=photo.sender+(photo.caption?' · '+photo.caption:'');
    $('restoreNote').textContent='';
    $('restoreMessage').textContent='Loading photo…';
    submit.textContent=hours===null?'Restore photo':'Restore to TV';
    dialog.showModal();
    cancel.focus();
    try{
      // The owner may have changed the lifetime since opening the dashboard.
      const [blob,policy]=await Promise.all([
        api('/removed/'+photo.id,'GET',undefined,true),
        hours===null?null:api('/business/review')
      ]);
      if(item!==current)return;
      if(hours!==null){
        if(!Number.isInteger(policy.expiry_hours))throw new Error('Missing lifetime');
        current.hours=policy.expiry_hours;
      }
      $('restoreNote').textContent=summary(current.hours);
      image.src=URL.createObjectURL(blob);
      await image.decode();
      if(item!==current)return;
      $('blockRemoved').hidden=!photo.can_block;
      submit.disabled=submit.hidden=!!photo.blocked;
      if(photo.blocked){
        $('restoreHeading').textContent='Blocked guest';
        $('restoreNote').textContent='This photo is out of rotation and cannot be restored while the guest is blocked.';
      }
      $('restoreMessage').textContent='';
    }catch{
      if(item!==current)return;
      discard(image);
      $('restoreMessage').textContent='Couldn’t load the photo. Close this preview and refresh the gallery.';
    }
  }
  dialog.addEventListener('cancel',event=>{
    event.preventDefault();
    if(!pending)dismiss();
  });
  cancel.onclick=dismiss;
  $('blockRemoved').onclick=async()=>{
    if(!item || pending || $('blockRemoved').hidden || !confirm(blockNotice))return;
    const current=item;
    pending=submit.disabled=cancel.disabled=$('blockRemoved').disabled=true;
    try{
      await api('/business/review/'+current.key+'/block','POST');
    }catch(e){
      if(item!==current)return;
      $('restoreMessage').textContent=e.message;
      pending=submit.disabled=cancel.disabled=$('blockRemoved').disabled=false;
      return;
    }
    if(item!==current)return;
    dismiss();
    try{await refresh();}catch{error(new Error('Guest blocked. Refresh to update your gallery.'));}
  };
  submit.onclick=async()=>{
    if(!item || pending || submit.disabled)return;
    const current=item;
    pending=submit.disabled=cancel.disabled=true;
    $('restoreMessage').textContent='Restoring…';
    try{
      const policy=current.hours===null?'':'?lifetime='+current.hours;
      await api('/restore/'+current.key+policy,'POST');
    }catch(e){
      if(current!==item)return;
      $('restoreMessage').textContent=e.message;
      pending=cancel.disabled=false;
      return;
    }
    if(current!==item)return;
    dismiss();
    try{
      await refresh(current.key);
      const target=$('bin').hidden?$('refresh'):$('binTitle');
      target.focus({preventScroll:true});
    }catch{
      error(new Error('Photo restored. Refresh to update your gallery.'));
    }
  };
  function draw({photos,lifetime}){
    clear();
    $('bin').hidden=!photos.length;
    $('binTitle').textContent='Removed photos ('+photos.length+')';
    let shown=0;
    function more(){
      const end=Math.min(shown+16,photos.length);
      while(shown<end){
        const photo=photos[shown++];
        const row=node('div',null,'row');
        const img=node('img');
        img.alt='';
        img.dataset.key=photo.id;
        const label=photo.sender+' · '+(photo.caption||'No caption');
        const choice=button('Review',()=>review(photo,lifetime));
        choice.setAttribute('aria-haspopup','dialog');
        choice.setAttribute('aria-label','Review removed photo '+shown+' from '+photo.sender+' for restoration');
        row.append(img,node('span',label),choice);
        list.append(row);
        observer.observe(img);
      }
      if(shown<photos.length){
        const next=button('Show more removed photos',()=>{
          next.remove();
          const previous=list.childElementCount;
          more();
          list.children[previous].querySelector('button').focus();
        });
        list.append(next);
      }
    }
    more();
  }
  return {clear,draw};
}
