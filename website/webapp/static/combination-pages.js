'use strict';
window.CombinationPages = (() => {
  // Match the fixed navigation edge on desktop and narrow screens.
  const header=document.querySelector('.site-topbar');
  const toolbarTop=()=>document.documentElement.style.setProperty('--site-toolbar-top',
    Math.max(0,header?.getBoundingClientRect().bottom||0)+'px');
  if(header)new ResizeObserver(toolbarTop).observe(header);
  window.addEventListener('resize',toolbarTop,{passive:true});
  toolbarTop();
  const pages = {
    'combination-analysis': ['条件中心', 'auto-simulation.html'],
    'combination-backtest': ['条件分析', 'condition-analysis.html']
  };
  const canonical=route=>route==='combination-simulation'?'combination-analysis':route;
  const frames = new Map();
  const positions = new Map();
  let container=null,permitted=false,activeLocation=null;
  function retainedHost(){
    if(!container){container=document.createElement('div');container.id='combination-page-host';document.querySelector('#main').append(container);}
    return container;
  }
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.data?.type !== 'combination-height') return;
    const frame = [...frames.values()].find(candidate => candidate.contentWindow === event.source);
    if (!frame) return;
    const height = Number(event.data.height);
    if (Number.isFinite(height) && height >= 100 && height <= 100000) {
      const nextHeight = Math.ceil(height) + 'px';
      if (frame.style.height !== nextHeight) frame.style.height = nextHeight;
      if (!frame.dataset.ready) {
        frame.dataset.ready = '1';
        frame.dispatchEvent(new Event('combination-ready'));
      }
    }
  });
  function makeFrame(route) {
    const finishPerformance=globalThis.WebsitePerformance?.start('document',route);
    const [title, file] = pages[route];
    const frame = document.createElement('iframe');
    frame.className = 'combination-frame';
    frame.title = title;
    frame.loading = 'eager';
    frame.classList.add('combination-frame-preload');
    frame.setAttribute('aria-hidden','true');
    frame.inert=true;
    frame.src = '/combination/' + file + '?embed=1';
    frame.addEventListener('load', () => {frame.classList.add('combination-frame-loaded');finishPerformance?.();}, {once: true});
    frames.set(route, frame);
    retainedHost().append(frame);
    return frame;
  }
  function warm(route) {
    route=canonical(route);
    if(!permitted)return null;
    if (frames.has(route)) return frames.get(route);
    const frame = makeFrame(route);
    frame.classList.add('combination-frame-preload');
    frame.setAttribute('aria-hidden', 'true');
    return frame;
  }
  function hide(){
    if(activeLocation){
      const route=activeLocation.split('|')[0],scroll=document.querySelector('#phone-scroll');
      positions.set(route,{location:activeLocation,x:window.scrollX,y:window.scrollY,phoneX:scroll?.scrollLeft,phoneY:scroll?.scrollTop});
    }
    activeLocation=null;
    for(const frame of frames.values()){
      // The retained document paints glass in the host. Hide it in this same
      // commit, rather than waiting for the iframe's next animation frame.
      if(frame.beachMaterials)frame.beachMaterials.hidden=true;
      frame.classList.add('combination-frame-preload');frame.setAttribute('aria-hidden','true');frame.inert=true;
    }
    document.querySelector('#page').hidden=false;
  }
  function mount(host, route) {
    route=canonical(route);
    permitted=true;
    // The shell mounts before and after its async account check. Only a new
    // navigation may resume/reset a retained document; a second mount must
    // preserve selections made while that check was in flight.
    const nextLocation=route+'|'+location.hash;
    if(activeLocation===nextLocation){host.hidden=true;return;}
    hide();
    const frame = frames.get(route) || makeFrame(route);
    frame.classList.remove('combination-frame-preload');
    frame.removeAttribute('aria-hidden');
    frame.inert=false;
    activeLocation=nextLocation;
    frame.contentWindow?.postMessage({type:'combination-resume'},location.origin);
    host.hidden=true;
    const saved=positions.get(route);
    if(saved?.location===nextLocation){
      // The shell hides/shows the retained frame before its account check.
      // Restore once after that layout; a later navigation cancels this work.
      requestAnimationFrame(()=>{
        if(activeLocation!==nextLocation||frames.get(route)!==frame)return;
        window.scrollTo(saved.x,saved.y);
        const scroll=document.querySelector('#phone-scroll');
        if(scroll&&saved.phoneY!==undefined)scroll.scrollTo(saved.phoneX,saved.phoneY);
      });
    }
  }
  function reset(){
    permitted=false;
    hide();for(const frame of frames.values()){frame.beachMaterials?.remove();frame.remove();}frames.clear();positions.clear();
  }
  function preload() {
    // Called only after the shell has received an authenticated VIP session.
    // Retaining a document loaded before the cookie exists would retain a 401.
    // Warm documents only on navigation intent; hidden documents defer data reads.
    permitted=true;
  }
  for(const event of ['pointerover','focusin'])document.addEventListener(event,e=>{
    const link=e.target.closest('#nav a');
    if(link&&pages[link.hash.slice(1)])warm(link.hash.slice(1));
  },{passive:true});
  return {mount, warm, hide, reset, preload};
})();
