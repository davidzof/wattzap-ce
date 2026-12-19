// Racing 0.8 engine (embedded unchanged except configurable start offset and efficient route lookup).
// Experimental CP/W' balance plus independent endurance durability.
function capacity(ftp,c){return c.wprime*1000*ftp/c.ftp;}
function criticalPower(r,c){return r.ftp*Math.max(.65,1-r.fatigue);}
function powerLimit(r,c,dt){return Math.min(r.ftp*c.sprintFactor,criticalPower(r,c)+r.reserve/dt);}
function updatePhysiology(r,c,p,dt){
 const cp=criticalPower(r,c);
 if(p>cp)r.reserve=Math.max(0,r.reserve-(p-cp)*dt);
 else if(p<cp){const tau=546*Math.exp(-.01*(cp-p))+316;r.reserve+= (r.capacity-r.reserve)*(-Math.expm1(-dt/tau));}
 // Durability: empirical fourth-power load, calibrated by configurable hourly loss.
 r.fatigue=Math.min(.35,r.fatigue+c.enduranceRate*Math.pow(Math.min(p/r.ftp,1),4)*dt/3600);
}

// Estimated remaining time at sustainable power, using the known course profile.
function remainingTime(track,x,cp,c){let seconds=0;for(let a=Math.max(0,x);a<track.length;){const d=Math.min(250,track.length-a),s=Math.atan(track.grade(a+d/2)/100);const f=c.mass*9.81*(Math.sin(s)+c.crr*Math.cos(s));let lo=.3,hi=35;for(let i=0;i<16;i++){const v=(lo+hi)/2;if((f+.5*1.225*c.cda*v*v)*v>.97*cp)hi=v;else lo=v;}seconds+=d/((lo+hi)/2);a+=d;}return Math.max(1,seconds);}
function finishPower(cp,reserve,seconds,peak){return Math.min(peak,cp+reserve/Math.max(1,seconds));}

// Decisions use own reserves and observable positions/speeds, never rivals' reserves.
function catchResponse(r, remaining, random){
 const fraction=r.reserve/r.capacity;
 if(fraction<.15||r.strategy==='passive')return 'recovering';
 if(fraction>.35&&(r.strategy==='aggressive'||remaining<500)&&random<.65)return 'counterattacking';
 if(r.strategy==='steady')return 'recovering';
 return random<.75?'cooperating':'recovering';
}




