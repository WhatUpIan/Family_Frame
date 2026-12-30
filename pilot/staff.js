// This standalone page has no dashboard or TV authentication code.
(()=>{
  'use strict';
  const $=id=>document.getElementById(id);
  const cards=new Map();
  function takeInvitation(){
    const secret=/^#invite=([A-Za-z0-9_-]{43})$/.exec(location.hash)?.[1];
    if(location.hash)history.replaceState(null,'',location.pathname);
    return secret;
  }
  let invitation=takeInvitation();
  let session=null, generation=0, check=0, timer;
  const observer=new IntersectionObserver(entries=>{
    for(const {target,isIntersecting} of entries)if(isIntersecting){
      observer.unobserve(target);
      load(target);
    }
  },{rootMargin:'200px'});

  function message(value=''){
    $('error').textContent=value;
    $('error').hidden=!value;
    if(value)$('error').scrollIntoView({block:'nearest'});
  }
  function clear(){
    ++generation;
    ++check;
    clearTimeout(timer);
    session=null;
    $('staffTerms').checked=false;
    if($('inspect').open)$('inspect').close();
    $('reviewPhoto').removeAttribute('src');
    observer.disconnect();
    for(const key of cards.keys())remove(key);
    for(const id of ['newUsername','identity','queueStatus'])$(id).textContent='';
    $('desk').hidden=$('leave').hidden=$('welcomeReviewer').hidden=true;
    $('access').reset();
  }
  function entrance(reason=''){
    clear();
    $('entrance').hidden=false;
    $('welcome').textContent=invitation?'Join photo review':'Reviewer sign-in';
    $('staffHint').textContent=invitation?
      'Choose a password for your reviewer login. You’ll get your username on the next screen.':
      'Sign in to check photos sent by guests before they appear on TV.';
    $('enter').textContent=invitation?'Create reviewer login':'Sign in';
    $('userLabel').hidden=$('username').disabled=!!invitation;
    $('usedInvitation').hidden=!invitation;
    $('passwordLabel').textContent=invitation?'New password · 12 characters or more':'Password';
    $('password').autocomplete=invitation?'new-password':'current-password';
    $('password').minLength=invitation?12:1;
    message(reason);
  }
  async function api(path,method='GET',body,binary=false){
    const headers={'X-Frame':'review','Content-Type':'application/json'};
    if(method==='POST' && path.startsWith('review/') && $('staffTerms').checked)headers['X-Framelee-Terms']='2026-12';
    if(session)headers['X-Review-Context']=session.context;
    const current=generation;
    const response=await fetch('./'+path,{method,headers,cache:'no-store',body:JSON.stringify(body)});
    if(!response.ok){
      const detail=(await response.json().catch(()=>({}))).detail;
      const reason=typeof detail==='string'?detail:'Couldn’t load this item. Refresh to try again.';
      if(session && current===generation && [401,403,409,412].includes(response.status))entrance(reason);
      const problem=new Error(reason);
      problem.status=response.status;
      throw problem;
    }
    return binary?response.blob():response.json();
  }
  function element(tag,text,cls){
    const el=document.createElement(tag);
    if(text)el.textContent=text;
    if(cls)el.className=cls;
    return el;
  }
  function remove(key){
    const entry=cards.get(key);
    if(!entry)return;
    const {card,img}=entry;
    if(img.src && $('reviewPhoto').src===img.src)$('inspect').close();
    observer.unobserve(img);
    if(img.src)URL.revokeObjectURL(img.src);
    const focused=card.contains(document.activeElement);
    const sibling=card.nextElementSibling || card.previousElementSibling;
    card.remove();
    cards.delete(key);
    if(focused && session)(sibling?.querySelector('.inspect') || $('refresh')).focus({preventScroll:true});
  }
  async function load(img){
    const current=generation;
    const entry=cards.get(img.dataset.key);
    if(!entry || entry.loading || img.src)return;
    entry.loading=true;
    try{
      const blob=await api(entry.path,'GET',undefined,true);
      if(current!==generation || !img.isConnected)return;
      img.src=URL.createObjectURL(blob);
      await img.decode();
      if(!entry.busy && img.isConnected)entry.approve.disabled=false;
    }catch{
      if(img.src)URL.revokeObjectURL(img.src);
      img.removeAttribute('src');
      img.alt='Couldn’t load this photo. Refresh to retry.';
    }finally{entry.loading=false;}
  }
  function add(item){
    const card=element('article',null,'panel pad');
    const inspect=element('button',null,'inspect');
    inspect.setAttribute('aria-label','Enlarge guest photo');
    const img=element('img');
    img.alt='Guest submission';
    img.dataset.key=item.id;
    inspect.append(img);
    inspect.onclick=()=>{
      if(!img.naturalWidth)return;
      $('reviewPhoto').src=img.src;
      $('inspect').showModal();
    };
    const label=element('label','Public caption');
    const input=element('input');
    input.value=item.caption || '';
    input.maxLength=100;
    label.append(input);
    const approve=element('button','Approve','approve');
    approve.disabled=true;
    const reject=element('button','Reject','plain');
    card.append(inspect,label,approve,reject);
    $('requests').append(card);
    const entry={card,img,approve,path:'review/'+item.id,busy:false};
    cards.set(item.id,entry);
    observer.observe(img);
    async function decide(accept){
      if(!accept && !confirm('Reject and permanently discard this submission?'))return;
      const current=generation;
      entry.busy=approve.disabled=reject.disabled=true;
      message();
      try{
        if(accept)await api(entry.path,'POST',{caption:input.value});
        else await api(entry.path,'DELETE');
        if(current!==generation)return;
        remove(item.id);
        await refresh();
      }catch(e){
        if(current!==generation)return;
        if(e.status===404){remove(item.id);await refresh();}
        else message(e.message);
      }finally{
        entry.busy=reject.disabled=false;
        approve.disabled=!img.naturalWidth;
      }
    }
    approve.onclick=()=>decide(true);
    reject.onclick=()=>decide(false);
  }
  async function refresh(){
    clearTimeout(timer);
    if(!session || invitation || document.hidden)return;
    const request=++check;
    try{
      const {pending}=await api('review');
      if(request!==check)return;
      const current=new Set(pending.map(item=>item.id));
      for(const key of cards.keys())if(!current.has(key))remove(key);
      for(const item of pending)if(!cards.has(item.id))add(item);
      const n=pending.length;
      const status=(n?n+(n===1?' photo':' photos')+' awaiting review.':'You’re all caught up.')+' Updates automatically.';
      if($('queueStatus').textContent!==status)$('queueStatus').textContent=status;
    }catch{
      if(request===check)$('queueStatus').textContent='Couldn’t check for new photos. We’ll retry automatically.';
    }finally{if(request===check)timer=setTimeout(refresh,8000);}
  }
  function open(user,joined=false){
    ++generation;
    session=user;
    $('entrance').hidden=true;
    $('leave').hidden=false;
    if(invitation){
      $('desk').hidden=true;
      message('A reviewer is signed in on this browser. Sign out here before accepting your invitation, or use a separate browser.');
      return;
    }
    $('desk').hidden=false;
    $('identity').textContent='Reviewing as '+user.name+' · '+user.username;
    $('welcomeReviewer').hidden=!joined;
    if(joined)$('newUsername').textContent=user.username;
    message();
    refresh();
  }
  $('dismiss').onclick=()=>$('welcomeReviewer').hidden=true;
  $('usedInvitation').onclick=()=>{
    invitation=null;
    entrance();
    $('username').focus();
  };
  $('access').onsubmit=async event=>{
    event.preventDefault();
    if($('enter').disabled)return;
    const current=generation;
    $('enter').disabled=true;
    $('usedInvitation').disabled=true;
    message();
    try{
      const body=invitation?{invitation}:{username:$('username').value.trim()};
      body.password=$('password').value;
      const user=await api(invitation?'activate':'login','POST',body);
      if(current!==generation)return;
      const joined=!!invitation;
      invitation=null;
      $('access').reset();
      open(user,joined);
    }catch(e){
      if(current===generation)message(e.status===401?'Check your reviewer username and password.':e.message);
    }finally{$('enter').disabled=$('usedInvitation').disabled=false;}
  };
  $('leave').onclick=async()=>{
    $('leave').disabled=true;
    const current=generation;
    try{
      await api('logout','POST');
      if(current===generation)entrance();
    }catch(e){
      if(current===generation)message('Couldn’t sign out. Check your connection and try again.');
    }finally{$('leave').disabled=false;}
  };
  $('closePhoto').onclick=()=>$('inspect').close();
  $('inspect').onclose=()=>$('reviewPhoto').removeAttribute('src');
  $('refresh').onclick=()=>{
    message();
    for(const {img} of cards.values())if(!img.src)observer.observe(img);
    refresh();
  };
  document.addEventListener('visibilitychange',refresh);
  window.addEventListener('pagehide',clear);
  async function start(){
    const current=generation;
    try{
      const user=await api('session');
      if(current===generation)open(user);
    }catch(e){if(current===generation)entrance(e.status===401?'':e.message);}
  }
  window.addEventListener('pageshow',start);
  window.addEventListener('hashchange',()=>{
    const next=takeInvitation();
    if(!next)return;
    clear();
    invitation=next;
    start();
  });
})();
