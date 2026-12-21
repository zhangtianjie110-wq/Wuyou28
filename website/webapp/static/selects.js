'use strict';
// One control owner for desktop and ordinary phone web; legacy phone stays native.
(()=>{
  const phone=matchMedia('(max-width:767px)'),entries=new Map();
  // Older WebViews keep the native select; enhanced menus require the top layer.
  const enabled=()=>typeof HTMLElement.prototype.showPopover==='function'&&(!phone.matches||document.documentElement.hasAttribute('data-desktop-mobile'));
  const disabled=option=>option.disabled||option.parentElement?.matches('optgroup:disabled');
  let opened=null,serial=0,queued=false;
  function close(){
    if(!opened)return;
    opened.menu.hidePopover();opened.menu.remove();opened.button.setAttribute('aria-expanded','false');opened.button.removeAttribute('aria-activedescendant');opened=null;
  }
  function viewport(context){
    if(context.StableUI?.viewportArea)return context.StableUI.viewportArea();
    const view=context.visualViewport,left=view?.offsetLeft||0,top=view?.offsetTop||0;
    const area={left,top,right:Math.min(context.innerWidth,left+(view?.width||context.innerWidth)),bottom:top+(view?.height||context.innerHeight)};
    if(context.document.documentElement.hasAttribute('data-miniapp')){
      const body=context.getComputedStyle(context.document.body);
      area.top=Math.max(area.top,parseFloat(body.paddingTop)||0);
      area.bottom=Math.min(area.bottom,context.innerHeight-(parseFloat(body.paddingBottom)||0));
    }
    return area;
  }
  function position(entry){
    const bounds=entry.button.getBoundingClientRect(),area=viewport(window);
    let context=window,offsetX=0,offsetY=0;
    while(context.frameElement){
      const frame=context.frameElement,box=frame.getBoundingClientRect();
      offsetX+=box.left+frame.clientLeft;offsetY+=box.top+frame.clientTop;context=context.parent;
      const parent=viewport(context);
      area.left=Math.max(area.left,parent.left-offsetX);area.right=Math.min(area.right,parent.right-offsetX);
      area.top=Math.max(area.top,parent.top-offsetY);area.bottom=Math.min(area.bottom,parent.bottom-offsetY);
    }
    const menu=entry.menu,gap=4,edge=8,limit=phone.matches?240:280;
    const width=Math.min(bounds.width,Math.max(0,area.right-area.left-edge*2));
    menu.style.width=width+'px';
    menu.style.left=Math.max(area.left+edge,Math.min(bounds.left,area.right-edge-width))+'px';
    const below=Math.max(0,area.bottom-edge-bounds.bottom-gap),before=Math.max(0,bounds.top-area.top-edge-gap);
    const above=below<Math.min(menu.scrollHeight,limit)&&before>below;
    menu.style.transformOrigin=(above?'bottom':'top')+' center';
    menu.style.maxHeight=Math.min(limit,above?before:below)+'px';
    // Use the rendered height, so a short menu stays attached when opening up.
    menu.style.top=(above?bounds.top-menu.getBoundingClientRect().height-gap:bounds.bottom+gap)+'px';
  }
  function highlight(entry,index,direction=1){
    const options=[...entry.menu.children];
    index=Math.max(0,Math.min(options.length-1,index));
    while(index>=0&&index<options.length&&disabled(entry.select.options[index]))index+=direction;
    if(index<0||index>=options.length)return;
    entry.index=index;
    options.forEach((option,i)=>{option.classList.toggle('is-active',i===entry.index);});
    const option=options[entry.index];if(!option)return;
    entry.button.setAttribute('aria-activedescendant',option.id);
    if(option.offsetTop<entry.menu.scrollTop)entry.menu.scrollTop=option.offsetTop;
    else if(option.offsetTop+option.offsetHeight>entry.menu.scrollTop+entry.menu.clientHeight)entry.menu.scrollTop=option.offsetTop+option.offsetHeight-entry.menu.clientHeight;
  }
  function choose(entry,index){
    if(entry.select.matches(':disabled')){close();return;}
    const option=entry.select.options[index];if(!option||disabled(option))return;
    if(entry.select.selectedIndex===index){close();return;}
    entry.select.selectedIndex=index;close();
    entry.select.dispatchEvent(new Event('input',{bubbles:true}));entry.select.dispatchEvent(new Event('change',{bubbles:true}));sync(entry);
  }
  function open(entry){
    close();if(entry.select.matches(':disabled'))return;
    opened=entry;const menu=entry.menu;menu.replaceChildren();
    [...entry.select.options].forEach((option,index)=>{
      const item=document.createElement('div');item.id=menu.id+'-'+index;item.role='option';item.textContent=option.textContent;
      item.setAttribute('aria-selected',String(index===entry.select.selectedIndex));item.setAttribute('aria-disabled',String(!!disabled(option)));
      item.onpointermove=e=>{if(e.pointerType!=='touch'&&!disabled(option))highlight(entry,index);};
      // Cancelling touch pointerdown suppresses Safari's compatibility click.
      // Only prevent mouse text selection; touch must retain its native click.
      item.onpointerdown=e=>{if(e.pointerType==='mouse')e.preventDefault();};item.onclick=()=>choose(entry,index);menu.append(item);
    });
    // Popovers escape glass/transform containing blocks and modal overflow clips.
    (entry.select.closest('dialog')||document.body).append(menu);menu.showPopover();position(entry);
    if(!matchMedia('(prefers-reduced-motion: reduce)').matches){
      const offset=menu.style.transformOrigin.startsWith('bottom')?4:-4;
      menu.animate([{opacity:0,transform:'translateY('+offset+'px)'},{opacity:1,transform:'translateY(0)'}],{duration:140,easing:'cubic-bezier(0.23,1,0.32,1)'});
    }
    entry.button.focus({preventScroll:true});
    entry.button.setAttribute('aria-expanded','true');highlight(entry,entry.select.selectedIndex);
  }
  function sync(entry){
    const {select,button}=entry,text=select.selectedOptions[0]?.textContent||'';
    if(button.firstElementChild.textContent!==text)button.firstElementChild.textContent=text;
    const unavailable=select.matches(':disabled');
    if(button.disabled!==unavailable)button.disabled=unavailable;
    if(select.validity.valid)button.removeAttribute('aria-invalid');
    if(opened===entry&&unavailable)close();
    const label=select.labels?.[0];
    const caption=label?[...label.childNodes].filter(node=>node.nodeType===3||!node.contains(select)).map(node=>node.textContent).join('').trim():'';
    const name=select.getAttribute('aria-label')||caption||'请选择';
    if(button.getAttribute('aria-label')!==name)button.setAttribute('aria-label',name);
  }
  function enhance(select){
    const wrapper=document.createElement('span'),button=document.createElement('button'),menu=document.createElement('div');
    wrapper.className='desktop-select';select.before(wrapper);wrapper.append(select);
    button.type='button';button.className='desktop-select-button';button.setAttribute('role','combobox');button.setAttribute('aria-haspopup','listbox');button.setAttribute('aria-expanded','false');
    button.innerHTML='<span></span><svg viewBox="0 0 12 12" aria-hidden="true"><path d="m3 4.5 3 3 3-3"/></svg>';
    menu.id='desktop-select-menu-'+(++serial);menu.className='desktop-select-menu';menu.role='listbox';menu.popover='manual';button.setAttribute('aria-controls',menu.id);
    const entry={select,wrapper,button,menu,index:0,tabindex:select.getAttribute('tabindex'),hidden:select.getAttribute('aria-hidden')};
    menu.onpointerleave=e=>{if(opened===entry&&e.pointerType!=='touch')highlight(entry,select.selectedIndex);};
    select.tabIndex=-1;select.setAttribute('aria-hidden','true');wrapper.append(button);entries.set(select,entry);
    button.onclick=()=>opened===entry?close():open(entry);
    let typed='',typedAt=0;
    button.onkeydown=e=>{
      if(e.key==='Tab'){close();return;}
      if(['ArrowDown','ArrowUp','Home','End','Enter',' '].includes(e.key)){
        e.preventDefault();if(opened!==entry){open(entry);return;}
        if(e.key==='Enter'||e.key===' '){choose(entry,entry.index);return;}
        highlight(entry,e.key==='Home'?0:e.key==='End'?select.options.length-1:entry.index+(e.key==='ArrowDown'?1:-1),e.key==='ArrowUp'||e.key==='End'?-1:1);return;
      }
      if(e.key.length===1&&!e.ctrlKey&&!e.metaKey){
        e.preventDefault();if(opened!==entry)open(entry);
        typed=Date.now()-typedAt>800?e.key:typed+e.key;typedAt=Date.now();
        const index=[...select.options].findIndex(o=>!disabled(o)&&o.textContent.toLowerCase().startsWith(typed.toLowerCase()));if(index>=0)highlight(entry,index);
      }
    };
    // Keep native required validation, but focus the visible control on failure.
    entry.invalid=event=>{
      event.preventDefault();button.setAttribute('aria-invalid','true');button.focus();open(entry);
    };
    select.addEventListener('invalid',entry.invalid);
    sync(entry);
  }
  function refresh(){
    queued=false;
    for(const [select,entry] of entries){
      if(!enabled()||!select.isConnected||select.multiple||select.hasAttribute('size')){
        if(opened===entry)close();
        select.removeEventListener('invalid',entry.invalid);
        if(select.isConnected){entry.wrapper.before(select);entry.wrapper.remove();}
        for(const [name,value] of [['tabindex',entry.tabindex],['aria-hidden',entry.hidden]])value===null?select.removeAttribute(name):select.setAttribute(name,value);
        entries.delete(select);
      }else sync(entry);
    }
    if(enabled())document.querySelectorAll('select:not([multiple]):not([size])').forEach(select=>{if(!entries.has(select))enhance(select);});
  }
  function schedule(){if(!queued){queued=true;requestAnimationFrame(refresh);}}
  new MutationObserver(records=>{
    if(opened&&records.some(r=>opened.select.contains(r.target)))close();
    schedule();
  }).observe(document.documentElement,{subtree:true,childList:true,attributes:true,attributeFilter:['disabled','selected','aria-label','multiple','size']});
  document.addEventListener('change',event=>{entries.get(event.target)?.button.removeAttribute('aria-invalid');schedule();});
  document.addEventListener('reset',()=>queueMicrotask(schedule));
  phone.addEventListener('change',()=>{close();schedule();});
  document.addEventListener('pointerdown',e=>{if(opened&&!opened.wrapper.contains(e.target)&&!opened.menu.contains(e.target))close();});
  document.addEventListener('keydown',e=>{
    if(opened&&e.key==='Escape'){e.preventDefault();e.stopPropagation();close();}
  },true);
  // Telegram's BackButton dismisses the foremost layer before its dialog/route.
  document.addEventListener('wuyou-dismiss-overlay',event=>{
    if(opened){event.preventDefault();close();}
  });
  window.addEventListener('blur',close);
  document.addEventListener('toggle',e=>{if(opened&&e.target===opened.select.closest('dialog')&&!e.target.open)close();},true);
  document.addEventListener('close',e=>{if(opened&&e.target===opened.select.closest('dialog'))close();},true);
  // An embedded analysis document resizes as results arrive. Keep an active
  // choice open and aligned instead of dismissing it during that update.
  window.addEventListener('resize',()=>{if(opened)position(opened);});
  window.visualViewport?.addEventListener('resize',()=>{if(opened)position(opened);});
  window.visualViewport?.addEventListener('scroll',close);
  window.addEventListener('scroll',e=>{if(opened?.menu.contains(e.target))return;close();},true);
  if(window.parent!==window)window.parent.addEventListener('scroll',close,{passive:true});
  window.addEventListener('message',e=>{if(e.origin===location.origin&&e.source===window.parent&&e.data?.type==='combination-resume')close();});
  schedule();
})();