// Standalone experimental race model; no DOM or Node dependencies.
const defaults={ftp:250,spread:10,count:10,mass:85,cda:.35,crr:.004,wprime:20,enduranceRate:.08,sprintFactor:3,attackSeconds:60,attackFactor:1.3,dt:.25};
const courses={flat:[[40000,0]],climb:[[10000,8]],rolling:Array.from({length:10},()=>[[2000,3],[2000,-3]]).flat(),mixed:[[30000,0],[10000,7]],pass:[[10000,6],[10000,-6],[5000,0]]};
function rng(seed){let s=seed>>>0;return ()=>{s=(Math.imul(1664525,s)+1013904223)>>>0;return s/4294967296;};}
function raceRoute(segments){let length=0;const points=segments.map(([d,g])=>({end:length+=d,g}));return {length,grade:x=>{let lo=0,hi=points.length-1;while(lo<hi){const mid=(lo+hi)>>1;if(x<points[mid].end)hi=mid;else lo=mid+1;}return points[lo].g;}};}
const strategies=['steady','chaser','passive','smart','aggressive','opportunist','assisted','timetrial','sprinter'];
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
function createRace(options={}){
 const {humanPower,...parameters}=options;
 const c={...defaults,...parameters};const track=raceRoute(c.segments??courses.mixed);const seed=c.seed??1;
 if(!Number.isInteger(c.count)||c.count<2||c.count>100||!(c.ftp>0&&c.dt>0&&c.dt<=.5&&c.spread>=0&&c.spread<=50&&c.mass>0&&c.wprime>0&&c.enduranceRate>=0&&c.enduranceRate<=.5&&c.sprintFactor>=c.attackFactor&&c.attackSeconds>0&&c.attackFactor>1)||!Number.isFinite(track.length)||track.length<=0)throw Error('Invalid configuration');
 const random=rng(seed),events=[],samples=[];let t=0;
 // A deterministic group rhythm, independent of the RNG used to assign riders.
 // Long phases give the human genuine recovery opportunities; attacks still
 // use their existing W′ and tactical logic.
 const tempoRandom=rng((seed^0x6a09e667)>>>0);
 // A committed breakaway should not be abandoned after only 10 seconds.
 // Bridging is different: a rider may stop as soon as the target wheel is reached.
 const MIN_COMMITTED_ATTACK_SECONDS=25;
 const tempoPace={relaxed:.72,normal:.87,racing:1.0};
 let tempo='normal',tempoUntil=75;
 const tempoHistory=[{t:0,phase:tempo,until:tempoUntil}];
 function advanceTempo(){
  if(t<tempoUntil)return;
  // Racing phases are deliberately shorter; recoveries last several minutes.
  const next=tempo==='relaxed'?'normal':tempo==='normal'?(tempoRandom()<.60?'relaxed':'racing'):'relaxed';
  const duration=next==='relaxed'?150+tempoRandom()*150:next==='normal'?90+tempoRandom()*100:50+tempoRandom()*75;
  tempo=next;tempoUntil=t+duration;
  tempoHistory.push({t:Math.round(t),phase:tempo,until:Math.round(tempoUntil)});
  events.push({t:Math.round(t),rider:null,type:'peloton tempo',detail:tempo});
 }

 const riders=Array.from({length:c.count},(_,id)=>{const variation=random()*2-1;const personality=strategies[Math.floor(random()*(c.expandedField?strategies.length:6))];return {id,ftp:c.ftp*(id?1+variation*c.spread/100:1),strategy:c.uniformStrategy??(id?personality:c.strategy??'smart'),x:(c.startOffset??0)-id*2.5,v:5,p:0,reserve:0,capacity:0,fatigue:0,attacks:0,attack:0,cool:0,effort:0,energy:0,saved:0,front:0,finish:null,random:rng(seed+Math.imul(id+1,2654435761)),next:0,target:0,observedAttacks:0,state:"bunch",partner:null,until:0,escaped:false,bridgeTarget:null,spent:0,recovered:0,draftSeconds:0,attackLog:[],currentAttack:null,eta:Infinity};});
 if(c.shuffleStart||c.uniformStrategy){const order=riders.map(r=>r.id);const shuffle=rng(Math.imul(seed^0x9e3779b9,0x85ebca6b));for(let i=order.length-1;i>0;i--){const j=Math.floor(shuffle()*(i+1));[order[i],order[j]]=[order[j],order[i]];}for(let i=0;i<order.length;i++)riders[order[i]].x=-i*2.5;}
 if(humanPower)riders[0].strategy='human';
 for(const r of riders){r.capacity=capacity(r.ftp,c);r.reserve=r.capacity;}
 const log=(r,type,detail='')=>events.push({t:Math.round(t*10)/10,rider:r.id,type,detail});
 const effective=r=>criticalPower(r,c);
 function transition(r,state,detail=""){if(r.state!==state){r.state=state;log(r,state,detail);}}
 const gapBehind=r=>{const gaps=riders.filter(b=>b.id!==r.id&&b.finish===null&&b.x<=r.x).map(b=>r.x-b.x);return gaps.length?Math.min(...gaps):null;};
 function endAttack(r,outcome,endTime=t){if(r.currentAttack){const a=r.currentAttack;const target=a.target===null?null:riders.find(b=>b.id===a.target);r.attackLog.push({...a,end:endTime,finalGap:target?target.x-r.x:gapBehind(r),targetDistance:target?target.x-a.targetStartX:null,duration:a.seconds,meanPower:a.seconds?a.joules/a.seconds:0,wprimeCostKJ:a.cost/1000,distance:r.x-a.startX,established:r.escaped,outcome});r.currentAttack=null;}}
 function startAttack(r,state="attacking",target=null){if(r.reserve<effective(r)*(c.attackFactor-1)*c.attackSeconds*.8||r.attack>0||r.cool>t||r.state==='sprinting')return false;if(state==='bridging'&&(!target||target.x-r.x<=12))return false;r.attack=c.attackSeconds;r.escaped=false;r.bridgeTarget=target?.id??null;r.partner=null;transition(r,state);r.currentAttack={start:t,startX:r.x,type:state,target:r.bridgeTarget,initialGap:target?target.x-r.x:gapBehind(r),targetStartX:target?.x??null,seconds:0,joules:0,cost:0};r.observedAttacks++;r.attacks++;log(r,'attack');return true;}

 function step(){
  if(done())return false;
  advanceTempo();
  const active=riders.filter(r=>r.finish===null).sort((a,b)=>b.x-a.x||a.id-b.id);const leader=active[0];
  const states=active.map((r,i)=>{const ahead=active.slice(0,i).filter(a=>a.x-r.x<=15&&a.x-r.x>=0);const wheel=ahead.at(-1);const gap=wheel?wheel.x-r.x:Infinity;const draft=wheel&&gap<12?1-(ahead.length>=3?.6:ahead.length===2?.5:.35)*clamp((12-gap)/9,0,1):1;return {r,wheel,gap,draft,leaderGap:leader.x-r.x,grade:track.grade(Math.max(0,r.x))};});
  // Detect a real separation followed by a catch; snapshot positions before decisions.
  const handled=new Set();
  for(const a of active){
   if(handled.has(a.id)||!a.currentAttack||a.attack<=0)continue;
   const age=t-a.currentAttack.start;
   if(a.state==='bridging'){
    const target=active.find(b=>b.id===a.bridgeTarget);
    if(!target){endAttack(a,'target unavailable');a.attack=0;a.cool=t+15;a.until=t+20;transition(a,'recovering');continue;}
    if(age<2||target.x-a.x>3)continue;
    if(!target.escaped||!target.currentAttack){endAttack(a,'wheel reached');a.attack=0;a.cool=t+15;a.until=t+20;transition(a,'recovering');handled.add(a.id);continue;}
    // Established attacker handles the catch, not the pursuing rider.
    continue;
   }
   if(!['attacking','counterattacking'].includes(a.state))continue;
   const behind=active.filter(b=>b.id!==a.id&&b.x<=a.x).sort((b,d)=>d.x-b.x)[0];
   const gap=behind?a.x-behind.x:Infinity;
   if(age>=2&&Number.isFinite(gap)&&a.currentAttack.initialGap!==null&&gap>12&&gap>a.currentAttack.initialGap+3){if(!a.escaped)log(a,'breakaway established');a.escaped=true;}
   // Keep a genuine attack/counterattack going for at least 25 seconds,
   // even if the group stays on the wheel or catches the rider quickly.
   // At that point a failed breakaway is neutralised; successful ones may
   // continue until caught or their normal attack timer expires.
   if(age<Math.min(MIN_COMMITTED_ATTACK_SECONDS,c.attackSeconds))continue;
   if(!a.escaped){if(age>=MIN_COMMITTED_ATTACK_SECONDS){endAttack(a,'neutralised');a.attack=0;a.cool=t+30;a.until=t+15;transition(a,'recovering');}continue;}
   const b=behind&&gap<=3&&behind.v>=a.v-.3?behind:null;
   if(!b||handled.has(b.id)||(b.currentAttack&&t-b.currentAttack.start<(b.state==='bridging'?2:5)))continue;
   handled.add(a.id);handled.add(b.id);
   log(a,'caught',`by rider ${b.id}`);log(b,'catch',`rider ${a.id}`);
   endAttack(a,'caught');endAttack(b,'catch');a.attack=0;b.attack=0;a.cool=t+15;b.cool=t+15;
   const ar=catchResponse(a,track.length-a.x,a.random()),br=catchResponse(b,track.length-b.x,b.random());
   for(const [r,other,response] of [[a,b,ar],[b,a,br]]){
    if(['steady','timetrial','human'].includes(r.strategy)){transition(r,'bunch');continue;}r.partner=other.id;r.until=t+30;
    if(response==='counterattacking'){r.cool=t;if(startAttack(r,'counterattacking'))continue;}
    transition(r,response==='counterattacking'?'recovering':response,`with rider ${other.id}`);
   }
  }
  for(const s of states){const {r,wheel,gap,draft,leaderGap,grade}=s;const ftp=effective(r),remaining=track.length-r.x;
   if(r.attack===0&&r.until<=t&&['cooperating','recovering','refusing'].includes(r.state)){transition(r,'bunch');r.partner=null;}
   if(t>=r.next){r.next=t+2;const roll=r.random();const near=remaining<Math.max(500,r.v*55);const chase=leaderGap>12&&leaderGap<150;const visibleAttack=active.some(a=>a.id!==r.id&&a.x>r.x&&a.x-r.x<100&&a.p>c.ftp*1.12);const strategy=r.strategy;
    if(!Number.isFinite(r.eta)||t%10<2)r.eta=remainingTime(track,r.x,ftp,c);
    const fraction=r.reserve/r.capacity;
    let attack=false;let pace=.91;
    if(strategy==='steady')pace=1;
    if(strategy==='passive')pace=.83;
    if(strategy==='chaser'){pace=.98;attack=visibleAttack||chase;}
    if(strategy==='aggressive'){pace=.96;attack=roll<.018||near;}
    if(strategy==='opportunist'){pace=.91;attack=(grade>3&&roll<.025)||near||(leaderGap<8&&active.some(a=>a.observedAttacks>=3)&&roll<.015);}
    if(strategy==='smart'||strategy==='assisted'){pace=grade>3?.99:.96;attack=fraction>.45&&((chase&&leaderGap>12&&leaderGap<90&&r.eta<900)||(grade>4&&r.eta<600&&roll<.025));}
    if(strategy==='sprinter'){pace=.97;attack=fraction>.65&&chase&&leaderGap<60&&r.eta<180;}
    if(strategy==='timetrial'){pace=1;attack=false;}
    if(strategy==='assisted'&&Math.floor(t/2)%15===0){const advice=near?'attack':chase&&leaderGap>45?'chase':'save';log(r,'radio',advice);if(advice==='attack')attack=true;if(advice==='chase')pace=1;}
    if(attack&&r.until<=t&&!handled.has(r.id))startAttack(r,chase?'bridging':'attacking',chase?leader:null);
    // Following power is estimated from observable wheel speed, not opponent FTP.
    const slope=Math.atan(grade/100);const force=c.mass*9.81*(Math.sin(slope)+c.crr*Math.cos(slope));
    const targetV=wheel?Math.max(0,wheel.v+clamp((gap-2.5)*.45,-2,2)):r.v;
    const follow=(force+.5*1.225*c.cda*draft*targetV**2)*targetV/.97;
    // A rider setting the pace normally holds back when the peloton relaxes.
    // Following riders instead match the wheel ahead; no artificial power cap
    // is placed on attacks, genuine chases, time trials or finishing efforts.
    const following=wheel&&gap<12;
    const activeChase=chase&&(visibleAttack||leaderGap>30);
    const groupPace=(!following&&strategy!=='timetrial'&&!activeChase&&!r.attack)
      ?Math.min(pace,tempoPace[tempo]):pace;
    r.target=following?clamp(follow,0,ftp):ftp*groupPace;
   }
   if(r.state==='cooperating'){
    const partner=active.find(a=>a.id===r.partner);
    if(!partner||Math.abs(partner.x-r.x)>15){transition(r,'bunch');r.partner=null;}
    else if(partner.state!=='cooperating'){transition(r,'refusing');}
    else {const leadTurn=Math.floor(t/15)%2===Number(r.id>partner.id);r.target=leadTurn?Math.min(ftp*.98,ftp*tempoPace[tempo]):Math.min(ftp*.88,r.target);}
   }
   if(r.state==='recovering'||r.state==='refusing')r.target=Math.min(r.target,ftp*.82);
   let requested=r.attack>0?ftp*c.attackFactor:Math.min(ftp,r.target);
   if(r.strategy==='timetrial')requested=finishPower(ftp,r.reserve,r.eta,r.ftp*c.sprintFactor);
   if(['smart','assisted','sprinter'].includes(r.strategy)){
    const eta=Math.min(r.eta,remaining/Math.max(1,r.v));
    const window=r.strategy==='sprinter'?18:75;
    if(eta<=window){requested=finishPower(ftp,r.reserve,eta,r.ftp*c.sprintFactor);if(r.state!=='sprinting'){endAttack(r,'final effort');r.attack=0;transition(r,'sprinting');}}
    else if(r.strategy!=='sprinter'&&grade>3&&r.state==='bunch'&&!r.attack&&tempo==='racing')requested=Math.max(requested,ftp*.99);
   }
   r.p=Math.min(powerLimit(r,c,c.dt),requested);
   if(r.id===0&&humanPower){r.p=humanPower({t,dt:c.dt,distance:r.x,speed:r.v,grade});if(!Number.isFinite(r.p)||r.p<0)throw Error("Invalid measured power");}
   const slope=Math.atan(grade/100),aero=.5*1.225*c.cda*r.v*r.v;
   const resist=c.mass*9.81*(Math.sin(slope)+c.crr*Math.cos(slope))+aero*draft;
   const drive=Math.min(550,.97*r.p/Math.max(r.v,.35));const v=clamp(r.v+clamp((drive-resist)/c.mass,-5,5)*c.dt,0,35);
   s.newV=typeof c.cornerSpeedLimit==='function'?Math.min(v,c.cornerSpeedLimit(Math.max(0,r.x),grade)):v;s.newX=r.x+(r.v+s.newV)*.5*c.dt;r.energy+=r.p*c.dt;const before=r.reserve;updatePhysiology(r,c,r.p,c.dt);if(r.currentAttack){r.currentAttack.seconds+=c.dt;r.currentAttack.joules+=r.p*c.dt;r.currentAttack.cost+=Math.max(0,before-r.reserve);}r.spent+=Math.max(0,before-r.reserve);r.recovered+=Math.max(0,r.reserve-before);if(draft<.999)r.draftSeconds+=c.dt;r.saved+=aero*(1-draft)*r.v*c.dt/.97;if(!wheel)r.front+=c.dt;
  }
  // Commit every position before recording end-of-step gaps.
  for(const s of states){s.oldX=s.r.x;s.r.x=Math.min(track.length,s.newX);s.r.v=s.newV;}
  for(const s of states){const r=s.r;if(s.newX>=track.length){r.finish=t+c.dt*clamp((track.length-s.oldX)/(s.newX-s.oldX),0,1);r.x=track.length;endAttack(r,'finish',t+c.dt);log(r,'finish');}if(r.attack>0){r.attack-=c.dt;if(r.attack<=1e-8){endAttack(r,'duration elapsed',t+c.dt);r.attack=0;r.cool=t+30;r.until=t+15;transition(r,'recovering');log(r,'attack ended',`${Math.round(r.reserve/1000*10)/10} kJ remaining`);}}}
  if(Math.round(t/c.dt)%Math.round(10/c.dt)===0)samples.push({t:Math.round(t),riders:riders.map(r=>({id:r.id,x:Math.round(r.x),power:Math.round(r.p),wprimeKJ:Math.round(r.reserve/100)/10,cp:Math.round(effective(r)),attacks:r.attacks,state:r.state}))});t+=c.dt;return true;
 }
 function done(){return t>=21600||riders.every(r=>r.finish!==null);}
 function result(){const results=[...riders].sort((a,b)=>(a.finish??Infinity)-(b.finish??Infinity)||b.x-a.x).map((r,i)=>({id:r.id,rank:i+1,strategy:r.strategy,ftp:Math.round(r.ftp),finish:r.finish,wprimeKJ:Math.round(r.reserve/100)/10,cp:Math.round(effective(r)),attacks:r.attacks,kJ:Math.round(r.energy/1000),draftKJ:Math.round(r.saved/1000),frontSeconds:Math.round(r.front),draftSeconds:Math.round(r.draftSeconds),spentKJ:r.spent/1000,recoveredKJ:r.recovered/1000,state:r.state,attackLog:r.attackLog}));return {seed,config:c,length:track.length,tempoHistory,results,events,samples,completed:results.every(r=>r.finish!==null)};
}
 return {step,done,result,track,riders,events,get time(){return t;},get tempo(){return tempo;}};
}
function simulate(options={}){const race=createRace(options);while(race.step()){}return race.result();}




export { createRace, simulate, defaults, courses, strategies };
