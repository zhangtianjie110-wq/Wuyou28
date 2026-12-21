'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const assets=path.join(__dirname,'../combination_assets'),ctx={};vm.createContext(ctx);
for(const file of ['roll-rules.js','combination-ids.js'])vm.runInContext(fs.readFileSync(path.join(assets,file),'utf8'),ctx);
const model=JSON.parse(fs.readFileSync(path.join(__dirname,'../combination_model.json')));
assert.equal(model.routes.length,6115-(model.pruning?.removedCount||0));
if(model.pruning){
 const excluded=new Set(model.pruning.removedKeys);
 assert.equal(excluded.size,74);
 assert.equal(excluded.size,model.pruning.removedCount);
 assert.ok(model.routes.every(r=>!excluded.has(r.config.key)));
 assert.equal(model.pruning.remaining,model.routes.length);
}
assert.equal(model.expansion.preservedRoutes,1858);
assert.equal(model.expansion.addedRoutes,4257);
assert.equal(model.expansion.frequencyMinimum,null);
const ids=new Set(),keys=new Set();
for(const {config:c,virtual} of model.routes){
 assert.ok(c.odds>=300&&c.odds<=4000);
 const currentNumber=ctx.RollRules.rawCatalogNumber(c.key);
 if(currentNumber)assert.equal(ctx.CombinationIds.get(c.key),currentNumber);
 else assert.match(ctx.CombinationIds.get(c.key),/^S\d{4,}$/);
 assert.ok(!ids.has(c.id)&&!keys.has(c.key));ids.add(c.id);keys.add(c.key);
 assert.deepEqual(c.enabled,c.probabilities.map(p=>p>=c.theory*c.rule.lift));
 assert.ok(Number.isInteger(virtual.completed)&&virtual.completed>0);
}
assert.ok(model.routes.some(r=>r.config.odds>2000));
console.log('PASS: '+model.routes.length+' historical identities remain decodable; current payouts have independent receiver-alignment checks');
