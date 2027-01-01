// Personal tools share the signed-in gallery, selection and authenticated image URLs.
function frameLibrary(){
  const recent = document.querySelector('#gallery .recent h2');
  const emptyTitle = document.querySelector('#empty h2');
  const originals = {recent:recent.textContent, empty:emptyTitle.textContent, send:$('sendTitle').textContent};
  $('preview').append($('photoActions'));
  $('sendHow').before($('libraryUpload'));
  $('refresh').before($('browseActions'));
  recent.parentElement.after($('photoSearch'),$('bulkActions'));

  let info=null, household='', selectedPic=null, filterId='', generation=0;
  let photosById=new Map(), edits=new Map(), operation=null, batch=null, draft=null, captionDraft=null;
  const picked=new Set(), query=$('photoQuery');
  const searchHint='Find photos by sender or caption.';
  let choosing=false, finding=null, shown=[];
  const downloads=new Set();
  let zipItems=null, lastZip=null;
  const album = id => info?.albums.find(item=>item.id===id);
  const name = id => id===''?'All photos':id==='favorites'?'Favorites':album(id)?.name;
  const valid = token => token===operation && info && token.context===info.context;
  const metadata = id => edits.get(id) || {favorite:false,turns:0,view:id};
  const opened = id => $(id).open;
  function busy(){
    return Boolean(operation || opened('albumEditor') || opened('captionEditor') || opened('sendPhoto') || opened('zipOptions'));
  }
  function request(path,method='GET',data,binary=false,sharing){
    if(!info) throw new Error('Refresh to see the current frame.');
    const join = path.includes('?')?'&':'?';
    return api('/library'+path+join+'context='+encodeURIComponent(info.context),method,data,binary,sharing);
  }
  function message(id,text='',failed=false){
    $(id).textContent=text;
    $(id).classList.toggle('libraryError',failed);
  }
  function availability(){
    const waiting=!!operation || !info;
    for(const id of ['libraryAll','libraryFavorites','albumFilter','newAlbum','editAlbum','setDefault','favoritePhoto',
                     'editCaption','rotatePhoto','downloadPhoto'])$(id).disabled=waiting || choosing;
    for(const id of ['saveCaption','cancelCaption','saveAlbum','cancelAlbum','deleteAlbum','chooseView','orderView',
                     'albumName','albumSearch','captionText','findPhotos','selectPhotos','clearPhotoQuery','photoQuery',
                     'saveZip','cancelZip','zipCaptions']){
      $(id).disabled=waiting;
    }
    $('albumChoices').inert=$('albumOrder').inert=waiting;
    $('fileDrop').disabled=waiting || info.low_space || info.used>=info.limit;
    $('familyUpload').disabled=waiting || $('uploadChoice').hidden;
    $('uploadRules').disabled=waiting;
    if(choosing)selectionSummary();
  }
  for(const id of ['captionEditor','albumEditor','zipOptions'])$(id).oncancel=e=>{if(operation)e.preventDefault();};
  function run(task,errorId='libraryStatus'){
    return async event=>{
      event.preventDefault();
      if(!info || operation)return;
      const token=operation={context:info.context};
      availability();
      message(errorId);
      try { await task(token); }
      catch(e){ if(valid(token))message(errorId,e.message,true); }
      finally{
        if(operation===token){
          operation=null;
          availability();
          if(token.focus){
            const target=$(token.focus);
            (target.closest('[hidden]')?$('libraryAll'):target).focus();
          }
        }
      }
    };
  }
  function reset(){
    generation++;
    if(info && opened('sendPhoto'))$('sendPhoto').close();
    for(const id of ['captionEditor','albumEditor','zipOptions'])if(opened(id))$(id).close();
    info=operation=selectedPic=batch=captionDraft=null;
    household=filterId='';
    clearBrowse();
    clearGrid();
    clearCache();
    edits.clear();
    photosById.clear();
    for(const url of downloads)URL.revokeObjectURL(url);
    downloads.clear();
    lastZip=null;
    resetZip();
    $('libraryTools').hidden=$('libraryUpload').hidden=$('photoActions').hidden=true;
    $('albumFilter').replaceChildren();
    $('captionForm').reset();
    $('uploadSpace').textContent='';
    $('captionLength').textContent='';
    $('sendTitle').textContent=originals.send;
    recent.textContent=originals.recent;
    emptyTitle.textContent=originals.empty;
    for(const id of ['libraryStatus','libraryNow','uploadMessage','captionError','albumError'])message(id);
    clearUploads();
    clearAlbum();
    availability();
  }
  async function setup(a){
    if(a.role==='admin' || a.mode!=='personal'){
      reset();
      if(a.mode==='business')emptyTitle.textContent='No approved guest photos yet';
      return;
    }
    if(household && household!==a.number)reset();
    const ticket=++generation;
    const next=await api('/library');
    if(ticket!==generation)return;
    if(info && info.context!==next.context)reset();
    household=a.number;
    info=next;
    edits=new Map(info.edits.map(item=>[item.id,item]));
    if(!name(filterId)){filterId='';clearBrowse();}
    $('sendTitle').textContent='Add photos';
    $('libraryTools').hidden=$('libraryUpload').hidden=false;
    $('uploadSpace').textContent=info.low_space || info.used>=info.limit?
      'Storage is full. Contact your frame organizer before adding photos.':
      (info.used/1048576).toFixed(1)+' of '+(info.limit/1048576).toLocaleString()+' MB saved, including removed photos.';
    renderFilters();
  }
  function renderFilters(){
    for(const [id,value] of [['libraryAll',''],['libraryFavorites','favorites']]){
      $(id).setAttribute('aria-pressed',filterId===value);
    }
    const menu=$('albumFilter');
    menu.replaceChildren(new Option('Albums',''));
    menu.hidden=!info.albums.length;
    const destination=$('bulkAlbum');
    destination.replaceChildren(new Option('Add to album',''),new Option('New album','new'));
    destination.options[0].disabled=true;
    for(const item of info.albums){
      menu.add(new Option(item.name,item.id));
      if(item.id!==filterId)destination.add(new Option(item.name,item.id));
    }
    availability();
    menu.value=album(filterId)?.id || '';
    menu.classList.toggle('chosen',!!menu.value);
    $('editAlbum').hidden=!menu.value;
    $('setDefault').hidden=info.selection===filterId || !!query.value.trim();
    const source=name(info.selection);
    message('libraryNow',source?'TV default · '+source:'Default album deleted. Choose a new TV default.',!source);
  }
  function filter(list){
    if(!info)return list;
    stopFinding();
    const active=document.activeElement?.closest('#photos .thumbnail')?.querySelector('img').dataset.id;
    photosById=new Map(list.map(pic=>[pic.id,pic]));
    // Keep only image versions still in the active household feed. This also
    // avoids re-downloading unchanged photos when an incoming photo refreshes it.
    const live=new Set(list.map(pic=>metadata(pic.id).view));
    if(full && !live.has(full.view))full=null;
    for(const view of gridCache.keys())if(!live.has(view))gridCache.delete(view);
    const current=album(filterId);
    const group=current?current.photos.map(id=>photosById.get(id)).filter(Boolean):
      filterId==='favorites'?list.filter(pic=>metadata(pic.id).favorite):list;
    const terms=words(query.value);
    shown=terms.length?group.filter(pic=>matches(pic,terms)):group;
    $('browseActions').hidden=!list.length && !choosing && $('photoSearch').hidden;
    $('selectPhotos').hidden=!group.length && !choosing;
    $('setDefault').hidden=info.selection===filterId || !!terms.length;
    $('searchResults').textContent=terms.length?shown.length+' of '+group.length+' shown · Search doesn’t change your TV.':searchHint;
    recent.textContent=filterId?name(filterId)+' · '+group.length:originals.recent;
    emptyTitle.textContent=terms.length?'No matching photos':current?'An empty album':filterId?'No favorites yet':originals.empty;
    $('emptyHint').textContent=terms.length?'Try a different sender or caption, or clear your search.':
      current?'Choose Edit album to add photos in the order you like.':
      filterId?'Open All photos and tap the heart on a photo you love.':
      'Choose Add photos to upload a photo or send one by text.';
    if(choosing){
      const eligible=new Set(group.map(pic=>pic.id));
      for(const key of picked)if(!eligible.has(key))picked.delete(key);
      selectionSummary();
    }
    if(active)queueMicrotask(()=>{
      if(document.activeElement===document.body)
        (pictures.find(item=>item.pic.id===active)?.thumb || $('findPhotos')).focus({preventScroll:true});
    });
    return shown;
  }
  function select(pic){
    selectedPic=info?pic:null;
    $('photoActions').hidden=!selectedPic;
    if(!selectedPic){clearGrid();return;}
    $('favoritePhoto').setAttribute('aria-pressed',metadata(pic.id).favorite);
    if(filterId || query.value.trim())$('sender').textContent='Photo '+(selected+1)+' of '+pictures.length+' · '+pic.sender;
    if(choosing || !pictures[0]?.thumb.dataset.marked)markTiles();
  }
  // Search only the current household snapshot. Both the gallery and album
  // picker match all words across sender and caption, in any order.
  function fold(value){return value.normalize('NFC').toLocaleLowerCase();}
  function words(text){return fold(text).trim().split(/\s+/).filter(Boolean);}
  function matches(pic,terms){
    const text=fold(pic.sender+' '+(pic.caption || ''));
    return terms.every(term=>text.includes(term));
  }
  function localPhotos(keep=selectedPic?.id){
    return photos(keep,undefined,{photos:[...photosById.values()]});
  }
  function stopFinding(){
    clearTimeout(finding);
    finding=null;
    $('photos').inert=$('preview').inert=false;
  }
  function search(open){
    stopFinding();
    $('findPhotos').setAttribute('aria-expanded',open);
    $('photoSearch').hidden=!open;
    $('searchResults').textContent=open?searchHint:'';
    if(!open)query.value='';
  }
  function clearBrowse(){
    search(false);
    selecting(false);
    shown=[];
    $('browseActions').hidden=true;
    $('bulkAlbum').replaceChildren();
    $('selectionInfo').textContent='';
  }
  $('findPhotos').onclick=()=>{
    const opening=$('photoSearch').hidden;
    search(opening);
    if(opening)query.focus();
    else localPhotos();
  };
  query.oninput=()=>{
    clearTimeout(finding);
    // During the short delay, the old tiles must not be acted on by mistake.
    $('photos').inert=$('preview').inert=true;
    $('setDefault').hidden=true;
    finding=setTimeout(()=>{if(info)localPhotos();},120);
    if(choosing)selectionSummary();
  };
  $('clearPhotoQuery').onclick=()=>{
    query.value='';
    localPhotos();
    query.focus();
  };
  $('gallery').addEventListener('keydown',e=>{
    if(!info || operation || e.key!=='Escape' || document.querySelector('dialog[open]'))return;
    if(e.target===query || (!choosing && !$('photoSearch').hidden)){
      e.preventDefault();
      search(false);
      localPhotos();
      $('findPhotos').focus();
    }else if(choosing){
      e.preventDefault();
      selecting(false);
      $('selectPhotos').focus();
    }
  });

  // The active preview and the multi-selection are independent. Keep choices
  // by stable ID through searches and refreshes, never by a tile's position.
  function markTiles(){
    for(const [index,{thumb,pic}] of pictures.entries()){
      thumb.classList.toggle('hasHeart',metadata(pic.id).favorite);
      thumb.dataset.marked='1';
      thumb.setAttribute('aria-pressed',choosing?picked.has(pic.id):index===selected);
      thumb.setAttribute('aria-label',(choosing?'Select':'View')+' photo '+(index+1)+' from '+pic.sender+(pic.caption?' · '+pic.caption:''));
    }
  }
  function selecting(active){
    choosing=active;
    picked.clear();
    $('gallery').classList.toggle('choosingPhotos',active);
    $('bulkActions').hidden=!active;
    if(active)$('bulkActions').prepend($('libraryStatus'));
    else $('libraryTools').append($('libraryStatus'));
    $('selectPhotos').setAttribute('aria-pressed',active);
    $('selectPhotos').querySelector('span').textContent=active?'Done':'Select';
    if(info){markTiles();availability();}
  }
  function selectionSummary(){
    const count=picked.size;
    const visible=shown.reduce((n,pic)=>n+Number(picked.has(pic.id)),0);
    const hidden=count-visible;
    const room=100-count;
    const remaining=shown.length-visible;
    $('selectionInfo').textContent=count+' selected'+(hidden?' · '+hidden+' hidden by search':'');
    $('chooseShown').textContent=!room?'100 maximum':remaining>room?(count?'Select '+room+' more':'Select first 100'):
      query.value.trim()?'Select matches':'Select all';
    const waiting=!!operation || !!finding;
    $('chooseShown').disabled=waiting || !room || !remaining;
    for(const id of ['clearChosen','bulkFavorite','bulkAlbum','bulkRemove','bulkDownload'])$(id).disabled=waiting || !count;
    const allMarked=count && [...picked].every(id=>metadata(id).favorite);
    $('bulkFavorite').textContent=allMarked?'Unfavorite':'Favorite';
    $('bulkFavorite').setAttribute('aria-label',allMarked?'Remove selected photos from favorites':'Add selected photos to favorites');
    $('bulkRemove').hidden=!album(filterId);
  }
  $('selectPhotos').onclick=()=>{
    message('libraryStatus');
    selecting(!choosing);
  };
  $('photos').addEventListener('click',event=>{
    const thumb=event.target.closest('.thumbnail');
    if(!choosing || !thumb)return;
    event.preventDefault();
    event.stopPropagation();
    if(operation)return;
    message('libraryStatus');
    const id=thumb.querySelector('img').dataset.id;
    if(!picked.delete(id)){
      if(picked.size>=100)return message('libraryStatus','Choose up to 100 photos at a time.',true);
      picked.add(id);
    }
    thumb.setAttribute('aria-pressed',picked.has(id));
    selectionSummary();
  },true);
  $('chooseShown').onclick=()=>{
    for(const pic of shown){
      if(picked.size>=100)break;
      picked.add(pic.id);
    }
    markTiles();
    selectionSummary();
  };
  $('clearChosen').onclick=()=>{message('libraryStatus');selecting(true);};
  $('bulkFavorite').onclick=run(async token=>{
    const ids=[...picked], favorite=!ids.every(id=>metadata(id).favorite);
    await request('/favorites','PUT',{photos:ids,favorite});
    if(!valid(token))return;
    for(const id of ids)edits.set(id,{...metadata(id),favorite});
    selecting(false);
    await localPhotos();
    message('libraryStatus',countLabel(ids.length,'photo')+(favorite?' added to favorites.':' removed from favorites.'));
    token.focus='selectPhotos';
  });
  $('bulkAlbum').onchange=()=>{
    const key=$('bulkAlbum').value;
    $('bulkAlbum').value='';
    if(!key || !picked.size)return;
    const item=album(key);
    const ids=[...new Set([...(item?.photos || []),...picked])];
    const added=ids.length-(item?.photos.length || 0);
    if(!added)return message('libraryStatus','These photos are already in that album.');
    if(ids.length+(item?.removed || 0)>100)
      return message('libraryStatus','That album would exceed 100 photos. Choose fewer or start a new album.',true);
    openAlbum(item,ids);
  };
  $('bulkRemove').onclick=()=>{
    const item=album(filterId);
    if(!item || !picked.size)return;
    openAlbum(item,item.photos.filter(id=>!picked.has(id)));
  };
  // The write already succeeded. A failed follow-up refresh should not ask
  // someone to resubmit a saved album or repeat an upload.
  async function syncDashboard(token,keep=''){
    try{await refresh(keep);return '';}
    catch(e){
      if(!valid(token))return '';
      if(!e.status || e.status>=500){
        renderFilters();
        await localPhotos(keep);
      }
      return ' Refresh for the latest gallery.';
    }
  }
  async function browse(value,token){
    filterId=value;
    renderFilters();
    await localPhotos('');
    if(valid(token) && !pictures.length)select(null);
  }
  $('libraryAll').onclick=run(token=>browse('',token));
  $('libraryFavorites').onclick=run(token=>browse('favorites',token));
  $('albumFilter').onchange=run(token=>browse($('albumFilter').value,token));
  $('setDefault').onclick=run(async token=>{
    const count=pictures.length;
    const summary=count?'TVs following this default will show '+name(filterId)+'.':'This selection is empty. TVs following this default will have no photos to show.';
    if(!confirm(summary+' TVs with their own album keep their selection. Continue?'))return;
    const result=await request('/selection','PUT',{selection:filterId,previous:info.selection});
    if(!valid(token))return;
    info.selection=result.selection;
    renderFilters();
    const note=await syncDashboard(token,selectedPic?.id);
    if(valid(token))message('libraryStatus','TV default updated. Changes appear on the next TV refresh.'+note);
  });

  async function updatePhoto(token,pic,values,version=metadata(pic.id).view){
    const saved=await request('/photos/'+pic.id,'PATCH',{...values,version});
    if(!valid(token))return;
    edits.set(pic.id,saved);
    const current=photosById.get(pic.id);
    if(current)current.caption=saved.caption;
    await localPhotos();
  }
  $('favoritePhoto').onclick=run(token=>{
    token.focus='favoritePhoto';
    return updatePhoto(token,selectedPic,{favorite:!metadata(selectedPic.id).favorite});
  });
  $('rotatePhoto').onclick=run(token=>{
    token.focus='rotatePhoto';
    return updatePhoto(token,selectedPic,{turns:(metadata(selectedPic.id).turns+1)%4});
  });
  $('editCaption').onclick=()=>{
    if(!selectedPic || operation)return;
    captionDraft={pic:selectedPic,version:metadata(selectedPic.id).view};
    $('captionText').value=selectedPic.caption || '';
    $('captionText').oninput();
    message('captionError');
    $('captionEditor').showModal();
    $('captionText').focus();
  };
  $('captionText').oninput=()=>$('captionLength').textContent=$('captionText').value.length+' / 100';
  $('cancelCaption').onclick=()=>$('captionEditor').close();
  $('captionForm').onsubmit=run(async token=>{
    await updatePhoto(token,captionDraft.pic,{caption:$('captionText').value},captionDraft.version);
    if(valid(token)){
      $('captionEditor').close();
      token.focus='editCaption';
    }
  },'captionError');
  function saveFile(file,filename){
    const link=node('a');
    link.download=filename;
    const url=link.href=URL.createObjectURL(file);
    if(filename.endsWith('.zip')){
      if(lastZip && downloads.delete(lastZip))URL.revokeObjectURL(lastZip);
      lastZip=url;
    }
    downloads.add(url);
    link.click();
    setTimeout(()=>{
      if(downloads.delete(url))URL.revokeObjectURL(url);
      if(lastZip===url)lastZip=null;
    },30000);
  }
  $('downloadPhoto').onclick=run(async token=>{
    token.focus='downloadPhoto';
    const key=selectedPic.id;
    const file=await request('/photos/'+key+'/download','GET',undefined,true);
    if(valid(token))saveFile(file,'Framelee-'+key.slice(-8)+'.jpg');
  });

  function resetZip(){
    zipItems=null;
    $('zipForm').reset();
    $('zipTitle').textContent='Download photos';
    $('zipHidden').hidden=true;
    for(const id of ['zipOrder','zipHidden','zipStatus'])message(id);
  }
  $('bulkDownload').onclick=()=>{
    if(!info || operation || !choosing || !picked.size)return;
    resetZip();
    // A search can hide selected photos. Keep their places in the original
    // gallery or album order, regardless of the order in which they were picked.
    const source=album(filterId);
    zipItems=(source?.photos || [...photosById.keys()]).filter(id=>picked.has(id));
    const hidden=zipItems.length-shown.filter(pic=>picked.has(pic.id)).length;
    $('zipTitle').textContent='Download '+countLabel(zipItems.length,'photo');
    $('zipOrder').textContent='Files are numbered in '+(source?'album':'gallery')+' order. Up to 100 photos and 40 MB per ZIP.';
    $('zipHidden').hidden=!hidden;
    if(hidden)$('zipHidden').textContent='Your ZIP includes '+countLabel(hidden,'photo')+' hidden by search.';
    $('zipOptions').showModal();
    $('zipCaptions').focus();
  };
  $('cancelZip').onclick=()=>$('zipOptions').close();
  $('zipOptions').onclose=()=>{if(!opened('zipOptions'))resetZip();};
  $('zipForm').onsubmit=run(async token=>{
    token.focus='cancelZip';
    if(!zipItems?.length || zipItems.length!==picked.size || !zipItems.every(id=>picked.has(id)))
      throw new Error('Your selection changed. Close this window and check your photos.');
    message('zipStatus','Preparing your ZIP…');
    const data={photos:zipItems,captions:$('zipCaptions').checked};
    const file=await request('/export','POST',data,true);
    if(!valid(token) || !opened('zipOptions'))return;
    saveFile(file,'Framelee-photos.zip');
    $('zipOptions').close();
    message('libraryStatus','ZIP download started for '+countLabel(data.photos.length,'photo')+'.');
    token.focus='bulkDownload';
  },'zipStatus');

  function clearUploads(){
    $('photoFiles').value='';
    $('uploadResults').replaceChildren();
    $('uploadProgress').hidden=$('stopUploads').hidden=$('viewUploads').hidden=true;
    $('uploadProgress').value=0;
    $('gallery').classList.remove('photoDrag');
    $('fileDrop').classList.remove('photoDrag');
  }
  async function upload(files){
    if(!info || operation || !files.length || $('fileDrop').disabled)return;
    const token=operation=batch={context:info.context};
    const sharing=family.takeUpload();
    clearUploads();
    availability();
    $('stopUploads').disabled=false;
    $('uploadProgress').hidden=$('stopUploads').hidden=false;
    $('uploadProgress').max=files.length;
    let added=0, failed=0;
    try{
      for(const [index,file] of files.entries()){
        if(!valid(token) || token.stop)break;
        message('uploadMessage','Adding '+(index+1)+' of '+files.length+' · '+file.name);
        try{
          if(file.size>10*1024**2)throw new Error('Choose a photo up to 10 MB.');
          if(!file.size || (file.type && !['image/jpeg','image/png','image/webp'].includes(file.type)))
            throw new Error('Choose a JPEG, PNG or WebP.');
          await request('/upload','POST',file,false,sharing);
          added++;
        }catch(e){
          if(!valid(token))return;
          failed++;
          $('uploadResults').append(node('li',file.name+' — '+e.message));
          if([401,403,409,412,428,507].includes(e.status))token.stop=true;
        }
        if(valid(token))$('uploadProgress').value=index+1;
      }
      if(!valid(token))return;
      let note='';
      if(added){
        filterId='';
        clearBrowse();
        note=await syncDashboard(token);
      }
      if(!valid(token))return;
      const remaining=files.length-added-failed;
      const result=countLabel(added,'photo')+' added.'+(failed?' '+failed+' failed.':'')+(remaining?' '+remaining+' skipped.':'');
      message('uploadMessage',result+note);
      message('libraryStatus',result+note,failed>0);
      $('viewUploads').hidden=!added || !!note;
    }catch(e){if(valid(token))message('uploadMessage',e.message,true);}
    finally{
      if(valid(token)){
        operation=batch=null;
        availability();
        $('stopUploads').hidden=true;
      }
    }
  }
  $('fileDrop').onclick=()=>$('photoFiles').click();
  $('photoFiles').onchange=()=>upload(Array.from($('photoFiles').files));
  $('stopUploads').onclick=()=>{
    if(batch)batch.stop=true;
    $('stopUploads').disabled=true;
  };
  $('viewUploads').onclick=()=>{
    $('sendPhoto').close();
    showSection('gallery');
    $('preview').focus();
  };
  function dragTarget(event){
    if(!info || !event.dataTransfer?.types.includes('Files'))return;
    const target=opened('sendPhoto')?$('fileDrop'):$('gallery');
    if(target===$('gallery') && (target.hidden || document.querySelector('dialog[open]') || !target.contains(event.target)))return;
    event.preventDefault();
    if(!operation && !$('fileDrop').disabled)return target;
  }
  document.addEventListener('dragover',event=>dragTarget(event)?.classList.add('photoDrag'));
  document.addEventListener('dragleave',event=>{
    for(const id of ['fileDrop','gallery'])if(!$(id).contains(event.relatedTarget))$(id).classList.remove('photoDrag');
  });
  document.addEventListener('drop',event=>{
    const target=dragTarget(event);
    for(const id of ['fileDrop','gallery'])$(id).classList.remove('photoDrag');
    if(!target)return;
    if(!opened('sendPhoto'))$('addPhotos').click();
    upload(Array.from(event.dataTransfer.files));
  });

  // Large grids keep a bounded cache of small authenticated JPEGs and at most
  // one full preview. The parent handles small galleries and Business as usual.
  const gridCache=new Map(), gridQueue=new Set(), nearby=new WeakSet();
  let featured=null, full=null, loadingFull=0, loadingSmall=0;
  function clearCache(){gridCache.clear();full=null;}
  function clearGrid(){
    featured=null;
    tileObserver.disconnect();
    gridQueue.clear();
    // clearPhotos revokes the remaining tile URLs when it replaces the grid.
  }
  function release(img){
    if(img.src)URL.revokeObjectURL(img.src);
    img.removeAttribute('src');
    delete img.dataset.large;
  }
  function showPhoto(img,blob){
    release(img);
    img.src=URL.createObjectURL(blob);
    img.classList.remove('unavailable');
  }
  async function smallPhoto(id){
    const view=metadata(id).view, owner=info;
    if(gridCache.has(view))return gridCache.get(view);
    const blob=await request('/photos/'+id+'/thumbnail','GET',undefined,true);
    if(info===owner && metadata(id).view===view){
      gridCache.set(view,blob);
      if(gridCache.size>96)gridCache.delete(gridCache.keys().next().value);
    }
    return blob;
  }
  const tileObserver=new IntersectionObserver(entries=>{
    for(const {target:img,isIntersecting} of entries){
      if(!img.isConnected || img===featured)continue;
      if(isIntersecting){
        nearby.add(img);
        gridQueue.add(img);
      }else{
        nearby.delete(img);
        gridQueue.delete(img);
        if(img.src)release(img);
      }
    }
    nextTile();
  },{rootMargin:'360px 0px'});
  function nextTile(){
    while(gridQueue.size && loadingSmall<3){
      const img=gridQueue.values().next().value;
      gridQueue.delete(img);
      if(!info || !img.isConnected || img===featured || img.src || img.dataset.loading)continue;
      const wanted=()=>img.isConnected && nearby.has(img) && img!==featured;
      img.dataset.loading='true';
      loadingSmall++;
      smallPhoto(img.dataset.id).then(blob=>{
        if(wanted())showPhoto(img,blob);
      }).catch(()=>{
        if(wanted())img.classList.add('unavailable');
      }).finally(()=>{delete img.dataset.loading;loadingSmall--;nextTile();});
    }
  }
  async function fullPreview(){
    const img=featured;
    if(!img || !img.isConnected || img.dataset.large || img.dataset.priority || loadingFull>=2)return;
    const id=img.dataset.id, view=metadata(id).view;
    const current=()=>img===featured && img.isConnected && pictures[selected]?.img===img;
    loadingFull++;
    img.dataset.priority='true';
    try{
      const blob=full?.view===view?full.blob:await api((operator?'/archive/':'/image/')+id,'GET',undefined,true);
      if(!current())return;
      full={view,blob};
      showPhoto(img,blob);
      img.dataset.large='true';
      displayImage(img);
    }catch{
      if(current() && !img.src){
        img.classList.add('unavailable');
        img.alt='Photo unavailable. Refresh to try again.';
        displayImage(img);
      }
    }finally{
      delete img.dataset.priority;
      loadingFull--;
      if(featured && featured!==img)fullPreview();
    }
  }
  function thumbnail(img){
    if(!img.isConnected)return true;
    if(!info || photosById.size<=8)return false;
    if(pictures[selected]?.img!==img){
      tileObserver.observe(img);
      return true;
    }
    if(featured && featured!==img && featured.isConnected){
      if(featured.dataset.large)release(featured);
      tileObserver.observe(featured);
    }
    featured=img;
    nearby.delete(img);
    gridQueue.delete(img);
    tileObserver.unobserve(img);
    fullPreview();
    return true;
  }

  // The picker can include photos outside the current filter. Load only small,
  // visible previews and release every picker URL when its dialog closes.
  let loading=0;
  const queue=new Set();
  const observer=new IntersectionObserver(entries=>{
    for(const {target,isIntersecting} of entries){
      if(isIntersecting)queue.add(target);
      else queue.delete(target);
    }
    nextPreview();
  },{rootMargin:'100px 0px'});
  function nextPreview(){
    while(queue.size && loading<3){
      const img=queue.values().next().value;
      queue.delete(img);
      observer.unobserve(img);
      if(!draft || !img.isConnected || !opened('albumEditor'))continue;
      const current=draft, key=img.dataset.key;
      const show=url=>{if(current===draft && img.isConnected)img.src=url;};
      if(current.urls.has(key)){show(current.urls.get(key));continue;}
      loading++;
      smallPhoto(key).then(blob=>{
        if(current!==draft || !opened('albumEditor'))return;
        if(!current.urls.has(key))current.urls.set(key,URL.createObjectURL(blob));
        show(current.urls.get(key));
      }).catch(()=>{img.alt='Photo unavailable';}).finally(()=>{loading--;nextPreview();});
    }
  }
  function albumImage(id){
    const img=node('img');
    img.alt='';
    img.dataset.key=id;
    img.draggable=false;
    if(draft.urls.has(id))img.src=draft.urls.get(id);
    else observer.observe(img);
    return img;
  }
  function clearRows(){
    observer.disconnect();
    queue.clear();
    $('albumChoices').replaceChildren();
    $('albumOrder').replaceChildren();
  }
  function clearAlbum(){
    clearRows();
    if(draft)for(const url of draft.urls.values())URL.revokeObjectURL(url);
    draft=null;
    $('albumForm').reset();
    message('albumCount');
  }
  function selectionCount(){
    const total=draft.members.length, limit=100-draft.removed;
    const note=draft.removed?' · '+draft.removed+' reserved for removed photos':'';
    message('albumCount',total+' of '+limit+' selected'+note);
    if(draft.initial){
      const add=draft.members.filter(id=>!draft.initial.has(id)).length;
      const remove=draft.initial.size+add-total;
      $('albumChange').textContent=[
        add?countLabel(add,'photo')+' to add':'',remove?countLabel(remove,'photo')+' to remove':''
      ].filter(Boolean).join(' · ')+(remove?'. All photos stay in your library.':add?'. Review the order before saving.':'');
    }
    for(const item of $('albumChoices').querySelectorAll('button')){
      const index=draft.members.indexOf(item.dataset.key);
      item.setAttribute('aria-pressed',index>=0);
      item.lastChild.textContent=index<0?'':index+1;
    }
  }
  function choosePhotos(){
    clearRows();
    const terms=words($('albumSearch').value);
    const options=$('albumChoices');
    let index=0;
    for(const pic of photosById.values()){
      index++;
      const details=pic.sender+(pic.caption?' · '+pic.caption:'');
      if(!matches(pic,terms))continue;
      const tile=node('button');
      tile.type='button';
      tile.dataset.key=pic.id;
      tile.title=details;
      tile.setAttribute('aria-label','Photo '+index+' · '+details);
      tile.append(albumImage(pic.id),node('span'));
      tile.onclick=()=>{
        message('albumError');
        const at=draft.members.indexOf(pic.id);
        if(at>=0)draft.members.splice(at,1);
        else if(draft.members.length+draft.removed>=100)
          return message('albumError','Choose up to 100 photos per album, including removed photos.',true);
        else draft.members.push(pic.id);
        selectionCount();
      };
      options.append(tile);
    }
    if(!options.children.length)options.append(node('p',terms.length?'No matching photos. Try another search.':
      'Your photo library is empty. Add photos now or save an empty album for later.'));
    selectionCount();
  }
  function orderPhotos(){
    clearRows();
    const order=$('albumOrder');
    selectionCount();
    if(!draft.members.length)order.append(node('li','Choose photos first to arrange your slideshow.'));
    let dragging=null;
    function move(from,to,focus){
      if(from===to || operation)return;
      const item=draft.members.splice(from,1)[0];
      if(to>=0)draft.members.splice(to,0,item);
      orderPhotos();
      const index=to>=0?to:Math.min(from,draft.members.length-1);
      const buttons=order.children[index]?.querySelectorAll('button');
      const target=buttons?.[focus];
      if(target && !target.disabled)target.focus();
      else (order.children[index]?.querySelector('button:enabled') || $('chooseView')).focus();
    }
    function control(symbol,label,fn,disabled=false){
      const button=node('button',symbol,'outline');
      button.type='button';
      button.setAttribute('aria-label',label);
      button.title=label;
      button.onclick=fn;
      button.disabled=disabled;
      return button;
    }
    draft.members.forEach((id,i)=>{
      const row=node('li'), pic=photosById.get(id);
      const label='photo '+(i+1);
      row.draggable=true;
      row.ondragstart=event=>{
        dragging=i;
        event.dataTransfer.setData('text/plain',label);
        event.dataTransfer.effectAllowed='move';
      };
      row.ondragover=event=>{
        if(dragging===null)return;
        event.preventDefault();
        row.classList.add('moveHere');
      };
      row.ondragleave=()=>row.classList.remove('moveHere');
      row.ondragend=()=>{dragging=null;};
      row.ondrop=event=>{
        event.preventDefault();
        row.classList.remove('moveHere');
        if(dragging!==null)move(dragging,i,0);
      };
      const controls=node('div',null,'orderControls');
      controls.append(
        control('↑','Move '+label+' earlier',()=>move(i,i-1,0),i===0),
        control('↓','Move '+label+' later',()=>move(i,i+1,1),i===draft.members.length-1),
        control('×','Remove '+label+' from album',()=>move(i,-1,2))
      );
      row.append(node('b',i+1),albumImage(id),node('span',pic?.caption || pic?.sender || 'Photo unavailable'),controls);
      order.append(row);
    });
  }
  function albumView(order){
    $('chooseView').setAttribute('aria-pressed',!order);
    $('orderView').setAttribute('aria-pressed',order);
    $('albumSearch').hidden=$('albumChoices').hidden=order;
    $('albumOrder').hidden=!order;
    if(order)orderPhotos();
    else choosePhotos();
  }
  function openAlbum(item,members){
    clearAlbum();
    draft={id:item?.id,version:item?.version,members:members || item?.photos.slice() || [],removed:item?.removed || 0,urls:new Map()};
    if(members)draft.initial=new Set(item?.photos || []);
    $('albumTitle').textContent=item?'Edit album':'New album';
    $('albumName').value=item?.name || '';
    $('deleteAlbum').hidden=!item || !!members;
    $('albumChange').hidden=!members;
    $('albumChange').textContent='';
    message('albumError');
    $('albumEditor').showModal();
    albumView(!!members);
    $('albumName').focus();
  }
  $('newAlbum').onclick=()=>openAlbum();
  $('editAlbum').onclick=()=>openAlbum(album(filterId));
  $('albumSearch').oninput=choosePhotos;
  $('albumSearch').onkeydown=event=>{
    if(event.key==='Enter' && !event.isComposing)event.preventDefault();
  };
  $('chooseView').onclick=()=>albumView(false);
  $('orderView').onclick=()=>albumView(true);
  $('cancelAlbum').onclick=()=>$('albumEditor').close();
  $('albumEditor').onclose=()=>{if(!opened('albumEditor'))clearAlbum();};
  $('albumForm').onsubmit=run(async token=>{
    const data={name:$('albumName').value,photos:draft.members,version:draft.version};
    const saved=draft.id?await request('/albums/'+draft.id,'PUT',data):await request('/albums','POST',data);
    if(!valid(token))return;
    filterId=saved.id;
    info.albums=[...info.albums.filter(item=>item.id!==saved.id),saved];
    $('albumEditor').close();
    clearBrowse();
    token.focus='editAlbum';
    const note=await syncDashboard(token);
    if(valid(token))message('libraryStatus','Album saved.'+note);
  },'albumError');
  $('deleteAlbum').onclick=run(async token=>{
    const warning='Delete this album? Your photos stay in the library. TVs using this album will have no photos until you select another source.';
    if(!confirm(warning))return;
    await request('/albums/'+draft.id+'?version='+draft.version,'DELETE');
    if(!valid(token))return;
    info.albums=info.albums.filter(item=>item.id!==draft.id);
    filterId='';
    $('albumEditor').close();
    clearBrowse();
    token.focus='newAlbum';
    const note=await syncDashboard(token);
    if(valid(token))message('libraryStatus','Album deleted. All photos are still in your library.'+note);
  },'albumError');
  const reviewPhoto=view=>request('/photos/'+view+'/thumbnail','GET',undefined,true);
  return {setup,filter,select,busy,reset,thumbnail,reviewPhoto};
}
