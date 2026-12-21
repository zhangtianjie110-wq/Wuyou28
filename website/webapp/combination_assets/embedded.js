'use strict';
const mobileShared=new URLSearchParams(location.search).get('mobile')==='1';
if(mobileShared){
  document.documentElement.classList.add('mobile-shared');
  const route=new URLSearchParams(location.search).get('hostRoute');
  if(route?.startsWith('#combination-backtest'))window.CombinationHostHash=route;
  window.addEventListener('message',event=>{
    if(event.origin!==location.origin||event.source!==window.parent||event.data?.type!=='combination-route')return;
    if(typeof event.data.hash==='string'&&/^#combination-(analysis|backtest)(\?|$)/.test(event.data.hash)){
      window.CombinationHostHash=event.data.hash;window.dispatchEvent(new Event('combination-resume'));
    }
  });
}
if(window.parent===window&&new URLSearchParams(location.search).get('embed')!=='1'){
  const route=location.pathname.endsWith('/auto-simulation.html')?'combination-analysis':'combination-backtest';
  location.replace('/#'+route+(location.search?'?'+location.search.slice(1):''));
}
// Retain calculated results while inactive; resume reads immediately on return.
window.CombinationActivity={
  visible:()=>!document.hidden&&(!window.frameElement||(!window.frameElement.inert&&!window.parent.document.hidden))
};
window.addEventListener('message',event=>{
  if(event.origin===location.origin&&event.source===window.parent&&event.data?.type==='combination-resume')window.dispatchEvent(new Event('combination-resume'));
});
document.addEventListener('visibilitychange',()=>window.dispatchEvent(new Event(CombinationActivity.visible()?'combination-resume':'combination-suspend')));
if(window.frameElement){
  const activity=new MutationObserver(()=>{if(!CombinationActivity.visible())window.dispatchEvent(new Event('combination-suspend'));});
  activity.observe(window.frameElement,{attributes:true,attributeFilter:['inert']});
  window.addEventListener('pagehide',()=>activity.disconnect(),{once:true});
}
window.addEventListener('online',()=>{if(CombinationActivity.visible())window.dispatchEvent(new Event('combination-resume'));});
if (new URLSearchParams(location.search).get('embed') === '1') {
  document.documentElement.classList.add('embedded');
  document.addEventListener('DOMContentLoaded', () => {
    let reportedHeight=0;
    const reportSize = () => {
      const height=Math.ceil(document.body.getBoundingClientRect().height)+2;
      if(height===reportedHeight)return;
      reportedHeight=height;
      window.parent.postMessage({type:'combination-height',height},location.origin);
    };
    new ResizeObserver(reportSize).observe(document.body);
    reportSize();
    // The frame grows with its content; CSS sticky cannot follow parent scroll.
    // Move the original toolbar without cloning controls or changing layout.
    const toolbar=location.pathname.endsWith('/auto-simulation.html')?document.querySelector('.filters'):location.pathname.endsWith('/condition-analysis.html')?document.querySelector('.settings-panel'):null;
    let toolbarOffset=0,toolbarFrame=0;
    // Paint card materials in the host document, where backdrop-filter can
    // sample the single shared photograph across the iframe boundary.
    let beachMaterials=null;
    const syncBeachMaterials=()=>{
      const frame=window.frameElement,desktop=!mobileShared&&window.parent.matchMedia('(min-width:768px)').matches;
      if(!frame||!document.body.classList.contains('beach-embedded'))return;
      if(!desktop||frame.inert){if(beachMaterials)beachMaterials.hidden=true;document.documentElement.classList.remove('beach-host-materials');return;}
      if(!beachMaterials){
        beachMaterials=window.parent.document.createElement('div');
        beachMaterials.className='beach-frame-materials';beachMaterials.setAttribute('aria-hidden','true');
        frame.beachMaterials=beachMaterials;
        frame.parentElement.appendChild(beachMaterials);
      }
      beachMaterials.hidden=false;
      document.documentElement.classList.add('beach-host-materials');
      const origin=beachMaterials.getBoundingClientRect(),bounds=frame.getBoundingClientRect();
      const surfaces='.filters,.surface,.settings-panel,.chart-panel,.records-panel,.metrics,.empty';
      const cards=[...document.querySelectorAll(surfaces)].filter(e=>e.getClientRects().length&&!e.closest('dialog')&&!e.parentElement.closest(surfaces));
      while(beachMaterials.children.length<cards.length)beachMaterials.appendChild(window.parent.document.createElement('div'));
      while(beachMaterials.children.length>cards.length)beachMaterials.lastChild.remove();
      // Read geometry together before writing, so each material does not force
      // layout again for the next one.
      const geometry=cards.map(card=>({rect:card.getBoundingClientRect(),radius:getComputedStyle(card).borderRadius,toolbar:card.matches('.filters,.settings-panel')}));
      geometry.forEach(({rect:r,radius,toolbar},i)=>{const layer=beachMaterials.children[i],s=layer.style;layer.dataset.material=toolbar?'toolbar':'surface';s.left=`${bounds.left+r.left-origin.left}px`;s.top=`${bounds.top+r.top-origin.top}px`;s.width=`${r.width}px`;s.height=`${r.height}px`;s.borderRadius=radius;});
    };
    const beachSizes=new ResizeObserver(()=>scheduleToolbar());
    if(document.body.classList.contains('beach-embedded'))document.querySelectorAll('main, .filters,.surface,.settings-panel,.chart-panel,.records-panel,.metrics,.empty').forEach(e=>beachSizes.observe(e));
    const pinToolbar=()=>{
      toolbarFrame=0;
      syncBeachMaterials();
      if(!toolbar||window.frameElement?.inert)return;
      // Desktop keeps only the host navigation fixed. Leave page filters in
      // their natural document position; retain the existing phone behavior.
      if(!mobileShared&&(window.parent.document.documentElement.hasAttribute('data-desktop-mobile')||window.parent.matchMedia('(min-width:768px)').matches)){
        toolbarOffset=0;
        toolbar.style.removeProperty('transform');
        return;
      }
      const hostBounds=window.frameElement?.getBoundingClientRect();
      const parentDoc=window.parent.document;
      const header=hostBounds?parentDoc.querySelector('.site-topbar,.phone-header'):null;
      const scrollBounds=mobileShared&&hostBounds?parentDoc.querySelector('#phone-scroll')?.getBoundingClientRect():null;
      const visibleTop=Math.max(0,header?.getBoundingClientRect().bottom||0,scrollBounds?.top||0);
      const naturalTop=toolbar.getBoundingClientRect().top-toolbarOffset;
      const limit=Math.max(0,toolbar.closest('main').getBoundingClientRect().bottom-naturalTop-toolbar.offsetHeight);
      const next=Math.min(limit,Math.max(0,visibleTop-(hostBounds?.top||0)-naturalTop));
      if(Math.abs(next-toolbarOffset)>.01){toolbarOffset=next;toolbar.style.transform=`translateY(${next}px)`;}
    };
    const scheduleToolbar=()=>{if(toolbar&&!toolbarFrame)toolbarFrame=requestAnimationFrame(pinToolbar);};
    // Host-relative card positions stay fixed while the desktop page scrolls.
    const scheduleScrollToolbar=()=>{
      if(!mobileShared&&(window.parent.document.documentElement.hasAttribute('data-desktop-mobile')||window.parent.matchMedia('(min-width:768px)').matches))return;
      scheduleToolbar();
    };
    const toolbarSizes=new ResizeObserver(scheduleToolbar);
    const toolbarHost=new MutationObserver(scheduleToolbar);
    if(toolbar){
      toolbarSizes.observe(document.body);
      const header=window.parent.document.querySelector('.site-topbar,.phone-header');
      if(header)toolbarSizes.observe(header);
      if(window.frameElement)toolbarHost.observe(window.frameElement,{attributes:true,attributeFilter:['inert','class','style']});
      window.addEventListener('scroll',scheduleScrollToolbar,{passive:true});
      window.addEventListener('resize',scheduleToolbar,{passive:true});
      window.addEventListener('combination-resume',scheduleToolbar);
      scheduleToolbar();
    }
    // Center dialogs within the part of this document visible in the site viewport.
    const placeDialogs = () => {
      const dialogs=document.querySelectorAll('dialog[open]');
      if(!dialogs.length||window.frameElement?.inert)return;
      const bounds = window.frameElement?.getBoundingClientRect();
      if (!bounds) return;
      const header = window.parent.document.querySelector('.site-topbar,.phone-header');
      const phoneBounds=mobileShared?window.parent.document.querySelector('#phone-scroll')?.getBoundingClientRect():null;
      const dockBounds=mobileShared?window.parent.document.querySelector('.phone-dock')?.getBoundingClientRect():null;
      const area=window.parent.StableUI?.viewportArea()||{left:0,top:0,right:window.parent.innerWidth,bottom:window.parent.visualViewport?.height||window.parent.innerHeight};
      const headerBottom=header?.getBoundingClientRect().bottom||0;
      const visibleTop = Math.max(area.top,area.bottom-headerBottom>=240?headerBottom:0,phoneBounds?.top||0);
      const top = Math.max(0, visibleTop - bounds.top);
      const visibleBottom=Math.min(area.bottom,phoneBounds?.bottom||Infinity,dockBounds?dockBounds.top-8:Infinity);
      const bottom = Math.min(bounds.height, visibleBottom - bounds.top);
      const left=Math.max(0,area.left-bounds.left),right=Math.min(bounds.width,area.right-bounds.left);
      document.documentElement.style.setProperty('--dialog-area-width',Math.max(0,right-left)+'px');
      document.documentElement.style.setProperty('--dialog-area-height',Math.max(0,bottom-top)+'px');
      for (const dialog of dialogs) {
        dialog.style.maxHeight = Math.max(0, bottom - top - 32) + 'px';
        dialog.style.maxWidth=Math.max(0,right-left-32)+'px';
        dialog.style.margin = '0';
        dialog.style.left = (left+right)/2+'px';
        dialog.style.transform = 'translateX(-50%)';
        dialog.style.top = Math.max(top + 16, top + (bottom - top - dialog.getBoundingClientRect().height) / 2) + 'px';
      }
    };
    document.addEventListener('toggle', placeDialogs, true);
    // Native modal focus can scroll both the iframe and its parent document.
    const dialogScrolls=new WeakMap();
    const restoreScroll=dialog=>{
      const saved=dialogScrolls.get(dialog);
      if(!saved||saved.route!==window.parent.location.hash)return;
      window.scrollTo(saved.x,saved.y);
      window.parent.scrollTo(saved.parentX,saved.parentY);
      const scroll=window.parent.document.querySelector('#phone-scroll');
      if(scroll&&saved.phoneY!==undefined)scroll.scrollTo(saved.phoneX,saved.phoneY);
      if(dialog.open)placeDialogs();
    };
    document.addEventListener('beforetoggle',event=>{
      if(!(event.target instanceof HTMLDialogElement))return;
      const dialog=event.target;
      if(event.newState==='open')dialogScrolls.set(dialog,{
        x:window.scrollX,y:window.scrollY,
        parentX:window.parent.scrollX,parentY:window.parent.scrollY,
        phoneX:window.parent.document.querySelector('#phone-scroll')?.scrollLeft,
        phoneY:window.parent.document.querySelector('#phone-scroll')?.scrollTop,
        route:window.parent.location.hash
      });
      queueMicrotask(()=>restoreScroll(dialog));
    },true);
    document.addEventListener('close',event=>{
      if(event.target instanceof HTMLDialogElement)queueMicrotask(()=>restoreScroll(event.target));
    },true);
    // Report data can resize a dialog after it has opened.
    const dialogSizes = new ResizeObserver(placeDialogs);
    document.querySelectorAll('dialog').forEach(dialog => dialogSizes.observe(dialog));
    window.parent.addEventListener('scroll', placeDialogs, {passive: true});
    window.parent.addEventListener('scroll', scheduleScrollToolbar, {passive: true});
    const phoneScroll=window.parent.document.querySelector('#phone-scroll');
    phoneScroll?.addEventListener('scroll',placeDialogs,{passive:true});
    phoneScroll?.addEventListener('scroll',scheduleScrollToolbar,{passive:true});
    window.parent.addEventListener('resize', placeDialogs, {passive: true});
    window.parent.addEventListener('resize', scheduleToolbar, {passive: true});
    window.parent.visualViewport?.addEventListener('resize',placeDialogs,{passive:true});
    window.addEventListener('pagehide', () => {
      beachSizes.disconnect();beachMaterials?.remove();
      if(window.frameElement?.beachMaterials===beachMaterials)delete window.frameElement.beachMaterials;
      dialogSizes.disconnect();
      toolbarSizes.disconnect();toolbarHost.disconnect();
      cancelAnimationFrame(toolbarFrame);
      window.parent.removeEventListener('scroll',scheduleScrollToolbar);
      phoneScroll?.removeEventListener('scroll',scheduleScrollToolbar);
      window.parent.removeEventListener('resize',scheduleToolbar);
      window.parent.visualViewport?.removeEventListener('resize',placeDialogs);
      window.parent.removeEventListener('scroll', placeDialogs);
      phoneScroll?.removeEventListener('scroll',placeDialogs);
      window.parent.removeEventListener('resize', placeDialogs);
    }, {once: true});
  });
}
document.addEventListener('click', event => {
  const link = event.target.closest('a[href^="/#"]');
  if (link && window.parent !== window) {
    event.preventDefault();
    if(mobileShared)window.parent.postMessage({type:'combination-navigate',hash:new URL(link.href).hash},location.origin);
    else window.parent.location.hash = new URL(link.href).hash;
  }
});
