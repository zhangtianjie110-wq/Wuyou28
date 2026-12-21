'use strict';
window.TextRules=(()=>{
  const segmenter=new Intl.Segmenter('zh-CN',{granularity:'grapheme'});
  const parts=value=>[...segmenter.segment(value)].map(item=>item.segment);
  const count=value=>parts(value).length;
  function clean(value,label,max,{required=true,password=false}={}){
    if(value.length>(password?256:4096))throw Error(label+'格式不正确');
    for(const cluster of parts(value)){
      const emoji=(cluster.match(/\p{Extended_Pictographic}/gu)||[]).length;
      for(const char of cluster){
        const emojiPart=(char==='\u200d'&&emoji>=2)||(/[\ufe0e\ufe0f]/u.test(char)&&(emoji>0||cluster.includes('\u20e3')));
        if(/[\p{Cc}\p{Cf}\p{Cs}\p{Default_Ignorable_Code_Point}]/u.test(char)&&!emojiPart)throw Error(label+'不能包含换行、控制或不可见字符');
      }
      if(!/[\p{L}\p{N}\p{P}\p{S}\p{Z}]/u.test(cluster))throw Error(label+'不能只包含不可见字符');
    }
    const trimmed=value.normalize('NFC').trim(),length=count(password?value:trimmed);
    if(password&&value!==value.trim())throw Error('登录密码不能以空格开头或结尾');
    const min=password?10:required?1:0;
    if(length<min||length>max)throw Error(password?'登录密码需要10～64个字符':required?label+'需要1～'+max+'个字':label+'最多'+max+'个字');
    return password?value:trimmed;
  }
  const specs={
    'account-nickname':{label:'昵称',max:8,counter:'account-nickname-count'},
    'scheme-name':{label:'方案名称',max:6},
    'strategy-name':{label:'方案名称',max:6},
    'register-password':{label:'登录密码',max:64,password:true},
    'register-confirm':{label:'登录密码',max:64,password:true},
    'account-new-password':{label:'登录密码',max:64,password:true},
    'account-confirm-password':{label:'登录密码',max:64,password:true},
    'account-reset-password':{label:'登录密码',max:64,password:true}
  };
  function update(input){
    const spec=specs[input?.id];if(!spec)return;
    const counter=spec.counter&&document.getElementById(spec.counter);
    if(counter)counter.textContent=count(input.value)+'/'+spec.max;
    try{clean(input.value,spec.label,spec.max,spec);input.setCustomValidity('');}
    catch(error){input.setCustomValidity(error.message);}
  }
  const selector=Object.keys(specs).map(id=>'#'+id).join(',');
  const refresh=()=>document.querySelectorAll(selector).forEach(update);
  new MutationObserver(records=>{
    if(records.some(record=>[...record.addedNodes].some(node=>node.nodeType===1)))refresh();
  }).observe(document.documentElement,{childList:true,subtree:true});
  document.addEventListener('input',event=>update(event.target));
  document.addEventListener('compositionend',event=>update(event.target));
  document.addEventListener('reset',()=>queueMicrotask(refresh));
  document.addEventListener('focusin',event=>update(event.target));
  document.addEventListener('focusout',event=>{
    const input=event.target,spec=specs[input?.id];if(!spec||spec.password)return;
    try{input.value=clean(input.value,spec.label,spec.max,spec);}catch(_error){}
    update(input);
  });
  refresh();
  return {count,clean,update};
})();
