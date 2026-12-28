// The active web login is separate from a selected frame and its TV credentials.
function frameSecurity(){
  $('exit').before($('securityButton'));
  $('code').closest('label').after($('confirmLabel'));
  $('password').closest('label').after($('registerConfirmLabel'));
  $('registerConfirmLabel').hidden=false;
  $('keyLabel').before($('mailRecovery'));

  function match(first,again){
    const password=$(first), repeat=$(again);
    const check=()=>repeat.setCustomValidity(repeat.value && repeat.value!==password.value?'Enter the same password in both fields.':'');
    for(const item of [password,repeat])item.addEventListener('input',check);
    repeat.form.addEventListener('reset',()=>repeat.setCustomValidity(''));
  }
  match('code','confirmPassword');
  match('password','registerConfirm');
  match('newLoginPassword','repeatLoginPassword');

  let login=null, details=null, choice='', ticket=0, saving=false, resetTicket=0;
  const panel=$('securityPanel');
  const recoveryHelp=$('help').textContent;
  const actions={
    password:['Change password','Your saved recovery key will still work. Other browsers will be signed out.','Save password'],
    recovery:['Replace recovery key','The old key will stop working. Save the new key when it appears. Other browsers will be signed out.','Replace key'],
    sessions:['Sign out other browsers','You’ll stay signed in here. Other browsers will need to sign in again. Your paired TVs will keep working.','Sign out others'],
    'email/send':['Verify your email','We’ll send a code to the address above. Once verified, it can be used to reset your password. Only continue if you control this inbox.','Send code'],
    'email/disable':['Turn off email recovery','You’ll need your saved recovery key if you forget your password. Other browsers will be signed out.','Turn off recovery']
  };
  function mode(next){
    const needsRepeat=next==='activate' || next==='reset';
    $('confirmLabel').hidden=$('confirmPassword').disabled=!needsRepeat;
    $('confirmPassword').required=needsRepeat;
    $('confirmPassword').value='';
    $('confirmPassword').setCustomValidity('');
    const id=++resetTicket;
    $('mailRecovery').hidden=true;
    $('resetStatus').textContent='';
    $('requestReset').disabled=false;
    $('keyLabel').firstChild.textContent='Recovery key or temporary code';
    $('help').textContent=recoveryHelp;
    if(next==='reset')api('/security/options').then(options=>{
      if(id!==resetTicket || !options.email)return;
      $('help').textContent='Use your saved recovery key or an organizer code. If you verified your email in Account settings, you can also request a one-time code.';
      $('mailRecovery').hidden=false;
    }).catch(()=>{}); // Key recovery always works independently of mail.
  }
  $('requestReset').onclick=async()=>{
    if(!$('mail').reportValidity())return;
    const id=resetTicket;
    $('requestReset').disabled=true;
    $('resetStatus').textContent='Requesting a code…';
    try {
      await api('/security/email/request','POST',{email:$('mail').value});
      if(id!==resetTicket)return;
      $('resetStatus').textContent='If this login has email recovery enabled, check your inbox and spam folder. Codes expire in 15 minutes.';
      $('key').focus();
    }catch(e){if(id===resetTicket)$('resetStatus').textContent=e.message;}
    finally{if(id===resetTicket)$('requestReset').disabled=false;}
  };
  function setup(profile){
    if(login && login.context!==profile.context)reset();
    login=profile;
    $('securityButton').hidden=!profile.email;
  }
  function status(text='',failed=false){
    $('securityStatus').textContent=text;
    $('securityStatus').classList.toggle('warning',failed);
  }
  function pending(state){
    saving=state;
    for(const id of ['closeSecurity','applySecurity','cancelSecurity','confirmEmail','cancelVerification'])$(id).disabled=state;
  }
  function clear(){
    ++ticket;
    details=null;
    pending(false);
    $('securityForm').reset();
    $('verificationForm').reset();
    for(const id of ['accountEmail','otherSessions','sessionExpiry'])$(id).textContent='';
    $('securityEmail').value='';
    $('securityMenu').hidden=$('securityForm').hidden=$('verificationForm').hidden=true;
    $('securityTitle').textContent='Account settings';
    status();
  }
  function reset(){
    if(panel.open)panel.close();
    login=null;
    ++resetTicket;
    clear();
    $('securityButton').hidden=true;
    $('recovery').textContent='';
    $('backup').hidden=true;
  }
  function menu(){
    $('securityTitle').textContent='Account settings';
    $('securityForm').reset();
    $('verificationForm').reset();
    $('securityForm').hidden=$('verificationForm').hidden=true;
    $('securityMenu').hidden=false;
  }
  function render(){
    $('accountEmail').textContent=details.email;
    $('otherSessions').textContent=details.other_sessions?
      countLabel(details.other_sessions,'other web session')+' active':'Only this browser is signed in';
    $('sessionExpiry').textContent='This session ends '+new Date(details.expires*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'})+'.';
    $('finishVerification').hidden=!(details.mail && details.pending && !details.verified);
    $('enableEmail').hidden=!details.mail || details.verified;
    $('enableEmail').textContent=details.pending?'Send a fresh code':'Enable email recovery';
    $('disableEmail').hidden=!details.verified;
    $('accountScope').textContent=login.context==='admin'?
      'These settings apply to your email login. The organizer password and paired TVs stay the same.':
      'Changing your login keeps your photos and paired TVs in place.';
    menu();
  }
  $('securityButton').onclick=async()=>{
    clear();
    const id=ticket;
    panel.showModal();
    status('Checking your sessions…');
    try {
      const data=await api('/security');
      if(id!==ticket || !panel.open)return;
      details=data;
      render();
      status();
    }
    catch(e){ if(id===ticket)status(e.message,true); }
  };
  $('closeSecurity').onclick=()=>panel.close();
  panel.oncancel=event=>{if(saving)event.preventDefault();};
  panel.onclose=()=>{if(!panel.open)clear();};

  function choose(action){
    choice=action;
    status();
    $('securityForm').reset();
    $('securityEmail').value=login.email;
    $('securityTitle').textContent=actions[action][0];
    $('securityExplanation').textContent=actions[action][1];
    $('applySecurity').textContent=actions[action][2];
    $('securityMenu').hidden=true;
    $('updatedPassword').hidden=$('updatedPassword').disabled=action!=='password';
    $('securityForm').hidden=false;
    $('currentPassword').focus();
  }
  $('changePassword').onclick=()=>choose('password');
  $('replaceKey').onclick=()=>choose('recovery');
  $('revokeBrowsers').onclick=()=>choose('sessions');
  $('enableEmail').onclick=()=>choose('email/send');
  $('disableEmail').onclick=()=>choose('email/disable');
  $('cancelSecurity').onclick=$('cancelVerification').onclick=()=>{status();menu();$('changePassword').focus();};
  function verification(){
    status();
    $('securityForm').reset();
    $('securityForm').hidden=$('securityMenu').hidden=true;
    $('securityTitle').textContent='Verify your email';
    $('verificationForm').hidden=false;
    $('verifyCode').focus();
  }
  $('finishVerification').onclick=verification;
  $('verificationForm').onsubmit=async event=>{
    event.preventDefault();
    if(saving || !login)return;
    const id=ticket;
    pending(true);
    try{
      await api('/security/email/confirm','POST',{code:$('verifyCode').value});
      if(id!==ticket)return;
      details.pending=false;
      details.verified=true;
      render();
      status('Email verified. Email recovery is on.');
      $('disableEmail').focus();
    }catch(e){if(id===ticket)status(e.message,true);}
    finally{if(id===ticket)pending(false);}
  };
  $('securityForm').onsubmit=async event=>{
    event.preventDefault();
    if(saving || !login)return;
    const id=ticket;
    const body={current:$('currentPassword').value};
    if(choice==='password'){
      body.password=$('newLoginPassword').value;
      body.confirm=$('repeatLoginPassword').value;
    }
    pending(true);
    status('Saving…');
    try {
      const result=await api('/security/'+choice,'POST',body);
      if(id!==ticket)return;
      if(result.recovery){
        panel.close();
        showKey(result);
        return;
      }
      if(choice==='email/send'){
        details.pending=true;
        $('finishVerification').hidden=false;
        $('enableEmail').textContent='Send a fresh code';
        verification();
        return;
      }
      // These writes preserve this session's expiry and end all others. Clear
      // the password fields and show success even if the connection drops next.
      details.pending=false;
      details.other_sessions=0;
      if(choice==='email/disable')details.verified=false;
      render();
      const change=choice==='password'?'Password updated. ':choice==='email/disable'?'Email recovery is off. ':'';
      status(change+'Other browsers signed out.');
      $('changePassword').focus();
    }catch(e){
      if(id!==ticket)return;
      status(e.message,true);
      $('currentPassword').value='';
      $('currentPassword').focus();
    }finally{if(id===ticket)pending(false);}
  };
  return {setup,mode,reset};
}

function frameAccess(){
  const panel=$('accessPanel'), field=$('resetName'), form=$('assistForm');
  let selected=null, generation=0, pending=false, expiry;
  function feedback(text='',failed=false){
    $('assistStatus').textContent=text;
    $('assistStatus').classList.toggle('warning',failed);
  }
  function lock(value){
    pending=value;
    for(const id of ['issueAssist','withdrawAssist','closeAccess','ownerEmail','organizerPassword','ownerConfirmed','resetName','copyAssist']){
      $(id).disabled=value;
    }
    $('resetAccess').disabled=value || field.value!==selected?.name;
  }
  function discard(){
    ++generation;
    clearTimeout(expiry);
    selected=null;
    form.reset();
    $('resetOwner').reset();
    $('replaceAccess').open=false;
    $('assistResult').hidden=true;
    $('assistCode').textContent=$('accessFrame').textContent=$('organizerEmail').value='';
    feedback();
    lock(false);
    if(panel.open)panel.close();
  }
  function open(entry){
    if(!admin || entry.id==='original')return;
    discard();
    selected=entry;
    $('accessFrame').textContent=entry.name+' · '+entry.number;
    $('organizerEmail').value=profile.email;
    const member=entry.invitation?.state==='Active';
    $('assistInfo').textContent=!member?'The owner hasn’t created an email login. Prepare a fresh private invitation from the frame list.':
      !profile.email?'Create an administrator email login before helping owners with password recovery.':
      'A one-time code lets a verified owner choose a new password. Creating a code leaves their existing login, TVs and photos in place. No message is sent automatically.';
    $('assistStart').hidden=$('replaceAccess').hidden=false;
    $('assistRegister').hidden=!member || !!profile.email;
    form.hidden=!member || !profile.email;
    panel.showModal();
    panel.scrollTop=0;
  }
  panel.oncancel=event=>{event.preventDefault();if(!pending)discard();};
  $('closeAccess').onclick=discard;
  $('assistRegister').onclick=()=>{
    discard();
    $('signup').open=true;
    $('email').focus();
  };
  function done(text){
    clearTimeout(expiry);
    $('assistResult').hidden=true;
    $('assistCode').textContent='';
    feedback(text);
    $('closeAccess').focus();
  }
  form.onsubmit=async event=>{
    event.preventDefault();
    if(!selected || pending || !admin)return;
    const current=generation;
    lock(true);
    feedback('Confirming account…');
    try{
      const body={email:$('ownerEmail').value.trim(),current:$('organizerPassword').value};
      const result=await api('/security/assist/'+selected.id,'POST',body);
      if(current!==generation)return;
      form.reset();
      $('assistStart').hidden=$('replaceAccess').hidden=true;
      $('assistResult').hidden=false;
      $('assistCode').textContent=result.code;
      const until=new Date(result.expires*1000);
      $('assistDeadline').textContent='Expires at '+until.toLocaleTimeString()+' or when you sign out, whichever comes first. The code is shown once.';
      feedback();
      expiry=setTimeout(()=>done('Code expired.'),Math.max(0,until.getTime()-Date.now()));
    }catch(e){
      if(current===generation)feedback(e.message,true);
    }finally{
      if(current===generation){
        lock(false);
        $('organizerPassword').value='';
        ($('assistResult').hidden?$('organizerPassword'):$('copyAssist')).focus();
      }
    }
  };
  $('copyAssist').onclick=async()=>{
    const current=generation;
    try{
      await navigator.clipboard.writeText($('assistCode').textContent);
      if(current===generation)feedback('Code copied. Share it only with the verified owner.');
    }catch{if(current===generation)feedback('Select the code and copy it manually.');}
  };
  $('withdrawAssist').onclick=async()=>{
    if(!selected || pending)return;
    const current=generation;
    lock(true);
    try{
      await api('/security/assist/'+selected.id,'DELETE');
      if(current===generation){
        lock(false);
        done('Any unused code you created here for this owner is now canceled.');
      }
    }catch(e){if(current===generation){lock(false);feedback(e.message,true);}}
  };
  field.oninput=()=>lock(pending);
  $('resetOwner').onsubmit=async event=>{
    event.preventDefault();
    if(!admin || !selected || pending || field.value!==selected.name)return;
    if(!confirm('Remove the login and disconnect all TVs and reviewers for '+selected.name+'?'))return;
    const current=generation;
    lock(true);
    try{
      const result=await api('/homes/'+selected.id+'/reset','POST');
      if(current!==generation)return;
      discard();
      invite(result);
      await refresh();
    }catch(e){
      if(current===generation){lock(false);feedback(e.message,true);}
      else if(!leaving)error(e);
    }
  };
  return {open,discard};
}
