import { test } from 'node:test';
import assert from 'node:assert/strict';
import { simulate, createRace } from '../js/race-engine.js';
import { simulate as baselineSimulate } from './original-engine.js';

const options={seed:42,ftp:190,spread:10,count:11,mass:85,segments:[[500,2],[500,8],[300,-2]],startOffset:30,dt:.25};

test('AI 0.9 is intentionally different from the preserved 0.8 baseline',()=>{
  const before=baselineSimulate(options);
  const after=simulate(options);
  assert.equal(after.completed,true);
  assert.equal(after.results.length,before.results.length);
  assert.notDeepStrictEqual(after.results,before.results);
});
test('determinism for identical seed and options',()=>{
  assert.deepStrictEqual(simulate(options),simulate(options));
});
test('W prime stays between zero and capacity, and riders stay on course',()=>{
  const race=createRace(options);
  while(race.step()){
    for(const rider of race.riders){
      assert.ok(rider.reserve>=-1e-8 && rider.reserve<=rider.capacity+1e-8);
      assert.ok(rider.x<=race.track.length);
      assert.ok(Number.isFinite(rider.x));
    }
  }
  assert.equal(race.done(),true);
});
test('passive riders are wheelsuckers with a finishing effort',()=>{
 const race=simulate({...options,uniformStrategy:'passive',spread:0});
 assert.ok(race.completed);
 assert.ok(race.results.every(r=>r.strategy==='passive'));
 assert.ok(race.results.some(r=>r.spentKJ>3), 'Wheelsuckers should make a finishing effort');
 assert.ok(race.results.some(r=>r.wprimeKJ>0), 'Wheelsuckers should not be forced to empty W prime');
 assert.ok(race.results.every(r=>r.attacks===0), 'Wheelsuckers should not initiate attacks');
});
test('steady riders also use W prime in the finish',()=>{
 const race=simulate({...options,uniformStrategy:'steady',spread:0});
 assert.ok(race.results.some(r=>r.spentKJ>3), 'Steady riders should make a finishing effort');
 assert.ok(race.results.some(r=>r.wprimeKJ>0), 'No forced zero-W prime finish');
});
test('human power remains input-controlled and never generates AI sprint power',()=>{
 let count=0;
 const race=createRace({...options,humanPower:()=>{count++;return 170;}});
 while(race.step()){}
 assert.ok(count>0);
 assert.ok(race.riders[0].energy>0);
 assert.ok(race.riders[0].p===170);
});

test('AI power never exceeds 2.5 times individual FTP by default',()=>{
 const race=createRace({...options,segments:[[2800,0]]});
 while(race.step())for(const r of race.riders){
   assert.ok(r.p<=r.ftp*2.5+1e-8, `rider ${r.id} requested ${r.p} W`);
 }
});
test('relative cap and optional absolute cap can be overridden',()=>{
 for(const c of [{sprintPowerFactor:2},{sprintPowerFactor:3,sprintPowerMaxWatts:420}]){
  const race=createRace({...options,...c,segments:[[2800,0]]});
  while(race.step())for(const r of race.riders){
    const cap=Math.min(r.ftp*c.sprintPowerFactor,c.sprintPowerMaxWatts??Infinity);
    assert.ok(r.p<=cap+1e-8, `${r.id}: ${r.p} > ${cap}`);
  }
 }
});
test('human power is not capped by the AI ceiling',()=>{
 const race=createRace({...options,segments:[[500,0]],sprintPowerFactor:1.5,sprintPowerMaxWatts:250,humanPower:()=>600});
 race.step();
 assert.equal(race.riders[0].p,600);
 assert.ok(race.riders.slice(1).every(r=>r.p<=250));
});
test('invalid ceiling configuration is rejected',()=>{
 for(const c of [{sprintPowerFactor:0},{sprintPowerFactor:-1},{sprintPowerMaxWatts:0},{sprintPowerMaxWatts:-500}])
  assert.throws(()=>createRace({...options,...c}),/Invalid configuration/);
});
test('short flat race does not force every rider to exhaust W prime',()=>{
 const result=simulate({...options,segments:[[2812,0]]});
 assert.ok(result.completed);
 assert.ok(result.results.some(r=>r.wprimeKJ>1));
 assert.ok(result.results.some(r=>r.spentKJ>5));
});

test('long flat race: wheelsuckers stay on wheels without attacking',()=>{
 const race=simulate({...options,ftp:200,segments:[[16000,0]],humanPower:()=>200});
 const wheel=race.results.find(r=>r.strategy==='passive');
 assert.ok(wheel,'seed 42 should include a passive rider');
 assert.equal(wheel.attacks,0);
 assert.ok(wheel.draftSeconds>600,'wheelsucker should spend meaningful time drafting');
 assert.ok(wheel.frontSeconds<wheel.draftSeconds,'wheelsucker should avoid leading a solo group');
});
test('long flat race: chasers do not repeatedly bridge to a steady human',()=>{
 const race=simulate({...options,ftp:200,segments:[[16000,0]],humanPower:()=>200});
 const chasers=race.results.filter(r=>r.strategy==='chaser');
 assert.ok(chasers.length>0);
 assert.ok(chasers.every(r=>r.attacks<=5),'steady human power must not trigger repeated bridging');
 assert.ok(race.completed);
});

test('0.9.3 group pursuit is optional and deterministic when disabled',()=>{
 const config={...options,segments:[[5000,0]],humanPower:()=>200,ftp:200,groupPursuit:false};
 assert.deepEqual(simulate(config),simulate(config));
 assert.throws(()=>createRace({...config,groupPursuit:'yes'}),/Invalid configuration/);
});

test('cooperative pursuit changes tactics without artificially modifying physics',()=>{
 const config={...options,segments:[[16000,0]],ftp:200,humanPower:()=>200};
 let changed=0;
 for(const seed of [42,43,44,45,46]){
  const old=simulate({...config,seed,groupPursuit:false});
  const revised=simulate({...config,seed,groupPursuit:true});
  assert.ok(revised.completed);
  assert.ok(revised.results.every(r=>r.wprimeKJ>=0));
  if(JSON.stringify(old.results)!==JSON.stringify(revised.results))changed++;
 }
 assert.ok(changed>0,'pursuit should alter the race through rider power decisions');
});

test('cooperative pursuit preserves the ability to escape by riding harder',()=>{
 const race=simulate({...options,ftp:200,segments:[[16000,0]],humanPower:()=>240});
 const human=race.results.find(r=>r.id===0);
 assert.equal(human.rank,1,'a strong solo rider must still be able to win');
});
