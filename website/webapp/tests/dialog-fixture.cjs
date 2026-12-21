// Minimal native-dialog lifecycle shared by component fixtures.
// The real browser suite verifies focus, keyboard and modal presentation.
exports.documentForDialogs = onShow => ({
  activeElement:null,
  body:{append(){}},
  createElement(tag) {
    const listeners={}, buttons={};
    return {
      dataset:{},innerHTML:'',returnValue:'',setAttribute(){},remove(){},
      querySelector(selector){return buttons[selector]??= {};},
      addEventListener(name,fn){listeners[name]=fn;},
      close(value=''){this.returnValue=value;listeners.close?.();},
      showModal(){
        if(tag!=='dialog')throw Error('Expected a dialog');
        queueMicrotask(()=>buttons[onShow(this.innerHTML)?'[data-start-confirm]':'[data-start-cancel]'].onclick());
      }
    };
  }
});
