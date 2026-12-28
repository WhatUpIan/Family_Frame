// Public slide drafts live in memory. Only the owner dashboard can publish.
(() => {
  'use strict';
  const get=id=>document.getElementById(id);
  const canvas=get('artSlide');
  if(!canvas || typeof drawVenueSlide!=='function' || !canvas.getContext('2d') || !window.Path2D)return;
  const examples=[
    ['Café · Morning special','garden','The Morning Cup','Sunday brunch','Fresh waffles and house coffee until noon'],
    ['Restaurant · Menu','sunset','From the kitchen','Today’s lunch special','Ask your server about the soup of the day.'],
    ['Dental office · Welcome','garden','Welcome','Glad you’re here','Please check in at the front desk.'],
    ['Salon · Booking','night','Before you go','Plan your next visit','Ask your stylist about openings for next month.'],
    ['Community event · Music','night','This Saturday','Open mic night','Sign up at the counter. Music starts at 7 PM.'],
    ['Reception · Directions','sunset','Welcome','Here for a meeting?','Check in at reception and we’ll let your host know.'],
    ['Celebration · Photo wall','garden','Our celebration','Share a favorite moment','Use the guest card. We review every photo before it appears.'],
    ['Store · New arrivals','sunset','Just in','Meet the new collection','Find this week’s arrivals by the front window.'],
    ['Start blank','garden','','','']
  ];
  const picker=get('artExample'), fields=['artTheme','artKicker','artHeadline','artDetails'].map(get);
  const status=get('artStatus'), save=get('artSave'), dialog=get('artViewer');
  const hint=status.textContent, headline=get('artHeadline');
  let ready=false, saving=false, revision=0, selected=0, visit=0;
  const values=()=>fields.map(field=>field.value.trim().replace(/\s+/g,' '));
  function message(value,error=false){
    status.textContent=value;
    status.classList.toggle('problem',error);
  }
  function draw(edited=false){
    ++revision;
    const [theme,kicker,title,details]=values();
    drawVenueSlide(canvas,theme,kicker,title || 'Your headline',details);
    canvas.setAttribute('aria-label',[kicker,title || 'Your headline',details].filter(Boolean).join('. '));
    save.disabled=saving || !ready || !title;
    headline.setAttribute('aria-invalid',String(!title && edited));
    message(title?hint:'Enter a headline to download your slide.',!title && edited);
  }
  function load(index){
    selected=index;
    picker.value=String(index);
    fields.forEach((field,i)=>field.value=examples[index][i+1]);
    draw();
  }
  function replaceExample(index){
    const dirty=values().some((value,i)=>value!==examples[selected][i+1]);
    if(dirty && !window.confirm('Replace your edits with the selected example? Download your current slide first if you want to keep it.')){
      picker.value=String(selected);
      return;
    }
    load(index);
  }
  examples.forEach(([label],i)=>picker.add(new Option(label,String(i))));
  picker.onchange=()=>replaceExample(Number(picker.value));
  get('artReset').onclick=()=>replaceExample(selected);
  for(const field of fields)field.addEventListener('input',()=>draw(true));
  const large=get('artLarge');
  get('artZoom').onclick=()=>{
    large.getContext('2d').drawImage(canvas,0,0);
    large.setAttribute('aria-label',canvas.getAttribute('aria-label'));
    dialog.showModal();
  };
  get('artClose').onclick=()=>dialog.close();
  save.onclick=()=>{
    if(!ready || saving || !headline.value.trim())return;
    saving=save.disabled=true;
    // toBlob captures the click-time pixels. Edits can continue while the
    // browser encodes, but a later visit must never inherit the download.
    const current=revision, requested=visit;
    const finish=blob=>{
      if(requested!==visit)return;
      saving=false;
      save.disabled=!headline.value.trim();
      if(!blob){message('Couldn’t create a PNG. Try a current browser or another device.',true);return;}
      const link=document.createElement('a');
      link.download='Framelee-slide-1080p.png';
      link.href=URL.createObjectURL(blob);
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(link.href),5000);
      if(current===revision)message('Your PNG is ready. Check your downloads before leaving.');
    };
    try{canvas.toBlob(finish,'image/png');}catch{finish(null);}
  };
  // Clear page-cache copies and the enlarged preview before another visit.
  window.addEventListener('pagehide',()=>{
    ++visit;
    saving=false;
    if(dialog.open)dialog.close();
    large.width=large.width;
    large.setAttribute('aria-label','Enlarged TV slide');
    load(0);
  });
  window.addEventListener('pageshow',event=>{if(event.persisted)load(0);});
  load(0);
  get('artEditor').hidden=false;
  get('artFallback').hidden=true;
  get('artZoom').disabled=typeof dialog.showModal!=='function';
  document.fonts.ready.then(()=>{
    ready=true;
    draw();
  });
})();
