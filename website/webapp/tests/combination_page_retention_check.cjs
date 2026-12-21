const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor() {
    this.children = []; this.dataset = {}; this.style = {setProperty(){}}; this.attrs = {};
    this.messages=[];this.contentWindow={postMessage:data=>this.messages.push(data)};
    const classes = new Set();
    this.classList = { add: name => classes.add(name), remove: name => classes.delete(name), contains: name => classes.has(name) };
  }
  append(child) {
    // Moving a retained frame can destroy its browsing context.
    child.attachments = (child.attachments || 0) + 1;
    child.parent = this; this.children.push(child);
  }
  remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
  setAttribute(key, value) { this.attrs[key] = value; }
  removeAttribute(key) { delete this.attrs[key]; }
  addEventListener() {}
  getBoundingClientRect() { return {bottom:64}; }
}
const main = new Element(), page = new Element(), window = {addEventListener() {}, scrollTo() {}};
const document = {
  documentElement:new Element(),
  createElement: () => new Element(),
  querySelector: selector => selector === '#main' ? main : page,
  addEventListener() {}
};
const location={origin:'http://test',hash:'#combination-analysis'};
vm.runInNewContext(fs.readFileSync('webapp/static/combination-pages.js', 'utf8'), {window, document,location,requestAnimationFrame:fn=>fn(),ResizeObserver:class{observe(){}}});
const api = window.CombinationPages;
assert.equal(api.warm('combination-analysis'),null);
assert.equal(main.children.length,0);
api.mount(page, 'combination-analysis');
const host = main.children[0], analysis = host.children[0];
const material = new Element();
material.hidden=false;
material.remove=()=>{material.removed=true;};
analysis.beachMaterials=material;
assert.equal(analysis.src,'/combination/auto-simulation.html?embed=1');
assert.equal(api.warm('combination-simulation'),analysis,'legacy simulation uses the same retained document');
assert.equal(host.children.length,1);
analysis.persistedSelection = {period: 100000, page: 2, sort: 'current'};
api.mount(page,'combination-analysis');
assert.equal(analysis.messages.length,1,'account recheck must not resume twice');
location.hash='#combination-analysis?key=other';api.mount(page,'combination-analysis');
assert.equal(analysis.messages.length,2,'a changed deep link must resume');
api.mount(page, 'combination-backtest');
assert.equal(material.hidden,true,'route background must hide synchronously with its frame');
assert.equal(host.children[1].src,'/combination/condition-analysis.html?embed=1');
assert.equal(analysis.inert, true);
assert.equal(analysis.attrs['aria-hidden'], 'true');
api.mount(page, 'combination-analysis');
assert.equal(analysis.messages.length,3,'returning from another page must resume');
assert.equal(host.children[0], analysis);
assert.equal(analysis.attachments, 1);
assert.deepEqual(analysis.persistedSelection, {period: 100000, page: 2, sort: 'current'});
assert.equal(analysis.inert, false);
assert.equal(page.hidden, true);
api.hide();
assert.equal(page.hidden, false);
assert.ok(host.children.every(frame => frame.inert));
api.mount(page,'combination-analysis');
assert.equal(analysis.messages.length,4,'genuine reentry must resume even with the same hash');
api.reset();
assert.equal(material.removed,true,'account reset must remove host-painted backgrounds');
assert.equal(host.children.length, 0);
assert.equal(api.warm('combination-backtest'),null);
api.mount(page, 'combination-analysis');
assert.notEqual(host.children[0], analysis);
assert.equal(host.children[0].persistedSelection, undefined);
console.log('PASS: frame identity, single attachment, retained selection, inactive isolation, account reset');
