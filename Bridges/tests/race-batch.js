import fs from 'node:fs';
import { simulate, courses, defaults } from '../js/race-engine.js';
import { analyseRace, printSummary, writeCSV } from './race-diagnostics.js';
const args=process.argv.slice(2);
const get=(name, fallback)=>{const i=args.indexOf(`--${name}`);return i>=0?args[i+1]:fallback;};
const courseName=get('course','climb');
const races=Number(get('races','10'));
const ftp=Number(get('ftp','190'));
const spread=Number(get('spread','10'));
const count=Number(get('count','11'));
const baseSeed=Number(get('seed','42'));
const out=get('out','');
const progressionOut=get('progression','');
const detailPrefix=get('details','');
if(!Number.isInteger(races)||races<1||races>1000)throw Error('Use --races between 1 and 1000');
if(!Number.isInteger(baseSeed)||!Number.isFinite(ftp)||!Number.isFinite(spread)||!Number.isInteger(count))throw Error('Invalid batch arguments');
let segments=courses[courseName];
if(!segments && fs.existsSync(courseName)){
 const data=JSON.parse(fs.readFileSync(courseName,'utf8'));
 segments=Array.isArray(data)?data:data.segments??data.config?.segments;
}
if(!segments)throw Error(`Unknown course: ${courseName}`);
const rows=[],attacks=[],progression=[],warnings=[];
for(let run=0;run<races;run++){
 const result=simulate({seed:baseSeed+run,ftp,spread,count,segments,startOffset:30});
 const analysis=analyseRace(result,run+1);
 rows.push(...analysis.rows);attacks.push(...analysis.attacks);warnings.push(...analysis.warnings);
 if(progressionOut)progression.push(...analysis.progression);
 if((run+1)%10===0||run===races-1)console.error(`Completed ${run+1}/${races}`);
}
const byStrategy=printSummary(rows,attacks,warnings);
if(out){writeCSV(out,rows);console.log(`Saved ${out}`);}
if(progressionOut){writeCSV(progressionOut,progression);console.log(`Saved ${progressionOut}`);}
if(detailPrefix){
 writeCSV(`${detailPrefix}-attacks.csv`,attacks);
 writeCSV(`${detailPrefix}-warnings.csv`,warnings);
 writeCSV(`${detailPrefix}-strategies.csv`,byStrategy);
 fs.writeFileSync(`${detailPrefix}-metadata.json`,JSON.stringify({course:courseName,segments,races,baseSeed,ftp,spread,count,engineDefaults:defaults,diagnosticsVersion:1},null,2)+'\n');
 console.log(`Saved ${detailPrefix}-{attacks,warnings,strategies}.csv and metadata.json`);
}
if(warnings.some(w=>w.level==='error'))process.exitCode=2;
