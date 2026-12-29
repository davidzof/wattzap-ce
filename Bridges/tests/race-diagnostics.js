// Analysis only. No imports from or changes to the race model.
import fs from 'node:fs';
const n=v=>Number.isFinite(Number(v))?Number(v):null;
const avg=a=>a.length?a.reduce((s,v)=>s+v,0)/a.length:null;
const round=(v,d=2)=>v==null?null:Number(v.toFixed(d));
const group=(items,key)=>{const m=new Map();for(const a of items){const k=a[key];if(!m.has(k))m.set(k,[]);m.get(k).push(a);}return m;};
const esc=v=>{const s=v==null?'':String(v);return /[",\r\n]/.test(s)?`"${s.replaceAll('"','""')}"`:s;};
export function writeCSV(file,rows){if(!rows.length){fs.writeFileSync(file,'');return;}const keys=[...new Set(rows.flatMap(r=>Object.keys(r)))];fs.writeFileSync(file,[keys.join(','),...rows.map(r=>keys.map(k=>esc(r[k])).join(','))].join('\n')+'\n');}
export function readCSV(file){const s=fs.readFileSync(file,'utf8').replace(/^\uFEFF/,'');const records=[];let row=[],field='',quoted=false;for(let i=0;i<s.length;i++){const ch=s[i];if(quoted){if(ch==='"'&&s[i+1]==='"'){field+='"';i++;}else if(ch==='"')quoted=false;else field+=ch;}else if(ch==='"')quoted=true;else if(ch===','){row.push(field);field='';}else if(ch==='\n'){row.push(field.replace(/\r$/,''));records.push(row);row=[];field='';}else field+=ch;}if(field||row.length){row.push(field);records.push(row);}const [head,...data]=records;return (head?data:[]).filter(r=>r.some(x=>x!=='')).map(r=>Object.fromEntries(head.map((k,i)=>[k,r[i]??''])));}
export function analyseRace(result,run=1){
 const fullLength=result.length;
 const snapshots=result.samples??[];
 const rows=[],attacks=[],progression=[],warnings=[];
 const finishes=result.results.filter(r=>r.finish!=null).map(r=>r.finish);
 const winnerTime=finishes.length?Math.min(...finishes):null;
 const firstById=new Map(result.results.map(r=>[r.id,r]));
 const warningsFor=(id,code,detail,level='warning')=>warnings.push({run,seed:result.seed,riderId:id,level,code,detail});
 for(const r of result.results){
  const acts=r.attackLog??[];const genuine=acts.filter(a=>a.type!=='bridging');const bridges=acts.filter(a=>a.type==='bridging');
  const riderSamples=snapshots.map(s=>({t:s.t,...s.riders.find(p=>p.id===r.id)})).filter(s=>s.id!=null);
  const startReserve=riderSamples[0]?.wprimeKJ??r.wprimeKJ;
  const lastKm=riderSamples.filter(s=>s.x>=fullLength-1000);
  const firstFinal=lastKm[0];
  const finalUsed=firstFinal?Math.max(0,firstFinal.wprimeKJ-r.wprimeKJ):null;
  const counters=acts.filter(a=>a.type==='counterattacking').length;
  rows.push({run,seed:result.seed,rank:r.rank,id:r.id,strategy:r.strategy,ftp:r.ftp,
    finishSeconds:r.finish,wprimeKJ:r.wprimeKJ,attacks:r.attacks,spentKJ:r.spentKJ,recoveredKJ:r.recoveredKJ,
    attackDurationMean:avg(acts.map(a=>a.duration))??0,
    completed:r.finish!=null?1:0,gapSeconds:r.finish!=null&&winnerTime!=null?round(r.finish-winnerTime,3):'',
    startWprimeKJ:startReserve,finishReservePct:startReserve>0?round(100*r.wprimeKJ/startReserve):null,
    finalKmWprimeSpentKJ:round(finalUsed),genuineAttacks:genuine.length,bridges:bridges.length,counterattacks:counters,
    successfulAttacks:genuine.filter(a=>a.established).length,attackDurationGenuineMean:round(avg(genuine.map(a=>a.duration))),
    attackDurationBridgeMean:round(avg(bridges.map(a=>a.duration))),
    attackCostKJ:round(acts.reduce((s,a)=>s+(a.wprimeCostKJ??0),0)),
    distanceAtEnd:round(riderSamples.at(-1)?.x??null,1)});
  if(r.finish==null)warningsFor(r.id,'UNFINISHED','Rider did not finish in the simulation','error');
  if(genuine.length>=8&&genuine.filter(a=>Math.abs(a.duration-25)<.6).length/genuine.length>.65)
    warningsFor(r.id,'FIXED_SHORT_ATTACKS',`${genuine.length} attacks, ${genuine.filter(a=>Math.abs(a.duration-25)<.6).length} near 25 s`);
  if(acts.length>=15)warningsFor(r.id,'MANY_EFFORTS',`${acts.length} attacking/bridging efforts`);
  if(r.finish!=null&&startReserve>0&&r.wprimeKJ/startReserve>.75)
    warningsFor(r.id,'UNUSED_WPRIME',`${round(100*r.wprimeKJ/startReserve,1)}% W′ remaining`);
  if(r.wprimeKJ<-.001||r.wprimeKJ>startReserve+.25)warningsFor(r.id,'WPRIME_OUT_OF_RANGE',`W′ ${r.wprimeKJ} kJ / initial ${startReserve} kJ`,'error');
  for(const a of acts){
    const times=snapshots.filter(s=>s.t>=a.start&&s.t<=a.end);
    let maxLead=null,leadSamples=0;
    if(a.type!=='bridging')for(const s of times){const me=s.riders.find(p=>p.id===r.id);if(!me)continue;const behind=s.riders.filter(p=>p.id!==r.id&&p.x<=me.x).map(p=>me.x-p.x);const gap=behind.length?Math.min(...behind):null;if(gap!=null){maxLead=Math.max(maxLead??gap,gap);if(gap>12)leadSamples++;}}
    attacks.push({run,seed:result.seed,id:r.id,strategy:r.strategy,type:a.type,startSeconds:a.start,endSeconds:a.end,
      startDistance:a.startX,duration:a.duration,meanPower:round(a.meanPower,1),wprimeCostKJ:round(a.wprimeCostKJ,3),
      initialGap:round(a.initialGap),finalGap:round(a.finalGap),maxObservedGap:round(maxLead),
      observedTimeAheadSeconds:leadSamples*10,established:a.established?1:0,outcome:a.outcome,
      // A subsequent attack by a different rider within 30 s is a possible counterattack, not proof of tactical intent.
      counterattackWithin30s:0});
  }
 }
 // Detect distinct riders starting a genuine attack within 30 seconds after an earlier genuine effort ends.
 for(const a of attacks.filter(a=>a.type!=='bridging')){
   if(attacks.some(b=>b.id!==a.id&&b.type!=='bridging'&&b.endSeconds<=a.startSeconds&&a.startSeconds-b.endSeconds<=30))a.counterattackWithin30s=1;
 }
 for(const s of snapshots){
   const leader=Math.max(...s.riders.map(r=>r.x));
   for(const p of s.riders)progression.push({run,seed:result.seed,timeSeconds:s.t,id:p.id,strategy:firstById.get(p.id)?.strategy,
     distanceM:p.x,gapToLeaderM:leader-p.x,powerW:p.power,wprimeKJ:p.wprimeKJ,cpW:p.cp,state:p.state});
 }
 return {rows,attacks,progression,warnings};
}
export function summarise(rows,attacks=[]){
 const result=[];
 for(const [strategy,rr] of group(rows,'strategy')){
  const completed=rr.filter(r=>Number(r.completed)===1||r.completed==='1');
  const aa=attacks.filter(a=>a.strategy===strategy);
  const genuine=aa.filter(a=>a.type!=='bridging');
  result.push({strategy,riders:rr.length,wins:rr.filter(r=>Number(r.rank)===1).length,
    avgFTP:round(avg(rr.map(r=>n(r.ftp)).filter(v=>v!=null))),
    avgRank:round(avg(rr.map(r=>n(r.rank)).filter(v=>v!=null))),
    avgGapSeconds:round(avg(completed.map(r=>n(r.gapSeconds)).filter(v=>v!=null))),
    avgWprimeKJ:round(avg(rr.map(r=>n(r.wprimeKJ)).filter(v=>v!=null))),
    avgFinalKmWprimeSpentKJ:round(avg(rr.map(r=>n(r.finalKmWprimeSpentKJ)).filter(v=>v!=null))),
    effortsPerRider:round(aa.length/rr.length),attacksPerRider:round(genuine.length/rr.length),
    meanGenuineAttackSeconds:round(avg(genuine.map(a=>n(a.duration)).filter(v=>v!=null))),
    establishedPct:genuine.length?round(100*genuine.filter(a=>Number(a.established)===1).length/genuine.length):null,
    possibleCounterattacks:genuine.filter(a=>Number(a.counterattackWithin30s)===1).length});
 }
 return result.sort((a,b)=>a.strategy.localeCompare(b.strategy));
}
export function printSummary(rows,attacks,warnings){
 const per=summarise(rows,attacks);const uniqueRaces=new Set(rows.map(r=>r.seed));
 console.log(`\n${uniqueRaces.size} races, ${rows.length} rider results, ${warnings.filter(w=>w.level==='error').length} hard errors, ${warnings.filter(w=>w.level==='warning').length} diagnostic warnings`);
 console.log('Strategy         N Wins FTP  Rank  Gap(s) W′(kJ) Efforts Attacks Dur(s)');
 for(const r of per)console.log(`${r.strategy.padEnd(16)} ${String(r.riders).padStart(2)} ${String(r.wins).padStart(4)} ${String(r.avgFTP??'-').padStart(4)} ${String(r.avgRank??'-').padStart(5)} ${String(r.avgGapSeconds??'-').padStart(7)} ${String(r.avgWprimeKJ??'-').padStart(6)} ${String(r.effortsPerRider).padStart(7)} ${String(r.attacksPerRider).padStart(7)} ${String(r.meanGenuineAttackSeconds??'-').padStart(6)}`);
 if(warnings.length){const tally=Object.entries(Object.groupBy(warnings,w=>w.code)).map(([code,items])=>`${code}=${items.length}`);console.log('Warnings: '+tally.join(', '));}
 return per;
}
