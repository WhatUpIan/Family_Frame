(() => {
  'use strict';
  const byId=id=>document.getElementById(id);
  const page=document.body.dataset.page;
  if(page==='review'){
    const form=byId('sampleReview'),error=byId('sampleError'),done=byId('sampleDone');
    form.hidden=false;
    form.addEventListener('submit',async event=>{
      event.preventDefault();
      const button=form.querySelector('button');
      if(button.disabled)return;
      button.disabled=true;
      error.hidden=true;
      const body=Object.fromEntries(new FormData(form));
      body.agree=form.elements.agree.checked;
      form.elements.access.value='';
      try{
        const response=await fetch('/manage/review/pair',{
          method:'POST',credentials:'omit',redirect:'error',cache:'no-store',
          headers:{'Content-Type':'application/json','X-Frame':'website'},
          body:JSON.stringify(body)
        });
        if(response.ok && (await response.json()).ok){
          form.reset();
          form.hidden=true;
          done.hidden=false;
          done.focus();
          return;
        }
        error.textContent=response.status===409?'Check the TV for a new Fire TV test code.':
          response.status===429?'Wait a minute, then try again.':'Check your reviewer login and access code.';
      }catch{
        error.textContent='Couldn’t connect. Check your TV before trying again.';
      }finally{
        button.disabled=false;
        error.hidden=form.hidden;
      }
    });
  }
  const menu=document.querySelector('.menu');
  const nav=byId('mainNav');
  const compact=window.matchMedia('(max-width: 53rem)');
  for(const link of nav.querySelectorAll('a')){
    if(link.pathname===location.pathname)link.setAttribute('aria-current','page');
  }
  const updateMenu=(open=false)=>{
    menu.hidden=!compact.matches;
    menu.setAttribute('aria-expanded',String(open));
    menu.textContent=open?'Close':'Menu';
    nav.hidden=compact.matches && !open;
  };
  updateMenu();
  compact.addEventListener('change',()=>updateMenu());
  menu.addEventListener('click',event=>{
    const opening=nav.hidden;
    updateMenu(opening);
    if(opening && event.detail===0)nav.querySelector('a').focus();
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape' && !menu.hidden && !nav.hidden){
      updateMenu();
      menu.focus();
    }
  });

  if(byId('demo')){
    const family=[
      {file:'family',name:'Jo',caption:'Pasta Sunday',alt:'Family laughing over fresh pasta'},
      {file:'friends',name:'Sam',caption:'We made it to the top!',alt:'Three friends on a mountain trail'}
    ];
    const guest={...family[1],name:'Guest',caption:'Coffee after the hike'};
    const promo={offer:true};
    const examples={
      cafe:['Sunroom Coffee','Fresh out\nof the oven.','Warm croissants every morning','Coffee after the hike'],
      restaurant:['The Orchard','Lunch on\nthe patio.','Weekdays from 11 to 2','Lunch with friends'],
      office:['Willow Dental','Welcome\nto Willow.','Please check in at the front desk','Our team on the weekend'],
      salon:['Studio Rose','Time for a\nfresh look?','Ask us about a consultation','Team day out'],
      event:['Summer Reunion','Together\nagain.','Share a picture from today','Back on the trail together']
    };
    const file=byId('demoFile'), input=byId('tryCaption');
    const venue=byId('demoVenue'), brand=byId('tryBrand'), headline=byId('tryOffer');
    let local=null, loading=null;
    let business=page==='business', approved=false, current=0, timer;
    const sample=byId('demoPhoto');
    const controls=['demoPlay','demoPrev','demoNext'].map(byId);
    const items=()=>business?(approved?[promo,guest]:[promo]):(local?[local,...family]:family);
    function stop(){
      clearInterval(timer);
      timer=null;
      byId('demoPlay').textContent='Play';
    }
    function paint(){
      const rows=items(), row=rows[current];
      byId('demoPersonal').setAttribute('aria-pressed',String(!business));
      byId('demoBusiness').setAttribute('aria-pressed',String(business));
      byId('demoTitle').textContent=business?'Try a guest review.':'Try the view from the couch.';
      byId('demoHint').textContent=business?
        (approved?'Now the guest photo and your message can play together.':'Choose a venue and approve the sample photo to see it join the slideshow.'):
        'Flip through a sample family album. Try a frame style or hide the captions.';
      byId('demoHomeActions').hidden=business;
      byId('demoShopActions').hidden=!business;
      byId('demoQueue').textContent=approved?'Guest photo approved.':'A photo is waiting for review.';
      byId('approveDemo').textContent=approved?'Remove sample':'Approve sample';
      byId('tvSample').dataset.edge=business?'edge':byId('demoFrame').value;
      byId('samplePromo').hidden=!row.offer;
      byId('sampleMark').hidden=!business || row.offer || !byId('demoMark').checked;
      byId('sampleCaption').hidden=!!row.offer || (!business && !byId('demoCaptions').checked);
      byId('demoMark').disabled=!approved;
      byId('demoLocalView').hidden=!local;
      byId('demoChoose').textContent=local?'Choose a different photo':'Try your own photo';
      const example=examples[venue.value]||examples.cafe;
      const name=brand.value.trim()||example[0];
      const offer=byId('samplePromo');
      offer.dataset.place=venue.value;
      offer.firstElementChild.textContent=byId('sampleMark').textContent=name;
      offer.lastElementChild.textContent=example[2];
      offer.querySelector('strong').textContent=headline.value.trim()||example[1];
      offer.querySelector('strong').classList.toggle('custom',!!headline.value.trim());
      brand.placeholder=example[0];
      headline.placeholder=example[1].replace('\n',' ');
      guest.caption=example[3];
      sample.hidden=!!row.offer;
      if(!row.offer){
        const src=row.url||'/manage/brand/'+row.file+'.jpg';
        if(sample.getAttribute('src')!==src)sample.src=src;
        sample.classList.toggle('local',!!row.url);
        sample.alt=row.alt;
        byId('sampleCaption').firstElementChild.textContent=row.name;
        byId('sampleCaption').lastElementChild.textContent=row.caption;
      }
      controls.forEach(el=>el.disabled=rows.length<2);
      byId('demoCount').textContent=(current+1)+' / '+rows.length;
      byId('demoCount').setAttribute('aria-live',timer?'off':'polite');
    }
    function move(by){
      current=(current+by+items().length)%items().length;
      paint();
    }
    function choose(shop){
      stop();
      if(shop)clearLocal();
      business=shop;
      current=0;
      paint();
    }
    byId('demoPersonal').onclick=()=>choose(false);
    byId('demoBusiness').onclick=()=>choose(true);
    function clearLocal(){
      if(loading)URL.revokeObjectURL(loading);
      if(local){
        if(sample.getAttribute('src')===local.url)sample.src='/manage/brand/family.jpg';
        URL.revokeObjectURL(local.url);
      }
      local=loading=null;
      input.value=file.value=byId('demoFileStatus').textContent='';
    }
    byId('demoChoose').onclick=()=>{stop();file.click();};
    file.onchange=async()=>{
      const photo=file.files[0];
      if(!photo)return;
      file.value='';
      if(loading)URL.revokeObjectURL(loading);
      loading=null;
      const status=byId('demoFileStatus');
      if(!['image/jpeg','image/png','image/webp'].includes(photo.type) || photo.size>10*1024*1024){
        status.textContent='Choose a JPEG, PNG or WebP up to 10 MB.';
        return;
      }
      const url=loading=URL.createObjectURL(photo);
      try{
        const test=new Image();
        test.src=url;
        await test.decode();
        if(loading!==url || business)return;
        if(test.naturalWidth*test.naturalHeight>52000000)throw new Error();
        stop();
        loading=null;
        clearLocal();
        local={url,name:'You',caption:'Your photo',alt:'Your photo from this device'};
        current=0;
        paint();
        byId('tvSample').scrollIntoView({block:'nearest'});
      }catch{
        if(loading!==url)return;
        URL.revokeObjectURL(url);
        loading=null;
        status.textContent='Couldn’t read this picture. Try a smaller JPEG or PNG.';
      }
    };
    input.oninput=()=>{
      if(!local)return;
      stop();
      local.caption=input.value.trim()||'Your photo';
      byId('demoCaptions').checked=true;
      current=0;
      paint();
    };
    byId('clearDemoLocal').onclick=()=>{
      clearLocal();
      choose(false);
      byId('demoChoose').focus();
    };
    function resetExample(){
      brand.value=headline.value='';
      choose(true);
    }
    venue.onchange=byId('resetSample').onclick=resetExample;
    brand.oninput=()=>{stop();paint();};
    headline.oninput=()=>{stop();current=0;paint();};
    window.addEventListener('pagehide',()=>{
      stop();
      clearLocal();
      brand.value=headline.value='';
      current=0;
      paint();
    });
    byId('approveDemo').onclick=()=>{
      stop();
      approved=!approved;
      current=approved?1:0;
      paint();
    };
    byId('demoFrame').onchange=byId('demoCaptions').onchange=byId('demoMark').onchange=paint;
    byId('demoPrev').onclick=()=>{stop();move(-1);};
    byId('demoNext').onclick=()=>{stop();move(1);};
    byId('demoPlay').onclick=()=>{
      if(timer){stop();return;}
      timer=setInterval(()=>move(1),5000);
      byId('demoPlay').textContent='Pause';
      byId('demoCount').setAttribute('aria-live','off');
    };
    document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
    if('IntersectionObserver' in window){
      new IntersectionObserver(entries=>{if(!entries[0].isIntersecting)stop();}).observe(byId('demo'));
    }
    paint();
  }

  if(byId('helpSearch')){
    const input=byId('helpSearch'), groups=document.querySelectorAll('.faqContent section');
    input.closest('label').hidden=false;
    function filter(){
      const words=input.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
      let count=0;
      for(const section of groups){
        const rows=[...section.querySelectorAll('details')];
        for(const row of rows){
          const content=row.textContent.toLowerCase();
          row.hidden=!words.every(word=>content.includes(word));
          if(!row.hidden)count++;
        }
        section.hidden=rows.every(r=>r.hidden);
      }
      byId('helpEmpty').hidden=count>0;
    }
    input.addEventListener('input',filter);
    document.querySelectorAll('.jump a').forEach(link=>link.addEventListener('click',()=>{
      input.value='';
      filter();
    }));
  }

  if(byId('inquiry')){
    const form=byId('inquiry');
    const access=page==='access';
    const topics=access?{personal:'Personal',business:'Business',both:'Both or undecided'}:
      {account:'Login and invitations',photos:'Photos and messages',tv:'TV setup and playback',
       venue:'Business and guest review',privacy:'Privacy and removal',other:'Another question'};
    const select=byId('inquiryTopic');
    const selected=new URLSearchParams(location.search).get(access?'mode':'topic');
    for(const [value,label] of Object.entries(topics))select.add(new Option(label,value,false,value===selected));
    const submit=byId('submitInquiry');
    if(!access){
      byId('topicLabel').textContent='What can we help with?';
      const message=byId('inquiryText');
      message.required=true;
      const guide=byId('privacyGuide');
      function showPrivacyGuide(){
        const privacy=select.value==='privacy';
        byId('messageLabel').textContent=privacy?'Your request or report':'Your question';
        if(!guide)return;
        guide.hidden=!privacy;
        if(!privacy)message.removeAttribute('aria-describedby');
        else message.setAttribute('aria-describedby',guide.id);
      }
      select.addEventListener('change',showPrivacyGuide);
      showPrivacyGuide();
      submit.textContent='Send request';
    }
    const initial=submit.textContent;
    const feedback=byId('formError');
    let id='';
    form.hidden=false;
    form.addEventListener('input',()=>{id='';});
    form.onsubmit=async event=>{
      event.preventDefault();
      if(submit.disabled)return;
      if(!form.elements.name.value.trim() || (!access && !byId('inquiryText').value.trim())){
        feedback.hidden=false;
        feedback.textContent='Please complete the required fields.';
        return;
      }
      feedback.hidden=true;
      submit.disabled=true;
      submit.textContent='Sending…';
      try{
        if(!id)id=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
        const fields=Object.fromEntries(new FormData(form));
        const body={...fields,kind:access?'access':'support',consent:form.elements.consent.checked,request_id:id};
        const res=await fetch(form.action,{method:'POST',credentials:'omit',
          headers:{'Content-Type':'application/json','X-Frame':'website'},body:JSON.stringify(body)});
        const result=await res.json().catch(()=>({}));
        if(!res.ok || !result.reference){
          feedback.textContent=typeof result.detail==='string'?result.detail:'We couldn’t save your request. Try again.';
          feedback.hidden=false;
          return;
        }
        byId('receipt').textContent=access?
          'Your request is on the invitation list. We’ll use the email you provided for any follow-up.':
          'Your request is in our support inbox. Keep this reference handy for any follow-up.';
        byId('reference').textContent='Reference · '+result.reference;
        form.reset();
        form.hidden=true;
        byId('inquirySuccess').hidden=false;
        byId('inquirySuccess').focus();
      }catch{
        feedback.textContent='We couldn’t reach Framelee. Check your connection and try again.';
        feedback.hidden=false;
      }finally{
        submit.disabled=false;
        submit.textContent=initial;
      }
    };
  }
})();
