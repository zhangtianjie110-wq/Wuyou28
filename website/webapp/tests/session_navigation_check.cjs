'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('webapp/static/app.js','utf8');
const resume=source.slice(source.indexOf('async function resumeSession(){'),source.indexOf('void resumeSession();'));
async function check(hash,{autoLogin=true,auth=null}={}){
 const events=[],location={hash,pathname:'/',search:'?preview=1'};
 const context={location,history:{replaceState(_state,_title,url){events.push(['replace',url]);location.hash=url.slice(url.indexOf('#'));}},
  state:{epoch:0,csrf:'',user:null},authMode:()=>auth,
  api:async()=>({csrf:'test-session',user:{id:1},auto_login:autoLogin}),
  showApp:()=>events.push(['app']),showLogin:mode=>events.push(['login',mode]),
  showGuest:()=>events.push(['guest']),loadOverview:async()=>{},toast:()=>{},window:{},
  renderRoute:async()=>events.push(['render',location.hash])};
 vm.createContext(context);vm.runInContext(resume,context);await context.resumeSession();
 return {events,location};
}
(async()=>{
 for(const hash of ['#omissions','#combination-analysis','#combination-backtest?condition=sum%2Csum%3A5%7C26&occurrences=100','#tasks','#profile','#vip']){
  const result=await check(hash);
  assert.equal(result.location.hash,hash,'automatic login must retain the requested page and filters');
  assert.deepEqual(result.events,[['app'],['render',hash]]);
 }
 const root=await check('');
 assert.equal(root.location.hash,'#trends','an empty entry still defaults to the home page');
 const regular=await check('#omissions',{autoLogin:false});
 assert.equal(regular.location.hash,'#omissions');
 const login=await check('#login',{auth:'login'});
 assert.deepEqual(login.events,[['login','login']],'explicit login must retain its authentication flow');
 console.log('PASS: automatic login retains pages and query filters; default home and explicit login still work');
})().catch(error=>{console.error(error);process.exitCode=1;});
