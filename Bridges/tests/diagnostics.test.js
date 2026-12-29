import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {simulate} from '../js/race-engine.js';
import {analyseRace,readCSV,writeCSV,summarise} from './race-diagnostics.js';
const result=simulate({seed:42,ftp:190,spread:10,count:11,segments:[[300,0],[900,8],[300,-2]],startOffset:30});
test('diagnostics do not mutate race result',()=>{
 const before=JSON.stringify(result);
 const a=analyseRace(result);
 assert.equal(JSON.stringify(result),before);
 assert.equal(a.rows.length,11);
 assert.equal(a.progression.length,result.samples.length*11);
 assert.equal(a.attacks.length,result.results.reduce((n,r)=>n+r.attackLog.length,0));
 assert.ok(a.rows.every(r=>r.genuineAttacks+r.bridges===r.attacks));
});
test('summary and CSV roundtrip',()=>{
 const a=analyseRace(result);const summary=summarise(a.rows,a.attacks);
 assert.ok(summary.length>1);
 assert.equal(summary.reduce((s,r)=>s+r.riders,0),11);
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wattzap134-'));
 try{const p=path.join(dir,'sample.csv');writeCSV(p,[{foo:'comma,quote"',bar:'line\nnext'}]);assert.deepEqual(readCSV(p),[{foo:'comma,quote"',bar:'line\nnext'}]);}
 finally{fs.rmSync(dir,{recursive:true,force:true});}
});
