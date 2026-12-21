'use strict';
window.StableUI = (() => {
  // Safari restores :focus-visible after touch-driven dialogs. Track the actual
  // input method so restored focus stays accessible without painting tap rings.
  function keyboardNavigation(enabled){
    document.documentElement.toggleAttribute('data-keyboard-navigation',enabled);
    if(window.frameElement)window.parent.document.documentElement.toggleAttribute('data-keyboard-navigation',enabled);
  }
  document.addEventListener('keydown',event=>{
    if(['Tab','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','Enter',' ','Escape'].includes(event.key))keyboardNavigation(true);
  },true);
  document.addEventListener('pointerdown',()=>keyboardNavigation(false),true);
  if(window.frameElement)window.addEventListener('focus',()=>keyboardNavigation(window.parent.document.documentElement.hasAttribute('data-keyboard-navigation')));
  function viewportArea() {
    const root=document.documentElement, viewport=window.visualViewport;
    const left=viewport?.offsetLeft||0, top=viewport?.offsetTop||0;
    const right=Math.min(root.clientWidth,left+(viewport?.width||window.innerWidth));
    const bottom=top+(viewport?.height||window.innerHeight);
    const area={left,top,right,bottom};
    if(root.hasAttribute('data-miniapp')){
      const body=getComputedStyle(document.body),screenHeight=parseFloat(getComputedStyle(root).getPropertyValue('--tg-viewport-height'))||window.innerHeight;
      area.left=Math.max(area.left,parseFloat(body.paddingLeft)||0);
      area.right=Math.min(area.right,root.clientWidth-(parseFloat(body.paddingRight)||0));
      area.top=Math.max(area.top,parseFloat(body.paddingTop)||0);
      // Telegram can publish its resized height after the browser resize event.
      area.bottom=Math.min(area.bottom,Math.min(window.innerHeight,screenHeight)-(parseFloat(body.paddingBottom)||0));
    }
    return area;
  }
  function positionDialogs() {
    const root=document.documentElement,area=viewportArea(),{top,bottom}=area;
    // Modal space follows the viewport, not the scrolled page content.
    const header=document.querySelector('.site-topbar')?.getBoundingClientRect();
    if(header&&header.top<=top&&header.bottom>top&&bottom-header.bottom>=240)area.top=header.bottom;
    const values={left:area.left,top:area.top,right:window.innerWidth-area.right,bottom:window.innerHeight-area.bottom,width:area.right-area.left,height:area.bottom-area.top};
    for(const [key,value] of Object.entries(values)){
      const property='--dialog-area-'+key, next=value+'px';
      if(root.style.getPropertyValue(property)!==next)root.style.setProperty(property,next);
    }
    // A reduced visual viewport can clip the focused amount even when the
    // modal itself fits. Scroll only its existing field area, keeping actions fixed.
    const active=document.activeElement,fields=active?.closest('dialog[open] .cb-simple-fields');
    if(fields){
      const field=active.getBoundingClientRect(),clip=fields.getBoundingClientRect();
      if(field.bottom>clip.bottom-4)fields.scrollTop+=field.bottom-clip.bottom+4;
      else if(field.top<clip.top+4)fields.scrollTop+=field.top-clip.top-4;
    }
  }
  let dialogFrame=0;
  function scheduleDialogPosition(){
    if(dialogFrame)return;
    dialogFrame=requestAnimationFrame(()=>{dialogFrame=0;positionDialogs();});
  }
  const dialogAreaObserver=new ResizeObserver(scheduleDialogPosition);
  for(const element of document.querySelectorAll('#app,.workspace,#main'))dialogAreaObserver.observe(element);
  window.addEventListener('resize',scheduleDialogPosition);
  window.addEventListener('scroll',scheduleDialogPosition,{passive:true});
  window.visualViewport?.addEventListener('resize',scheduleDialogPosition);
  window.visualViewport?.addEventListener('scroll',scheduleDialogPosition);
  document.addEventListener('focusin',event=>{if(event.target.closest?.('.cb-simple-fields'))scheduleDialogPosition();});
  const dialogScrolls=new WeakMap();
  const currentPage=()=>location.hash.split('?')[0];
  function restoreDialogScroll(dialog){
    const saved=dialogScrolls.get(dialog);
    if(saved&&saved.page===currentPage())window.scrollTo(saved.x,saved.y);
  }
  document.addEventListener('beforetoggle',event=>{
    if(!(event.target instanceof HTMLDialogElement))return;
    const dialog=event.target;
    if(event.newState==='open'){
      dialogScrolls.set(dialog,{x:window.scrollX,y:window.scrollY,page:currentPage()});
      positionDialogs();
    }
    // Native dialog autofocus/restoration can scroll the page before app handlers run.
    queueMicrotask(()=>restoreDialogScroll(dialog));
  },true);
  document.addEventListener('close',event=>{
    if(event.target instanceof HTMLDialogElement)queueMicrotask(()=>restoreDialogScroll(event.target));
  },true);
  positionDialogs();

  function capture(host) {
    const active=document.activeElement;
    let focus='';
    if(active&&host.contains(active)) {
      if(active.id)focus='#'+CSS.escape(active.id);
      else if(active.closest('.pager'))focus='.pager button:'+ (active===active.parentElement.lastElementChild?'last-child':'first-child');
      else for(const attribute of ['data-column','data-stats-scope','data-streak-type','data-config-tab','data-flight-page']) {
        if(active.hasAttribute(attribute)){focus=`[${attribute}="${CSS.escape(active.getAttribute(attribute))}"]`;break;}
      }
    }
    const x=window.scrollX,y=window.scrollY;
    const scrollSelector='.table-wrap,.tr-scroll';
    const scrolls=[...host.querySelectorAll(scrollSelector)].map((el,index)=>({
      id:el.id,index,
      x:el.scrollLeft,y:el.scrollTop
    }));
    return ()=>{
      const nextScrolls=host.querySelectorAll(scrollSelector);
      for(const item of scrolls){const el=item.id?host.querySelector('#'+CSS.escape(item.id)):nextScrolls[item.index];if(el){el.scrollLeft=item.x;el.scrollTop=item.y;}}
      if(focus&&!active.isConnected)host.querySelector(focus+':not(:disabled)')?.focus({preventScroll:true});
      if(window.scrollX!==x||window.scrollY!==y)window.scrollTo(x,y);
    };
  }
  function commit(host,write){const restore=capture(host);write();restore();}
  return {capture,commit,viewportArea};
})();
