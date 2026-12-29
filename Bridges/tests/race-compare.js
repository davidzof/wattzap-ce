import {readCSV,summarise} from './race-diagnostics.js';
const [baseline,revised]=process.argv.slice(2);
if(!baseline||!revised){console.error('Usage: node tests/race-compare.js baseline.csv revised.csv');process.exit(1);}
const a=readCSV(baseline),b=readCSV(revised);
const seeds=rows=>new Set(rows.map(r=>String(r.seed)));
const sa=seeds(a),sb=seeds(b);
if(a.length!==b.length||sa.size!==sb.size||[...sa].some(s=>!sb.has(s)))console.warn('WARNING: differing run/seed coverage; comparisons may be misleading.');
const keys=rows=>new Set(rows.map(r=>`${r.seed}:${r.id}`));
const ka=keys(a),kb=keys(b);if(ka.size!==kb.size||[...ka].some(k=>!kb.has(k)))console.warn('WARNING: differing rider IDs/seed pairs.');
const grouped=rows=>new Map(summarise(rows).map(s=>[s.strategy,s]));
const original=grouped(a),updated=grouped(b);
const delta=(x,y)=>x==null||y==null?'n/a':(y-x>=0?'+':'')+(y-x).toFixed(2);
console.log('Strategy         N(base/new)  Wins(base/new)  Δ rank   Δ gap(s)  Δ W′(kJ)  Δ attacks/rider');
for(const key of [...new Set([...original.keys(),...updated.keys()])].sort()){
 const p=original.get(key),q=updated.get(key);
 if(!p||!q){console.log(`${key}: missing in one dataset`);continue;}
 console.log(`${key.padEnd(16)} ${String(p.riders+'/'+q.riders).padStart(11)} ${String(p.wins+'/'+q.wins).padStart(15)} ${delta(p.avgRank,q.avgRank).padStart(8)} ${delta(p.avgGapSeconds,q.avgGapSeconds).padStart(10)} ${delta(p.avgWprimeKJ,q.avgWprimeKJ).padStart(10)} ${delta(p.attacksPerRider,q.attacksPerRider).padStart(16)}`);
}
console.log('\nNegative rank/gap deltas indicate improvement; compare FTP distributions and seeds before attributing changes to strategy.');
