'use strict';
// Period statistics around native, non-overlapping completed combinations.
// The incomplete left boundary is never treated as a measured interval.
globalThis.ConditionAnalysis = (() => {
  const PAGE_SIZE=20;
  // Reference return from one yuan, including stake. Probability reciprocals
  // describe frequency, not the receiver's payout. Round only between legs.
  function referencePayout({types,seq}){
    if(!Array.isArray(types)||!types.length||types.length!==seq?.length)throw Error('组合条件无效');
    if(RollRules.catalogNumber(types.join(',')+':'+seq.join('|'))){
      const legs=RollRules.simulationProject(types,seq,1),last=legs.at(-1);
      return {minimum:last.returned/100,maximum:last.returnedMax/100};
    }
    let stakes=[100],returns=[];
    types.forEach((type,i)=>{
      returns=[];
      for(const stake of stakes){
        const error=RollRules.stakeError(type,seq[i],stake);
        if(error)throw Error(error);
        for(const rate of RollRules.spec(type,seq[i]).rates){
          const returned=RollRules.pay(stake,rate);
          if(returned>RollRules.payoutCap)throw Error('返还超过赔付上限');
          returns.push(returned);
        }
      }
      stakes=[...new Set(returns.map(RollRules.nextStake))];
    });
    return {minimum:Math.min(...returns)/100,maximum:Math.max(...returns)/100};
  }
  function validate(rows,previous){
    if(!Array.isArray(rows)||!rows.length)throw Error('没有可分析的开奖数据');
    let last=previous;
    for(const row of rows){
      if(!Array.isArray(row)||!Number.isSafeInteger(row[0])||row[0]<1||
        !/^\d\+\d\+\d$/.test(row[2])||row[2].split('+').reduce((s,v)=>s+Number(v),0)!==row[3]||
        typeof row[1]!=='string'||!Number.isFinite(Date.parse(row[1].replace(' ','T'))))throw Error('开奖数据格式无效');
      // Issue order is authoritative. Older archives contain clock corrections;
      // those timestamps must not reorder or reject otherwise continuous draws.
      if(last&&row[0]!==last[0]+1)throw Error('开奖历史缺期，请等待补齐');
      last=row;
    }
  }
  const quantile=(values,p)=>{
    if(!values.length)return null;
    const sorted=[...values].sort((a,b)=>a-b),at=(sorted.length-1)*p,lo=Math.floor(at);
    return sorted[lo]+(sorted[Math.ceil(at)]-sorted[lo])*(at-lo);
  };
  function candles(rounds,rows){
    const size=Math.max(1,Math.ceil(rounds.length/160)),bars=[];
    let value=0;
    for(let i=0;i<rounds.length;i+=size){
      const chunk=rounds.slice(i,i+size),bar={open:value,high:value,low:value,start:rows[chunk[0].start],end:rows[chunk.at(-1).end],rounds:chunk.length};
      for(const round of chunk){value+=round.net/100;bar.high=Math.max(bar.high,value);bar.low=Math.min(bar.low,value);}
      bar.close=value;bars.push(bar);
    }
    return bars;
  }
  function analyze({rows,previous,condition,count}){
    validate(rows,previous);
    if(!Number.isSafeInteger(count)||count<1)throw Error('历史范围无效');
    const offset=Math.max(0,rows.length-count);
    previous=offset?rows[offset-1]:previous;rows=rows.slice(offset);
    const {types,seq,theory}=condition;
    if(!Array.isArray(types)||!types.length||types.length!==seq?.length||types.some(t=>!RollRules.configs[t]))throw Error('组合条件无效');
    if(types.some(t=>t.startsWith('relation'))&&!previous)throw Error('同反玩法缺少前一期参照');
    const replay=RollRules.replay({rows,previous,types,seq,details:true});
    if(replay.limitError)throw Error('原有规则无法完成分析：'+replay.limitError);
    const hits=[];let last=null;
    for(const round of replay.rounds){
      if(!round.success)continue;
      const end=rows[round.end];
      hits.push({index:hits.length+1,start:rows[round.start],end,gap:last?end[0]-last[0]:null,
        following:[1,2,3].map(n=>rows[round.end+n]||null)});last=end;
    }
    const gaps=hits.filter(r=>r.gap!==null).map(r=>r.gap),total=gaps.reduce((s,v)=>s+v,0);
    const follow=Array.from({length:3},()=>({total:0,counts:Array(28).fill(0)}));
    hits.forEach(hit=>hit.following.forEach((row,i)=>{if(row){follow[i].total++;follow[i].counts[row[3]]++;}}));
    return {count:rows.length,first:rows[0],last:rows.at(-1),hits,gaps,follow,
      multiplier:Number.isFinite(theory)&&theory>0?1/theory:null,
      rate:hits.length/rows.length,average:gaps.length?total/gaps.length:null,
      median:quantile(gaps,.5),p90:quantile(gaps,.9),p95:quantile(gaps,.95),
      current:last?rows.at(-1)[0]-last[0]:rows.length,lowerBound:!last,
      lastGap:gaps.at(-1)??null,lastHit:last,candles:candles(replay.rounds,rows),
      completed:replay.completed,pending:!!replay.pending};
  }
  function page(hits,index){
    const pages=Math.max(1,Math.ceil(hits.length/PAGE_SIZE));
    index=Math.min(pages,Math.max(1,index));
    const start=(index-1)*PAGE_SIZE;
    return {index,pages,start,items:hits.slice().reverse().slice(start,start+PAGE_SIZE)};
  }
  return Object.freeze({analyze,validate,quantile,page,referencePayout,PAGE_SIZE});
})();
