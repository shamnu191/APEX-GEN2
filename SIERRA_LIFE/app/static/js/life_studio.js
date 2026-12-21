(()=>{'use strict';
const root=document.getElementById('lifeStudio'),studioRoot=root;
if(!root)return;
const $ = id => root.querySelector('#'+CSS.escape(id)),
    nf = n => Number(n).toLocaleString('en-US', {
        maximumFractionDigits: 9
    }),
    esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
    } [c]));
const icons = {
    play: '<path d="m9 5 12 7-12 7Z"/>',
    check: '<path d="m5 12 4 4L19 6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    pause: '<path d="M9 5v14m6-14v14"/>',
    factory: '<path d="M3 21V8l7 4V6l7 4V3h4v18Z M7 17h2m4 0h2"/>',
    box: '<path d="m3 7 9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4M12 11v10"/>',
    shield: '<path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6Z"/><path d="m8 12 3 3 5-6"/>',
    arrow: '<path d="M4 12h16m-6-6 6 6-6 6"/>'
};
const icon = n => `<svg class="icon" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24" aria-hidden="true">${icons[n]||icons.check}</svg>`;
const dateText = v => v ? new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Riyadh',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23'
}).format(new Date(v)) : '—';
const dayText = v => v ? String(v).split('-').reverse().join('-') : '—';
const today = () => new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Riyadh',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit'
}).format(new Date());
const datePlus = (days) => {
    let d = new Date(today() + 'T12:00:00Z');
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10)
};
let orders = [],
    active = null,
    animationPaused = false,
    finishOrder = null,
    toastTimer, serial = 0;
const current = () => orders.find(o => o.id === active),
    remaining = o => o.qty - o.produced - o.loss,
    unreconciled = m => Math.max(0, Math.round((m.issued - m.consumed - m.returned - m.loss) * 1e9) / 1e9),
    percent = o => (o.produced + o.loss) * 100 / o.qty;

const qFind = k => qAll().find(x => x.key === k);

/* Completion and release are separate decisions. A failed inspection is complete. */
const resultText={PENDING:'Select',PASSED:'Passed',ON_HOLD:'On hold',FAILED:'Failed'};
const completeCheck=c=>c.status==='PASSED'||c.status==='FAILED';
function inspectionTotals(b){
 const rows=b.qa.checks, count=status=>rows.filter(c=>c.status===status).length;
 return {count:rows.length,done:rows.filter(completeCheck).length,passed:count('PASSED'),failed:count('FAILED'),held:count('ON_HOLD')}
}
const batchHeld=b=>b.qa.held||b.qa.checks.some(c=>['FAILED','ON_HOLD'].includes(c.status));
function qBlock(b){
 const reasons=[],s=inspectionTotals(b);
 if(s.count<3)reasons.push('At least three inspections are required');
 if(s.failed)reasons.push(s.failed===1?'One inspection failed':s.failed+' inspections failed');
 if(s.held)reasons.push(s.held===1?'One inspection is on hold':s.held+' inspections on hold');
 if(s.count>s.done+s.held)reasons.push('Awaiting inspection results');
 if(b.qa.held)reasons.push('Quality hold is active');
 if(b.exp<=today())reasons.push('Expired batch');
 if(!b.location)reasons.push('Storage location missing');
 return [...new Set([...reasons,...(b.blockers||[])])]
}
const canReviewRelease=b=>b.quarantine>0&&b.qa.checks.length>=3&&b.qa.checks.every(c=>c.status==='PASSED')&&!qBlock(b).length;
const qReady=canReviewRelease;
function inspectionSelect(c,b){
 const options=Object.entries(resultText).map(([key,label])=>`<option value="${key}" ${c.status===key?'selected':''} ${key==='PENDING'?'disabled':''}>${label}</option>`).join('');
 return `<div class="resultField" data-value="${c.status}"><select id="inspection-${c.id}" data-inspection="${c.id}" aria-label="${esc(c.name)} result" ${b.quarantine&&b.permissions.inspect?'':'disabled'}>${options}</select>${icon('down')}</div>`
}
function inspectionRows(b){
 const {count,done,passed,failed,held}=inspectionTotals(b);
 const tally=`<div class="resultCount" role="status"><strong>${done} of ${count} completed</strong><span class="countGood">${passed} passed</span>${failed?`<span class="countFail">${failed} failed</span>`:''}${held?`<span class="countHold">${held} on hold</span>`:''}</div>`;
 const rows=b.qa.checks.map(c=>{
  const label=c.remarks?'View notes':'Add notes';
  const doc=b.quarantine?`<button type="button" class="noteLink" data-qtest="${c.id}" aria-label="Inspection notes for ${esc(c.name)}" title="${esc(label)}">${esc(label)}</button>`:c.remarks?`<small>${esc(c.remarks)}</small>`:'';
  const completed=completeCheck(c);
  return [`<label class="checkTitle" for="inspection-${c.id}">${esc(c.name)}</label>${doc}`,inspectionSelect(c,b),
   `<span class="checkCompletion ${completed?'done':'open'} ${c.status==='FAILED'?'negative':''}">${icon(completed?'ok':'clock')}${completed?'Completed':'Pending'}</span>`]
 });
 const result=`<div class="subtools resultSummary">${tally}${b.quarantine?`<button class="quiet" data-qaction="add">${icon('plus')} Add check</button>`:''}</div><div id="inspectionGrid">${table(['Inspection','Result','Status'],rows)}</div>`;
 if(!b.quarantine)return result;
 let reason=failed?'Batch blocked by a failed inspection.':held?'On-hold inspections are pending.':b.qa.held?'Quality must clear the hold.':'';
 return result+`<div class="sumline"><button class="quiet" data-qaction="other">${icon('sliders')}Quality actions</button><span class="checkHelp ${failed?'issue':''}">${reason}</span><button class="quiet" data-section="decision">Decisions ${icon('arrow')}</button></div>`
}
function qStatus(b) {
    if (b.quarantine && b.qa.checks.some(c=>c.status==='FAILED')) return ['Inspection failed','cancelled'];
    if (b.quarantine && b.qa.held) return ['Quality hold','cancelled'];
    if (b.quarantine && b.qa.checks.some(c=>c.status==='ON_HOLD')) return ['On hold','pending'];
    if (b.exp <= today()) return ['Expired', 'cancelled'];
    if (b.quarantine > 0) {
        if (b.released > 0) return ['Partially released', 'pending'];
        return qReady(b) ? ['Ready to release', 'running'] : ['In quarantine', 'pending']
    }
    return b.released > 0 ? (b.rejected > 0 ? ['Release / rejection complete', 'running'] : ['Quality released', 'running']) : ['Rejected', 'cancelled']
}
const qMatches = (b, v) => v === 'all' || (v === 'pending' && b.quarantine > 0) || (v === 'ready' && qReady(b)) || (v === 'hold' && b.quarantine>0 && batchHeld(b)) || (v === 'released' && b.released > 0) || (v === 'rejected' && b.rejected > 0);


/* Animated line illustration. All movement uses its own clock, independent of order data. */
function lineArt(mode,uid='line',standalone=false){
 const idle=mode==='standby',running=mode==='running', pending=mode==='pending', closed=mode==='finished', qa=['qa','hold','ready','released','rejected'].includes(mode), hold=mode==='hold'||mode==='rejected',release=mode==='released'||mode==='ready';
 const signal=mode==='cancelled'?'#91a2b9':hold?'#ff7582':pending||idle||mode==='qa'?'#ffc669':'#47f4d0';
 const repeat=(n,fn)=>Array.from({length:n},(_,i)=>fn(i)).join('');
 const u=n=>'url(#'+n+')',g=(x,y,s,a='')=>`<g transform="translate(${x} ${y})" ${a}>${s}</g>`,
 r=(x,y,w,h,c,rx=0,a='')=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="${c}" ${a}/>`,
 e=(x,y,rx,ry,c,a='')=>`<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="${c}" ${a}/>`,
 p=(d,c,a='')=>`<path d="${d}" fill="${c}" ${a}/>`,
 l=(d,c,w=1,a='')=>p(d,'none',`stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" ${a}`),
 txt=(x,y,t,size,c='#eef9ff',a='')=>`<text x="${x}" y="${y}" font-size="${size}" fill="${c}" font-family="Inter,Arial,sans-serif" font-weight="700" ${a}>${t}</text>`,
 use=(id,x=0,y=0,a='')=>`<use href="#${id}" x="${x}" y="${y}" ${a}/>`;
 const grad=(name,colors,vertical=false,radial=false)=>{
  const t=radial?'radialGradient':'linearGradient';return `<${t} id="${name}" ${vertical&&!radial?'x2="0" y2="1"':''}>`+colors.map((col,i)=>{const [color,alpha]=col.split('/');return `<stop offset="${i/(colors.length-1)}" stop-color="#${color}" stop-opacity="${alpha||1}"/>`}).join('')+`</${t}>`
 };
 const metal=u('alloy'),teal=u('enamel'),dark=u('graphite'),gold=u('gold'),face=u('panel'),frame=u('frame'),top='#eefaff',edge='#5b7692';
 const palette={white:[face,top,'#8199af'],teal:[u('aqua'),'#5de3de','#08727f'],steel:[frame,'#cfe3ef','#465f7b'],blue:[u('board'),'#617fa2','#1b334e'],black:[dark,'#385370','#102438'],orange:[gold,'#ffe49e','#a75513'],oak:['#bf8950','#e4b675','#855131'],paper:[u('paper'),'#ffe0a4','#b57841']};
 function block(x,y,w,h,d=7,shade='white'){
  let [f,t,s]=palette[shade]||shade,dy=d*.68;
  return g(x,y,p(`M0 0l${d} -${dy}h${w}l-${d} ${dy}Z`,t)+p(`M${w} 0l${d} -${dy}v${h}l-${d} ${dy}Z`,s)+r(0,0,w,h,f,.8)+r(0,0,w,1,'#ffffff',0,'opacity=".3"')+r(0,h-1,w,1,'#163755',0,'opacity=".3"'));
 }
 function cylinder(x,y,w,h,fill=metal,cap=top,ry=w*.128){
  return g(x,y,p(`M${-w/2} 0a${w/2} ${ry} 0 0 0 ${w} 0v${h}a${w/2} ${ry} 0 0 1 -${w} 0Z`,fill)+e(0,0,w/2,ry,cap)+e(0,0,w*.445,ry*.7,fill,'opacity=".48"')+l(`M${-w/2} 0a${w*.5} ${ry} 0 0 0 ${w} 0`,'#f6feff',1,'opacity=".75"'));
 }
 const ground=(x,y,w,h=22)=>e(x,y,w,h,u('shadow'));
 const vent=(x,y,w,n)=>repeat(n,i=>r(x,y+i*4,w,2.2,'#26445e',.9)+r(x,y+i*4+2,w,.75,'#dbf1ff'));
 function tube(d,w=9,c='#a5bbca'){
  return l(d,'#18304a',w+3)+l(d,'#455d78',w+1)+l(d,c,w-1)+l(d,'#f3fcff',w*.25,'transform="translate(-1 -1.4)" opacity=".88"');
 }
 const lamp=(x,y,c=signal,s=3)=>e(x,y,s*5,s*5,c,'opacity=".065"')+e(x,y,s*2,s*2,c,'opacity=".18"')+e(x,y,s,s,c)+e(x-.45,y-.7,s*.36,s*.25,'white','opacity=".87"');
 function beacon(x,y){return g(x,y,r(-2,0,4,18,metal)+cylinder(0,0,11,4,dark,edge,1.8)+r(-4.5,-14,9,14,signal,3)+r(-3,-13,2,11,'#fff',1,'opacity=".66"')+e(0,-7,20,20,u('led'),'data-fx="beacon"'))}
 function display(x,y,w=38,h=28){
  return g(x,y,r(-1,-1,w+2,h+2,'#e9f5ff',3)+r(0,0,w,h,'#344f6b',3)+r(2.5,2.5,w-5,h-5,'#092239',1)+r(5,5,w*.45,2,signal,1)+r(5,9,w*.36,1,'#adcede')+repeat(6,i=>r(5+i*(w-10)/6,h-5-(i*7%9)-2,(w-11)/7,2+i*7%9,i<4?'#28bad3':signal,.6))+r(w-9,6,4,2,'#8acbd8'));
 }
 const feet=(x,y)=>block(x,y,8,8,4,'steel')+block(x-3,y+7,14,4,5,'black');
 function box(x,y,w=38,h=32,d=12){
  return g(x,y,block(0,0,w,h,d,'paper')+p(`M${w*.4} 0l${d} -${.68*d}h${.19*w}l-${d} ${.68*d}z`,'#fff0d3')+r(w*.4,0,w*.19,h*.27,'#f7d7a1')+r(4,h*.37,w*.42,h*.44,'#fff8e5',.7)+r(6,h*.45,w*.22,1.8,'#596778')+repeat(5,i=>r(6+i*2,h*.61,(i%2?1:1.5),h*.14,'#74593c'))+p(`M${w*.69} ${h*.76}v-5h-1.5l3-3 3 3h-1.5v5zm6 0v-5h-1l2.5-3 2.5 3h-1v5Z`,'#84572e')+l(`M2 ${h-2}H${w-1}`,'#a7733a',.8));
 }
 function pallet(x,y,n=2,rows=2,cls=''){
  let w=n*39+6;
  return g(x,y,ground(w*.54,7,w*.78,15)+block(0,6,w,4,20,'oak')+repeat(3,i=>block(i*(w-13)/2,0,13,7,16,'oak'))+block(-1,-4,w+2,5,20,'oak')+repeat(rows,j=>repeat(n,i=>box(2+i*39,-37-j*33)))+cls);
 }
 function can(x,y,cap=true){
  return g(x,y,cylinder(0,-29,24,27,u('porcelain'),'#e1f1fd',3)+cylinder(0,-23,24,13,teal,'#168f9b',2.7)+p('M-5 -10 0 -19 5 -10H2l-2-4-2 4Z','#f4ffff')+r(-4,-6,8,1.6,'#638da3',.7)+(cap?cylinder(0,-32,25,5,teal,'#82efe3',3)+r(-7,-30,1,3,'white',0,'opacity=".6"'):e(0,-29,9,2.5,'#314c61')));
 }
 function belt(x,y,w,n=4,height=70){
  return g(x,y,ground(w/2,height,w*.64,20)+repeat(n,i=>g(12+(w-42)*i/(n-1),0,
   block(13,12,8,height-27,5,'blue')+block(0,15,9,height-23,6,'steel')+feet(-1,height-11)+l('M2 16v'+(height-24),'#e6f5ff',2)+block(0,height-19,14,6,9,'steel')))+
   block(0,0,w,17,26,'blue')+p(`M0 0l26-18h${w}l-26 18z`,'#172b40')+repeat(Math.floor(w/11),i=>l(`M${i*11} 0l26-18`,'#46637c',2.4))+l(`M26-18h${w}`,'#bdd3df',3)+
   block(0,0,w,5,3,'steel')+r(0,10,w,6,frame)+r(0,7,w,1.4,running?'#1ce3c3':'#7891b2')+repeat(Math.floor(w/24),i=>e(10+i*24,12,1.4,1.4,'#3a586f'))+
   repeat(2,i=>g(i*(w-20)+10,9,e(0,0,10,10,'#25405c')+e(0,0,7,7,metal)+e(0,0,4,4,'#32516b')+l('M-3 0H3M0 -3v6','#b5ccdb',1.5,'data-fx="wheel"'))));
 }
 const BG=grad('night',['142b45','10273e','0c1c30'],true)+grad('shadow',['020c18/0.94','020e1d/0.55','03101d/0'],false,true)+grad('pool',['128c9d/0.17','0f7e8d/0'],false,true)+grad('led',[signal.slice(1)+'/0.56',signal.slice(1)+'/0'],false,true);
 const defs=BG+grad('alloy',['637f96','c6d7e2','fcffff','e1eced','b4c9d5','8ca7bc','6a869e','a6bccb'])+grad('panel',['f7feff','d9e7ef','b0c5d6'],true)+grad('frame',['bacfe0','98b2c6','516e8a'],true)+grad('graphite',['213e5b','0b1e36'],true)+grad('board',['507695','2c4c6a'],true)+grad('aqua',['28cabe','149a9d','0b737e'],true)+grad('enamel',['096d79','19a5ac','51ded1','19b5b0','0d8892','07586d'])+grad('porcelain',['7993ab','e8f7fa','ffffff','e2f3f8','afc8d9','6d91a3'])+grad('paper',['f7cb8b','db9959'],true)+grad('gold',['ffcc4e','fc9a21','e47314'],true)+grad('glass',['d3fbff/0.46','85deed/0.25','45acc8/0.12'],true)+grad('beam',[signal.slice(1)+'/0.04',signal.slice(1)+'/0.36'],true)+
 `<pattern id="mesh" width="48" height="32" patternUnits="userSpaceOnUse" patternTransform="skewX(-40)"><path d="M0 32V0h48" stroke="#7fa5bd" stroke-width=".8" fill="none" opacity=".42"/></pattern>
 <pattern id="dots" width="34" height="34" patternUnits="userSpaceOnUse"><circle r=".85" cx="1" cy="1" fill="#83a8c9" opacity=".19"/></pattern>
 <clipPath id="bottles"><rect x="285" y="84" width="506" height="100"/></clipPath><clipPath id="parcels"><rect x="756" y="105" width="182" height="90"/></clipPath>
 <g id="pack">${box(-18,-31,36,30,10)}</g><g id="jar">${can(0,0)}</g><g id="blank">${can(0,0,false)}</g>`;
 const bg=r(0,0,1160,280,u('night'))+r(0,0,1160,280,u('dots'))+e(510,173,635,195,u('pool'))+r(0,151,1160,138,u('mesh'),0,'opacity=".46"')+l('M0 151H1160','#88b6c8',1,'opacity=".09"')+
 repeat(3,i=>e([155,535,982][i],229,[270,337,260][i],60,u('pool')))+
 l('M6 265H1090l65-73M25 241l73-75h1070','#9ac3d8',1,'opacity=".28" stroke-dasharray="8 7"')+repeat(10,i=>l(`M${20+i*118} 265h16`,'#58c6d2',1.8,'opacity=".56"'));

 function mixer(x,y,w=114){
  return g(x,y,ground(1,169,101,23)+repeat(2,i=>g(i?41:-49,0,block(0,98,10,66,6,'steel')+feet(1,160)))+
   p('M-56 96L-17 136H17L56 96Z',metal)+cylinder(0,0,114,99)+
   cylinder(0,0,116,6,teal,'#9ce0e5')+cylinder(0,83,116,8,metal,'#7894a7')+
   p('M-53 -3C-42-30 42-30 53-3Q0 11-53-3Z',metal)+
   g(-1,-22,cylinder(0,0,20,8)+cylinder(0,-18,30,20,teal,'#8be8de')+repeat(8,i=>r(-13+3.6*i,-13,1.25,13,'#15495e',.4,'opacity=".6"'))+cylinder(0,-21,31,4,metal,'#e4fafb',3))+
   r(-38,29,7,52,'#385670',2)+r(-37,30,5,50,'#192f42',1)+r(-36,41,3,37,signal,1)+repeat(8,i=>r(-28,34+i*6,i%2?3:6,1,'#58768b'))+
   r(-15,36,38,29,'#38526a',3)+r(-13,38,34,25,'#17324a',2)+txt(4,49,'SL',10,'#fff','text-anchor="middle"')+r(-7,54,22,2,signal,1)+
   g(40,40,e(0,0,10,10,'#476680')+e(0,0,8,8,'#e8f8fc')+l('M-5 0a5 5 0 0 1 10 0','#7698a7',1.5)+l('M0 1l4-5','#008274',1.8,'data-fx="needle"')+e(0,1,1.7,1.7,'#264057'))+
   tube('M-43-3v-16q0-6 -7-6h-17q-7 0 -7 9v140q0 11 12 11h14',7)+cylinder(-74,25,12,6)+cylinder(-74,92,12,6)+
   cylinder(0,132,28,13,dark,'#70869c')+tube('M0 146v6q0 5 9 5h75',9)+g(32,156,r(-2,-11,4,12,'#526f83')+r(-10,-14,20,5,'#ff9638',1)));
 }
 function cabinet(x,y,w=64,h=78){
  return g(x,y,feet(3,h-3)+feet(w-14,h-3)+block(0,0,w,h,12,'white')+block(-2,-3,w+4,6,13,'steel')+
  r(6,9,w-12,h-16,'#7490a6',2)+r(7,10,w-14,h-18,face,2)+vent(14,h-27,w-28,4)+r(w-18,17,5,12,'#304a5f',1)+e(15,19,3,3,'#718ba0')+r(13,25,13,2,'#75a0b8',.8));
 }
 function feeder(){
  return ground(176,238,159,27)+tube('M207 64V30Q207 21 221 21H411Q424 21 424 35V61',9)+
   tube('M259 134V55Q259 42 273 42H370V75',7)+
   tube('M177 96V44Q177 36 187 36H214V53',7)+repeat(3,i=>r(274+51*i,15,6,12,metal,1))+
   g(230,78,cylinder(0,-11,77,89)+cylinder(0,-14,80,7,metal,'#cddfea')+p('M-38 82l25 37h22l29-37Q0 97-38 82Z',metal)+
    cylinder(0,64,78,6,teal,'#47bbb5')+cylinder(0,116,20,10)+tube('M0 127v13h58')+cylinder(0,-24,30,11,metal)+r(-6,17,16,28,'#456382',1)+r(-4,19,12,24,'#17384b')+r(-2,24,8,17,signal,1))+
   mixer(122,68)+g(191,151,cabinet(0,0,60,70)+display(9,11,42,25)+lamp(16,41,signal,2.3)+lamp(25,41,'#fa6647',2.3)+beacon(45,-21))+
   tube('M205 222H273V115Q273 104 282 104H317',7);
 }
 function fillerBack(){
  return ground(405,237,160,26)+block(313,85,186,125,24,'blue')+
   r(327,95,164,86,'#12334a')+block(330,102,140,7,3,'steel')+
   repeat(4,i=>tube(`M${355+37*i} 80v20q0 12 -8 12h-5v24`,4))+
   g(410,50,p('M-55 0l31 35h48L55 0Z',metal)+cylinder(0,-17,110,18,metal,'#b3cfde',10)+cylinder(0,-18,112,5,teal,'#6e9cb3',10)+cylinder(0,-26,44,6,metal,'#eaf9ff',5))+
   block(292,74,203,21,29,'white')+r(292,85,203,10,teal)+r(298,77,187,2,'#f2f9ff')+
   repeat(4,i=>g(337+36*i,87,cylinder(0,6,10,19,metal,'#728a9c',2)+r(-2,15,4,11,metal)))+
   g(0,0,block(321,109,139,8,6,'steel')+repeat(4,i=>g(337+36*i,109,cylinder(0,3,14,11,teal,edge,2)+cylinder(0,13,8,9)+r(-1.7,22,3.4,8,'#d6f8ff')+r(-1,28,2,14,'#f2d595',1,'data-fx="pour"'))),'data-fx="head"')+
   beacon(481,53);
 }
 function fillerFront(){
  return cabinet(297,180,62,51)+cabinet(360,180,65,51)+cabinet(425,180,67,51)+r(299,95,188,86,u('glass'))+
  p('M305 164L355 96H382L322 176H305ZM399 176L459 96H468L408 176Z','#ddfaff','opacity=".16"')+
  block(292,93,10,87,6,'white')+block(480,94,15,89,7,'white')+block(292,179,203,9,2,'steel')+
  r(303,98,175,2,'#d6fdff')+r(389,95,3,83,'#91afbd')+r(380,137,5,20,'#4b6a80',1)+r(396,137,5,20,'#4b6a80',1)+
  g(474,116,block(-3,-3,43,45,5,'steel')+display(0,0,36,27)+lamp(7,34,signal,2.8)+e(26,34,5,5,'#f9cf42')+e(26,34,3.5,3.5,'#e95142'));
 }
 function packer(){
  return cabinet(703,179,86,52)+block(702,78,86,110,26,'white')+block(701,77,88,14,26,'teal')+
   block(715,55,44,18,16,'steel')+vent(720,59,33,3)+
   g(711,99,display(0,0,40,25)+e(54,10,6,6,'#344d5f')+lamp(54,10,signal,3.6)+r(0,33,68,42,'#678096',3)+r(1,34,66,40,'#182f45',2)+
    repeat(4,i=>r(7+i*15,42,9,21,metal,2))+r(4,35,61,35,u('glass'))+
    r(4,35,60,1.8,signal,1,'data-fx="scan"'))+beacon(775,52)+vent(761,115,14,3);
 }
 function joint(x,y,size){
  return g(x,y,e(2,1,size+2,size+1,'#16354d')+e(0,0,size,size,gold)+e(0,0,size*.7,size*.7,'#2e475d')+e(0,0,size*.44,size*.44,metal)+e(-.5,0,2.5,2.5,'#334c61')+repeat(6,i=>e(Math.cos(i*1.047)*size*.83,Math.sin(i*1.047)*size*.83,1,1,'#874113')));
 }
 function armSegment(len,thick){
  return g(0,0,r(3,-thick/2+3,len,thick,'#713b19',4)+r(0,-thick/2,len,thick,gold,4)+r(9,-thick/2+1,len-16,2,'#ffdd89',1)+r(17,-thick*.18,len-27,thick*.37,'#d47516',3)+r(21,-thick*.17,len*.39,thick*.32,'#364754',2)+repeat(4,i=>r(24+i*5,-thick*.15,2,thick*.28,'#a1b4b3'))+l(`M9 -10Q${len*.5} ${-thick*1.25} ${len-9} -6`,'#142c3e',4));
 }
 function robot(){
  return ground(996,228,85,24)+block(949,215,84,13,22,'blue')+block(957,194,66,21,20,'orange')+cylinder(1000,176,65,21,dark,'#d0dfe2')+cylinder(1000,158,54,16,gold,'#ffc755')+
   g(1000,149,armSegment(109,29),'data-fx="armA"')+joint(1000,149,21)+
   g(0,0,armSegment(104,23)+joint(0,0,18),'data-fx="armB"')+
   g(0,0,r(-7,6,14,16,metal,1)+r(-21,17,42,6,frame,1)+r(-17,23,7,6,dark)+r(10,23,7,6,dark)+joint(0,0,13)+use('pack',-4,60,'data-fx="clawbox"'),'data-fx="claw"');
 }
 function movingLine(empty=idle){
  return feeder()+fillerBack()+belt(271,179,640,7,61)+
   (empty?'':`<g clip-path="url(#bottles)">${repeat(15,i=>g(270+i*36,169,use(i<6?'blank':'jar',0,0),'data-fx="can" data-i="'+i+'"'))}</g>`)+
   l('M505 159H694M505 172H694','#97c3cc',2.6)+
   repeat(3,i=>g(538+i*72,0,r(0,156,4,34,metal)+r(-2,155,8,4,frame)))+
   (empty?'':`<g clip-path="url(#parcels)"><g data-fx="feedcase">${use('pack',0,169)+use('pack',-64,169)+use('pack',-128,169)}</g></g>`)+
   packer()+fillerFront()+(empty?'':pallet(955,236,2,2))+g(94,0,robot())+
   g(0,0,use('pack',0,0),'data-fx="dropcase"');
 }

 function rack(x,y,n=2,levels=2,wide=122){
  return g(x,y,ground(n*wide/2,9,n*wide*.64,25)+
  repeat(levels,j=>g(0,-j*95,repeat(n,i=>g(i*wide,0,block(19,-79,wide-9,77,13,'blue')+pallet(13,-13,Math.floor((wide-23)/39),2)))+block(0,-8,n*wide+8,9,21,'orange')+repeat(n,i=>r(i*wide+36,-7,25,6,'#ffecca',1)+r(i*wide+40,-5,17,2,'#725141'))))+
  repeat(n+1,i=>block(i*wide, -levels*95,8,levels*95+5,11,'steel')+repeat(levels*5,j=>r(i*wide+2,-j*18-7,3,6,'#435f73',1)))+block(0,-levels*95-6,n*wide+9,7,13,'steel'));
 }
 function lift(x,y,load=true){
  const wheel=()=>e(0,0,22,22,'#0a1929')+e(0,0,16,16,'#344866')+e(0,0,11,11,metal)+e(0,0,6,6,'#30465a')+repeat(4,i=>e(8*Math.cos(i*1.57),8*Math.sin(i*1.57),1.45,1.45,'#102639'));
  return g(x,y,ground(109,3,161,22)+block(28,-129,90,80,16,'blue')+
    r(36,-122,71,67,'#567993',2)+p('M32-121H87L46-56H32Z',u('glass'))+l('M101-59l-10-23 13-6m-19 1l14-7','#1c344d',4)+
    p('M64-54V-75H52L46-98H37V-69L44-54Z',dark)+block(15,-139,101,9,20,'orange')+beacon(45,-158)+
    block(0,-68,130,48,20,'orange')+block(7,-84,47,15,12,'orange')+r(0,-35,130,11,dark,2)+vent(10,-60,19,4)+
    g(30,-20,wheel(),'data-fx="rolling"')+g(110,-20,wheel(),'data-fx="rolling"')+
    r(60,-58,35,17,'#394e60',3)+txt(67,-46,'SL',11)+
    block(134,-160,12,148,5,'steel')+block(155,-168,8,147,5,'steel')+
    g(0,0,block(129,-45,32,23,4,'blue')+block(137,-22,119,6,5,'steel')+(load?pallet(163,-32,2,2):''),'data-fx="fork"'));
 }
 function gate(x,y,span=178){
  return g(x,y,ground(span/2,6,span,18)+block(0,-158,span,12,20,'steel')+
   block(0,-151,14,148,17,'steel')+block(span-14,-151,14,148,17,'steel')+block(-5,-163,span+10,20,20,'white')+r(4,-158,span-8,10,'#153149',1)+
   repeat(9,i=>r(22+i*(span-42)/8,-155,7,4,signal,1))+beacon(span-14,-188)+
   p(`M32-142H${span-32}L${span-16} -17H16Z`,u('beam'),'opacity=".63"')+r(12,-129,span-24,3,signal,1,'data-fx="reader"')+
   display(-9,-103,37,27)+block(-2,-12,20,12,12,'blue')+block(span-16,-12,20,12,12,'blue'));
 }
 function terminal(x,y,type){
  return g(x,y,ground(42,6,92,14)+cabinet(0,-68,98,63)+block(40,-110,16,37,9,'steel')+block(-2,-136,101,56,9,'blue')+
   r(2,-132,93,48,'#0a263c',1)+e(27,-108,16,16,signal,'opacity=".16"')+
   (type==='ok'?l('M18-108l6 6 13-14',signal,3):type==='hold'?l('M27-116v10M27-101v1',signal,3.7):l('M27-117v10l6 1M23-113h8',signal,2.5))+
   repeat(4,i=>r(51,-121+i*7,34-i*4,3,i===0?signal:'#67869d',1.5))+beacon(85,-160)+block(14,-75,62,4,8,'black'));
 }
 function warehouse(){
  const checked=release||mode==='finished';
  const zone=mode==='hold'?'HOLD':mode==='rejected'?'REJECTED':mode==='released'?'RELEASED':mode==='ready'?'QA PASSED':'QUARANTINE';
  return rack(43,236,2,2,118)+rack(866,236,2,2,119)+
   g(63,11,block(0,0,197,24,9,'blue')+r(12,6,3,12,signal,1)+txt(24,17,zone,13,'#e7f7ff','letter-spacing="1.8"')+lamp(181,12))+
   belt(328,192,370,4,47)+
   g(0,0,pallet(0,170,2,2),'data-fx="inspection"')+gate(411,237,202)+terminal(713,236,checked?'ok':hold?'hold':'wait')+
   (mode==='released'?g(0,0,lift(687,264,true),'data-fx="carry"'):'');
 }
 function staging(){
   return rack(44,236,2,2,118)+g(0,0,lift(350,241),'data-fx="drive"')+
   pallet(673,234,2,2)+pallet(771,235,2,3)+g(857,0,cylinder(44,149,57,79,metal)+cylinder(44,152,59,12,teal)+cylinder(44,207,59,9,teal))+
   terminal(988,237,mode==='cancelled'?'hold':'wait')+g(348,32,block(0,0,216,25,7,'blue')+lamp(17,12,signal,4)+txt(30,17,mode==='cancelled'?'BOOKING CANCELLED':'MATERIAL STAGING',13,top,'letter-spacing="1.3"'));
 }
 function finished(){
  return g(0,0,terminal(57,237,'ok'))+pallet(225,234,3,3)+pallet(366,234,3,3)+
  belt(544,191,212,3,48)+g(0,0,pallet(550,170,2,2),'data-fx="transfer"')+
  g(0,0,lift(813,232,true),'data-fx="drive"')+
  g(544,48,block(0,0,210,27,9,'blue')+lamp(16,13)+txt(29,18,'BATCH COMPLETE',14,top,'letter-spacing="1.2"'));
 }
 function route(start){
    const tag=(x,w,s)=>g(x,8,r(0,0,w,28,'#0b1d2e',6,'stroke="#47637a"')+lamp(15,14,'#68e6cf',3)+txt(29,19,s,13,'#e4eff9','letter-spacing="1.5"'));
    const path='M170 253H990',arrows=repeat(6,i=>g(445+i*45,210,l('M0 0l13 10L0 20','#68d6cd',4),'opacity=".35"'));
    const left=(start?'<g transform="translate(40 43) scale(.84)">'+rack(0,195,2,2,123)+'</g>':belt(18,148,241,4,59)+pallet(54,124,2,2)+pallet(162,124,2,2)) +tag(40,202,start?'MATERIAL STORE':'FINISHED GOODS');
    const right=(start?'<g transform="translate(861 52) scale(.85)">'+g(0,172,cabinet(0,-75,95,64)+mixer(154,-147)+tube('M147-156v-29H279v64',9)+g(268,-101,cylinder(0,-20,80,85)+cylinder(0,-20,83,9,teal)+cylinder(0,54,83,10,teal)))+'</g>':'<g transform="translate(916 46) scale(.84)">'+rack(0,195,2,2,121)+'</g>');
    const stamp=tag(901,202,start?'PRODUCTION':'QUARANTINE');
    const dock=g(805,145,ground(46,80,93,22)+block(-16,79,130,10,17,'blue')+repeat(10,i=>p('M'+(-12+12*i)+' 87l4-6h5l-4 6Z','#f4b052')));
    return left+right+stamp+arrows+l(path,'#4c8793',1.6,'stroke-dasharray="9 7"')+dock+
      g(0,0,lift(0,248,false),'data-fx="truck"')+g(0,0,pallet(0,0,2,2),'data-fx="shipment"')+
      g(797,0,r(2,81,118,130,u('beam'),3,'opacity=".66"')+r(1,85,121,3,signal,1,'data-fx="laser"'),'data-fx="dockScan"');
 }

 const svg=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1160 280" class="line-art" role="img" aria-label="${({standby:'Production line on standby with an empty conveyor.',receive:'Reserved materials delivered to the production line.',dispatch:'Finished output transported to the quarantine bay.',running:'Tanks feed an automated filling, sealing and robotic packing line.',pending:'Reserved materials staged for production.',finished:'Finished cartons are staged for quarantine.',cancelled:'Cancelled order, equipment stopped.'})[mode]||'Batch at a quality inspection station between storage racks.'}"><defs>${defs}</defs>${bg}${mode==='receive'||mode==='dispatch'?route(mode==='receive'):running||idle?movingLine():closed?finished():qa?warehouse():staging()}</svg>`;
 return svg.replace(/id="([a-zA-Z]+)"/g,'id="'+uid+'-$1"').replace(/(url\(#|href="#)([a-zA-Z]+)/g,'$1'+uid+'-$2');
}
/* The robot solves the two-link arm for the wrist position on every frame.
   Separate clock for the intermittent indexing conveyor and filler stroke. */
function motionScene(svg,mode){
 const fx={};svg.querySelectorAll('[data-fx]').forEach(n=>(fx[n.dataset.fx]??=[]).push(n));
 const group=(id,fn)=>(fx[id]||[]).forEach(fn),set=(el,s)=>el.setAttribute('transform',s),
 move=(id,x,y)=>group(id,n=>set(n,`translate(${x} ${y})`)),rotate=(id,angle)=>group(id,n=>set(n,`rotate(${angle})`)),
 opacity=(id,val)=>group(id,n=>n.setAttribute('opacity',val));
 const smooth=v=>{v=Math.min(1,Math.max(0,v));return v*v*(3-2*v)},between=(v,a,b)=>smooth((v-a)/(b-a)),pi=Math.PI;
 return function tick(t){
  if(mode==='standby')t=.05;let u=t/5.6%1, wave=(1-Math.cos(u*2*pi))/2;
  opacity('beacon',.56+.44*Math.cos(t*3.5));
  if(mode==='running'||mode==='standby'){
   let stroke=t/1.4%1,idx=between(stroke,.48,.98),down=between(stroke,.0,.1)-between(stroke,.34,.46);
   group('can',n=>set(n,`translate(${265+(+n.dataset.i)*36+idx*36} 169)`));
   move('head',0,down*5-5);opacity('pour',mode==='running'&&down>.95?1:0);rotate('needle',Math.cos(t*3)*25);
   move('scan',0,30*idx);rotate('wheel',360*idx);
   let take=between(u,.08,.19)-between(u,.47,.57),lift=between(u,.19,.32)-between(u,.46,.58),travel=between(u,.28,.5)-between(u,.66,.93),back=between(u,.6,.72)-between(u,.88,1);
   let x=914+102*travel,y=85+24*take-36*lift-44*back+21*travel;
   y=Math.min(y,109-4*travel);
   const dx=x-1094,dy=y-149,L=109,K=104,D=Math.min(L+K-.001,Math.hypot(dx,dy));
   const a=Math.atan2(dy,dx)+Math.acos((D*D+L*L-K*K)/(2*D*L));
   const ex=1094+L*Math.cos(a),ey=149+L*Math.sin(a),b=Math.atan2(y-ey,x-ex);
   group('armA',n=>set(n,`translate(1000 149) rotate(${a*180/pi})`));
   group('armB',n=>set(n,`translate(${ex-94} ${ey}) rotate(${b*180/pi})`));
   move('claw',x-94,y);
   const carrying=u>=.19&&u<.58;
   opacity('clawbox',carrying?1:0);
   move('feedcase',u<.19?910:846+64*between(u,.27,.9),0);
   move('dropcase',1012,165);opacity('dropcase',u>=.58?1-between(u,.85,1):0);
  }else if(mode==='pending'||mode==='finished'||mode==='released'){
   let dist=wave*(mode==='pending'?71:40);
   move('drive',dist-18,0);move('carry',dist,0);move('fork',0,-15*between(wave,.81,1));move('transfer',72*wave,0);
  }
    if(fx.truck){
   const progress=Math.min(t,1),pick=between(progress,.02,.16),drive=between(progress,.18,.68),leave=between(progress,.84,1);
   const dist=455*drive-99*leave,dx=190+dist;
   const raised=27*pick-27*between(progress,.7,.83);
   move('truck',dx,0);move('shipment',353+455*drive,213-raised);move('fork',0,-raised);
   group('rolling',(wheel,i)=>set(wheel,'translate('+(i?110:30)+' -20) rotate('+(dist/22*180/pi)+')'));opacity('beacon',.68+.32*Math.cos(progress*36));
   opacity('dockScan',between(progress,.64,.71)-between(progress,.94,.99));
   move('laser',0,124*between(progress,.69,.94));
  }

  if(fx.inspection){
   let scan=between(u,.15,.38)-between(u,.59,.84);
   move('inspection',mode==='hold'||mode==='rejected'?464:372+93*scan,0);
   move('reader',0,54+47*Math.sin(t*2.3));
  }
 }
}


Object.assign(icons,Object.fromEntries(Object.entries({
 factory:'M3 21V10l6 3v-3l6 3V4h4l2 17H3ZM6 17h1m4 0h1m4 0h1',down:'m6 9 6 6 6-6',grid:'M4 4h.1M12 4h.1M20 4h.1M4 12h.1M12 12h.1M20 12h.1M4 20h.1M12 20h.1M20 20h.1',building:'M3 21h18M6 21V4a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v17M10 7h.5M14 7h.5M10 11h.5M14 11h.5M10 21v-5h3v5',bell:'M6 8a6 6 0 0 1 12 0c0 7 3 7 3 9H3c0-2 3-2 3-9M10 21h4',reset:'M3 10a9 9 0 1 1 2 8M3 4v6h6',left:'m15 6-6 6 6 6',right:'m9 6 6 6-6 6',x:'M6 6l12 12M18 6 6 18',sliders:'M3 7h5m4 0h9M3 17h10m4 0h4M8 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0m5 10a2 2 0 1 0 4 0 2 2 0 1 0-4 0',sort:'M8 4v16m-4-4 4 4 4-4m4 4V4m-4 4 4-4 4 4',search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5',cal:'M5 5h14a2 2 0 0 1 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2M7 3v4M17 3v4M3 10h18',list:'M7 4H5q-2 0-2 2v14q0 1 2 1h14q2 0 2-2V6q0-2-2-2h-2M8 3h8v4H8zM8 12h8M8 16h5',layers:'m3 7 9-4 9 4-9 4-9-4ZM3 12l9 4 9-4M3 17l9 4 9-4',waste:'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10l.3 7M14 10l-.3 7',expand:'M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5',history:'M4 11a8.5 8.5 0 1 1 2 7M4 4v7h6m2-4v5l3 2',square:'M9 3H5q-2 0-2 2v14q0 2 2 2h14q2 0 2-2V9M8 11l4 4L21 4',cubes:'M3 12h9v9H3zM12 12h9v9h-9M7.5 12V3h9v9M12 3v3m-5 6v3m10-3v3',back:'M20 12H4m6-6-6 6 6 6',hourglass:'M5 3h14m-14 18h14M7 3v4l5 5-5 5v4M17 3v4l-5 5 5 5v4',plus:'M12 5v14M5 12h14'
}).map(([k,v])=>[k,`<path d="${v}"/>`])));
for(let [a,b] of Object.entries({playcircle:'M10 8.5v7l6-3.5Z',ok:'M8 12l3 3 5-6',info:'M12 11v5M12 7.5v.1'}))icons[a]=`<circle cx="12" cy="12" r="9.3"/><path d="${b}"/>`;

root.querySelectorAll('[data-icon]').forEach(n=>n.innerHTML=icon(n.dataset.icon));
const dim=window.matchMedia('(prefers-reduced-motion:reduce)');
const os={PAUSED:'Paused',QUEUED:'Requeued',PENDING:'Queued',RUNNING:'Running',COMPLETED:'Finished',CANCELLED:'Cancelled'};
const mark=(label,tone)=>`<span class="badge ${tone}">${esc(label)}</span>`,stateMark=o=>mark(os[o.status],o.status.toLowerCase()),qaMark=b=>mark(...qStatus(b));
const dateShort=d=>!d?'—':new Intl.DateTimeFormat('en-GB',{day:'2-digit',month:'short',year:'numeric',timeZone:'Asia/Riyadh'}).format(new Date(d+'T12:00Z'));
const lineName=o=>esc(o.line);
const qaFilters=[['all','All batches'],['pending','In quarantine'],['ready','Ready to release'],['hold','Quality hold'],['released','Released'],['rejected','Rejected']];
let qModal=null, qualityPage=false;
const waiting=o=>!!o&&['PENDING','QUEUED'].includes(o.status);
const isLive=o=>!!o&&['RUNNING','PAUSED'].includes(o.status);
const latestTime=o=>o.status==='RUNNING'?Date.now():(o.stopped||o.completed||o.started);
const runMillis=o=>!o?.started?0:Math.max(0,latestTime(o)-o.started-(o.idleMs||0));
function commands(r,next){if(!(r||next)?.editable)return '';
 const held=r?.status==='PAUSED';
 if(!r)return `<div class="operate"><button class="primary" id="startOpen" data-pickmode="start">${icon('play')} ${next?.started?'Resume production':'Start production'}</button><button class="linkDetail" data-open="${next.id}">View order details ${icon('right')}</button></div>`;
 return `<div class="operate orderControls">${held?
 `<button class="primary" id="resumeOrder" data-play="main">${icon('play')} Resume production</button>`:
 `<button class="primary" id="updateOpen" data-output="${r.id}">${icon('plus')} ${r.draft?'Edit saved draft':'Update production'}</button>`}
 <div class="jobActions">${held?`<button data-open="${r.id}" data-tab="history">View history</button>`:`<button id="finishOpen" ${r.draft?'data-draft="true"':''}>${icon('ok')} Finish production</button>`}<button id="returnQueue">${icon('queue')} Return to queue</button></div></div>`
}
function rowAction(o,r){if(!o.editable)return '';
 if(o===r)return o.status==='PAUSED'?`<button class="small-action startRow" data-play="main">${icon('play')} Resume</button>`:`<button class="small-action startRow" data-output="${o.id}">${o.draft?'Edit draft':'Update'} ${icon('right')}</button>`;
 const label=r?'Switch':o.started?'Resume':'Start';
 return `<button class="small-action startRow" data-start="${o.id}" title="${r?'Return '+esc(r.customerRef)+' to the queue and ':''}${o.started?'Resume':'Start'} ${esc(o.customerRef)}">${icon(r?'arrow':'play')} ${label}</button>`
}
let returnId=null,startId=null,switchId=null;
function returnOrder(){
 const o=live();if(!o)return;
 returnId=o.id;
 $('returnInfo').innerHTML=reviewCard(o)+`<div class="notice">${esc(o.customerRef)} will return to the end of the queue with <b>${nf(remaining(o))} ${outputUnit(o)}</b> remaining. ${o.draft?'Your draft will stay with this order. ':''}Existing batches and material balances stay with this run. The line will be available for another order.</div>`;
 $('returnDialog').showModal()
}
function openStart(){
 const o=current(),prior=live();
 if(!waiting(o)||o.lineId!==line)return;
 startId=o.id;switchId=prior?.id||null;
 const again=!!o.started;
 $('startProduct').innerHTML=reviewCard(o);
 text('startTitle',(again?'Resume production on ':'Start production on ')+shortLine(line)+'?');
 text('startSubtitle',idTitle(o)+' · '+o.child+' · '+o.customerRef);
 $('switchNote').hidden=!prior&&!again;
 $('switchNote').innerHTML=(prior?`<div class="notice warning"><b>Switch from ${esc(prior.customerRef)}</b><br>Its ${nf(remaining(prior))} remaining ${outputUnit(prior)} will return to the queue. ${prior.draft?'The saved draft stays with this run.':''}</div>`:'')+(again?`<div class="notice"><b>${nf(remaining(o))} ${outputUnit(o)} to produce</b> · ${nf(o.produced)} produced · ${nf(o.loss)} waste. Existing materials will carry forward.</div>`:'');
 qs('#startForm h3').textContent=again?'Issued material balances':'Reserved materials';
 qs('#startForm .dialog-body > .notice').hidden=again;
 $('startMaterials').innerHTML=again?table(['Material','Batch','Available on line','Unit'],o.materials.map(m=>[esc(m.name),esc(m.batch),nf(unreconciled(m)),esc(m.uom)])):materialTable(o);
 $('slotId').value=o.slot||'';$('startRemarks').value='';text('startError','');
 $('slotId').closest('label').hidden=Boolean(o.direct);
 $('slotId').disabled=again||Boolean(o.direct);qs('#startForm .primary').textContent=(prior?'Switch & ':'Confirm ')+(again?'resume':'start');
 $('startDialog').showModal()
}
const queueAfter=()=>qs('#afterChoice input[value="queue"]').checked;
function restoreDraft(o){
 const d=o.draft;$('batchInputs').replaceChildren();
 for(const obj of d.batches){
  addBatchRow();const row=$('batchInputs').lastElementChild;
  for(const el of row.querySelectorAll('[data-field]'))el.value=obj[el.dataset.field]
 }
 $('finishRemarks').value=d.note;
 qs('#afterChoice input[value="'+(d.park?'queue':'continue')+'"]').checked=true;
 manualUse.clear();
 for(const row of $('consumeInputs').rows){
  const m=d.manual?.[row.dataset.mid];
  if(!m)continue;
  manualUse.add(row.dataset.mid);for(const el of row.querySelectorAll('[data-field]'))el.value=m[el.dataset.field]
 }
 suggestUsage()
}
const qs=(sel,root=studioRoot)=>root.querySelector(sel);
const text=(key,value)=>$(key).textContent=value;
function table(headers,rows){return `<div class="table-wrap"><table><thead><tr>${headers.map(c=>`<th scope="col">${c}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map((c,i)=>`<td data-label="${esc(headers[i])}">${c}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`}
function materialTable(o){return table(['Material','Batch','Booked','Unit'],o.materials.map(m=>[esc(m.name),esc(m.batch),nf(m.booked),esc(m.uom)]))}
const visualData={
 standby:['Standby','Material feed','Filling','Sealing & packing','Palletizing'],
 pending:['Standby','Material store','Staging','Booked lots','Readiness'],
 running:['Running','Material feed','Filling','Sealing & packing','Palletizing'],
 finished:['Finished','Reconciled','Finished goods','Batch output','To quarantine'],
 qa:['In quarantine','Received','Inspection','Quality review','Holding area'],
 ready:['Ready to release','Received','Inspected','Checks passed','Awaiting release'],
 hold:['Quality hold','Received','Inspection','Review required','On hold'],
 released:['Released','Quality cleared','Verified','Released','Inventory'],
 rejected:['Rejected','Received','Inspected','Rejected','Segregated stock'],
 cancelled:['Stopped','Materials store','Standby','Booking released','Line idle']
};
function scene(mode,title,ref,elapsed){
 const d=visualData[mode],wide=ref==='wide';
 return `<div class="scene" id="${ref}Visual" data-mode="${mode}"><div class="sceneHead"><div><h3>${esc(title)}</h3><span class="bar"></span><span class="signal">${d[0]}</span></div><div>${elapsed?`<span class="timer" title="Elapsed production time">${icon('clock')}<span id="${wide?'wideElapsed':'elapsed'}">00:00:00</span></span>`:''}${!['standby','cancelled'].includes(mode)?`<button class="ico" id="${wide?'widePause':'motionToggle'}" data-play="${ref}" aria-label="Pause animation">${icon('pause')}</button>`:''}${wide?'':`<button class="ico" data-expand title="Expand animation" aria-label="Expand animation">${icon('expand')}</button>`}</div></div>${lineArt(mode,ref)}<div class="stageLabels">${d.slice(1).map((label,i)=>`<span><b>0${i+1}</b>${label}</span>`).join('')}</div>${wide&&touring?'<div class="timeline"></div>':''}</div>`
}
function visualMode(o,b){
 if(!b)return ({PENDING:'pending',QUEUED:'running',PAUSED:'running',RUNNING:'running',COMPLETED:'finished',CANCELLED:'cancelled'})[o.status];
 if(!b.quarantine)return b.released?'released':'rejected';
 return batchHeld(b)||b.exp<=today()?'hold':qReady(b)?'ready':'qa';
}
function historyTable(events){return events.length?events.map(h=>`<div class="event"><b>${esc(h.title)}</b><small>${dateText(h.time)+' · '+esc(h.actor||'')}</small><p>${esc(h.detail)}</p></div>`).join(''):'<div class="notice">No quality decisions have been recorded for this batch.</div>'}
function facts(a){return `<div class="info-grid">${a.map(([k,v])=>`<div class="info-pair"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join('')}</div>`}
function editMaterials(o){
 return `<details id="correction-panel"><summary>Correct usage or issue additional material</summary>${o.materials.map(m=>`<div class="usage-edit"><strong>${esc(m.name)} · ${esc(m.batch)} · ${esc(m.uom)}</strong><div class="forms-grid">${['consumed','returned','loss'].map((k,i)=>`<label>${['Consumed','Returned','Waste'][i]}<input type="number" min="0" step="any" data-correct="${k}" data-mid="${m.id}" value="${Number(m[k].toFixed(6))}"></label>`).join('')}</div><div class="flex"><input id="correct-reason-${m.id}" placeholder="Reason for correction" aria-label="Reason for correction" maxlength="2000"><button class="outline" data-correct-save="${m.id}">Save correction</button></div><div class="flex"><input type="number" min="0" step="any" id="extra-qty-${m.id}" placeholder="Extra quantity" aria-label="Extra quantity"><input id="extra-reason-${m.id}" placeholder="Reason for issue" aria-label="Reason for issue" maxlength="2000"><button class="outline" data-extra-save="${m.id}">Issue material</button></div></div>`).join('')}</details>`
}
function renderPanel(){
 const {o,b}=inspector,run=o.editable&&o.status==='RUNNING',pending=o.status==='PENDING';
 const tabs=b?[['checks','shield','Quality checks',b.qa.checks.length],['decision','square','Decisions'],['details','info','Batch details'],['history','history','History']]:
 [['output','layers','Output batches',o.batches.length],['materials','cubes','Materials',o.materials.length],['details','info','Order details'],['history','history','History']];
 if(!tabs.some(t=>t[0]===sub))sub=b?'checks':o.batches.length?'output':pending||run?'materials':'details';
 $('subnav').innerHTML=tabs.map(([k,ic,title,n])=>`<button id="tab-${k}" data-section="${k}" class="${sub===k?'on':''}" aria-pressed="${sub===k}">${icon(ic)}${title}${n!=null?`<span class="counter">${n}</span>`:''}</button>`).join('');
 let data='';
 if(sub==='output'){
 const q=o.batches.reduce((n,x)=>n+x.quarantine,0),rel=o.batches.reduce((n,x)=>n+x.released,0),rej=o.batches.reduce((n,x)=>n+x.rejected,0);
 data=!o.batches.length?'<div class="notice">No batches recorded for this order.</div>':table(['Batch number','MFG','EXP','Produced','Location','Quality status',''],o.batches.map(x=>[
 x.qty?`<button class="quiet" data-openq="${qBatchKey(o,x)}">${esc(x.batch)}</button>`:esc(x.batch),dateShort(x.mfg),dateShort(x.exp),nf(x.qty)+' '+outputUnit(o),esc(x.location),x.qty?qaMark(x):'No output',x.qty?`<button class="quiet" title="View batch in Quarantine & Quality" data-openq="${qBatchKey(o,x)}" aria-label="View quality record for ${esc(x.batch)}">${icon('right')}</button>`:''
 ]))+`<div class="sumline"><span>${icon('shield')}${nf(q)} in quarantine &nbsp;·&nbsp; ${nf(rel)} released &nbsp;·&nbsp; ${nf(rej)} rejected</span>${o.batches.some(x=>x.qty)?`<button class="quiet" data-openq="${qBatchKey(o,o.batches.find(x=>x.quarantine)||o.batches.find(x=>x.qty))}">View quality ${icon('arrow')}</button>`:''}</div>`;
 }else if(sub==='materials'){
 data=pending?materialTable(o):o.status==='CANCELLED'?'<div class="notice">This booking was cancelled. Reserved materials were released.</div>':table(['Material / lot','Booked','Issued','Consumed','Returned','Waste','Open'],o.materials.map(m=>[esc(m.name)+`<small>${esc(m.batch)} · ${esc(m.uom)}</small>`,...[m.booked,m.issued,m.consumed,m.returned,m.loss,unreconciled(m)].map(nf)]))+(run?editMaterials(o):'');
 }else if(sub==='history')data=historyTable(b?b.qa.events:o.history);
 else if(sub==='details'){
 data=facts([['Production order','PRD-'+o.id],['Production line',o.line],...(o.direct?[['Source','Direct Production']]:[['Customer',o.customer],['Customer PO',o.customerRef],['Sales order',o.child]]),...(o.direct?[['Recipe',esc(o.child)]]:[['Delivery due',dateShort(o.due)]]),...(b?[['Batch',b.batch],['Storage location',b.location],['MFG',dateShort(b.mfg)],['EXP',dateShort(b.exp)],['Quarantine started',dateText(b.qa.since)],['Estimated release',b.qa.estimate?dateShort(b.qa.estimate):'—']]:[...(o.direct?[]:[['Planned slot',o.slot||'—']]),['Started',dateText(o.started)],['Finished',dateText(o.completed)],['Unit',o.unit]])]);
 if(pending&&o.editable)data+=`<details class="dangerzone"><summary>Cancel booking</summary><div class="usage-edit"><div class="flex"><input id="cancelReason" aria-label="Reason for cancellation" maxlength="2000" placeholder="Reason for cancellation"><button class="danger" id="cancelOrder">Cancel and release materials</button></div><span id="cancelError" class="error"></span></div></details>`;
 }else if(sub==='checks'){
 data=inspectionRows(b);
 }else if(sub==='decision'){
 data=`<div class="notice ${b.quarantine&&!qReady(b)?'warning':''}">${b.quarantine?esc(qBlock(b).join(' · ')||'All inspections passed. Confirm the release quantity.'):'No stock remains in quarantine.'}</div>`+
 (b.quarantine?`<div class="form-actions"><button class="danger" data-qdecision="reject">Reject quantity</button>${canReviewRelease(b)?'<button class="primary" data-qdecision="release">Release to inventory</button>':''}</div>`:'')+
 (b.qa.decisions.length?`<div style="margin-top:14px">${table(['Recorded','Released','Rejected','Remaining','Remarks'],b.qa.decisions.map(d=>[dateText(d.time),nf(d.release),nf(d.reject),nf(d.remaining),esc(d.remarks)]))}</div>`:'');
 }
 $('dataBody').innerHTML=data;
 if(b){
   if(!b.permissions.release||!b.quarantine)root.querySelectorAll('[data-qdecision]').forEach(n=>n.remove());
   if(!b.permissions.inspect||!b.quarantine)root.querySelectorAll('[data-qtest],[data-qaction]').forEach(n=>n.remove());
   if(sub==='details')for(const doc of b.qa.documents||[]){const a=document.createElement('a');a.href=doc.url;a.textContent=doc.name;a.className='quiet';$('dataBody').append(a)}
 }
 guard();
}


function notify(t) {
    clearTimeout(toastTimer);
    const parent=qs('dialog[open]:last-of-type')||qs('dialog[open]')||root;
    parent.append($('toast'));
    $('toast').innerHTML = icon('check') + `<span>${esc(t)}</span><button aria-label="Dismiss" id="toastClose">×</button>`;
    $('toast').hidden = false;
    $('toastClose').onclick = () => $('toast').hidden = true;
    toastTimer = setTimeout(() => $('toast').hidden = true, 3250)
}


/* The line is the primary workspace. Queue, production and quality records use committed workspace data. */
let line=1, panel='queue', sub='', qKey='', inspector=null,model=null,recordTick=null,transit=null, pickMode='add',picked=new Set(),query='',lookupDraft='',sortNew=false,filterStatus='',page=1,pageSize=10;
const tone=s=>s==='RUNNING'?'running':s==='PENDING'?'pending':s==='COMPLETED'?'completed':'cancelled';
Object.assign(icons,{
 queue:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 9h.2M7 15h.2M11 9h6m-6 6h6"/>',
 timer:'<circle cx="12" cy="14" r="8"/><path d="M10 2h4m-2 4V2m0 12 3-3m3-3 2-2"/>',
 arrowup:'<path d="M6 18 18 6M6 6h12v12"/>',
 log:'<path d="M8 4h12v16H8a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3Zm0 0v16m4-11h4m-4 5h4"/>',
 pulse:'<path d="M2 12h5l3-8 4 16 3-8h5"/>',truck:'<path d="M3 17V6h12v11H9m6-8h4l3 4v4h-2m-5 0h1"/><circle cx="6" cy="17" r="2.5"/><circle cx="18" cy="17" r="2.5"/>',
 pauseRing:'<circle cx="12" cy="12" r="9"/><path d="M10 9v6m4-6v6"/>',
 tray:'<path d="M3 13 6 5h12l3 8v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zm0 0h5l1.5 3h5l1.5-3h5"/>'
});
function packshot(o){
 const c=/Junior|Energy/.test(o.item)?'sun':/Plus|Low|Gluten/.test(o.item)?'lilac':/Infant|Nutrition/.test(o.item)?'blue':'jade';
 return `<span aria-hidden="true" class="pack ${c}"><i><b></b><em>SIERRA</em><s></s></i></span>`
}
const outputUnit=o=>o?.direct?esc(o.unit||'pcs'):'pcs';
const idTitle=o=>o.id?'PRD-'+o.id:'Opening stock';
function reviewCard(o){
 return `<div class="reviewCard">${packshot(o)}<div><b>${esc(o.item)}</b><small>${esc(o.line)} · ${o.direct?'Direct Production':'Due '+dateShort(o.due)}</small></div><strong>${nf(o.qty)} <em>${outputUnit(o)}</em></strong></div>`
}
function machinePanel(o,next){
 const paused=o?.status==='PAUSED',running=!!o,mode=running?'running':'standby',v=visualData[mode],f=running?percent(o):0;
 model={o:o||{item:lineTitle(line),line:lineTitle(line),id:'—'},mode,title:lineTitle(line),elapsed:running};
 const kpi=(l,n,cls='')=>`<div class="reading ${cls}"><span>${l}</span><b>${nf(n)}<small>${outputUnit(o)}</small></b></div>`;
 const stats=running?`<div class="meters">
    ${kpi('Planned',o.qty)}${kpi('Produced',o.produced,'made')}${kpi('Waste',o.loss,'scrap')}${kpi('Remaining',remaining(o))}
    <div class="readProgress" title="Produced plus waste divided by planned quantity"><div><span>Order progress</span><b>${Number(f.toFixed(1))}%</b></div><div class="rail"><i style="width:${o.produced*100/o.qty}%"></i><i style="width:${o.loss*100/o.qty}%"></i></div></div>
   </div>`:`<div class="standbyStrip"><div class="idleicon">${icon('pauseRing')}</div><div><b>Ready for production</b><p>${next?'Choose an order from the queue to start this line.':'Add an approved order to prepare this line.'}</p></div><div class="waiting"><b>${state.queueCount}</b> queued</div></div>`;
 $('machinery').className=mode+(paused?' paused':'');
 $('machinery').innerHTML=`<div class="screenHead"><h2>${esc(lineTitle(line))}</h2><span class="statusLamp">${paused?'Paused':running?'Running':'Standby'}</span><div>
    ${running?`<span class="runtime" title="Elapsed time">${icon('timer')}<span>Run time</span><b id="elapsed"></b></span><button class="ico" id="motionToggle" data-play="main" aria-label="Pause production"></button>`:''}
    <button class="ico" id="expandLine" data-expand aria-label="Expand line" title="Expand line">${icon('expand')}</button></div></div>
   <div id="mainPicture">${lineArt(mode,'floor')}</div><div class="stations">${v.slice(1).map((name,i)=>`<span><i>${pad(i+1)}</i>${name}</span>`).join('')}</div>${stats}`;
 mainTick=motionScene(qs('#mainPicture svg'),mode);mainTick(mainTime);syncMotion();updateElapsed()
}
function controlPanel(r,next){
 const o=r||next;
 const row=(k,v)=>`<div><span>${k}</span><b>${v}</b></div>`;
 $('control').innerHTML=o?`<div class="cardLabel"><span class="eyebrow">${r?(r.status==='PAUSED'?'Paused order':'Current order'):'Next in queue'}</span><button class="quiet" data-open="${o.id}">${idTitle(o)} ${icon('arrowup')}</button></div>
  <div class="bigProduct">${packshot(o)}<div><h2>${esc(o.item)}</h2><small>${!r&&o.started?nf(remaining(o))+' '+outputUnit(o)+' remaining':nf(o.qty)+' '+outputUnit(o)+''}${o.customer?' · '+esc(o.customer):''}</small></div></div>
  <div class="jobFacts">${row(o.direct?'Recipe':'Sales order',esc(o.child))}${row(o.direct?'Source':'Customer PO',esc(o.customerRef))}${o.direct?'':row('Delivery due',dateShort(o.due))}${row('Materials',`<button class="quiet" data-open="${o.id}" data-tab="materials">${icon('ok')} ${o.started?'Issued':'Reserved'} ${icon('right')}</button>`)}</div>
  ${commands(r,next)}`:
  `<div class="cardLabel"><span class="eyebrow">Next in queue</span></div><div class="noOrder"><span>${icon('tray')}</span><h2>No orders queued</h2><p>Choose a sales order or Direct Production to reserve materials for ${esc(shortLine(line))}.</p></div><div class="operate"><button class="primary" data-pickmode="add">${icon('plus')} Add to production</button></div>`;
}
function resetPanel(key='queue'){panel=key;query=lookupDraft='';page=1;sortNew=false;filterStatus=''}
function renderBench(){
 const tabs=[['queue','queue','Order queue',state.queueCount],['batches','layers','Batches',state.batchCount],['materials','cubes','Materials'],['history','history','Run history']];
 $('sections').innerHTML=tabs.map(([k,ic,l,n])=>`<button id="view-${k}" aria-pressed="${k===panel}" data-panel="${k}">${icon(ic)}${l}${n!=null?`<span class="counter">${n}</span>`:''}</button>`).join('');
 $('benchActions').innerHTML=`<label class="find">${icon('search')}<input type="search" id="lookup" value="${esc(lookupDraft)}" placeholder="${panel==='queue'?'Search PO or product':panel==='batches'?'Search batches':panel==='materials'?'Search materials':'Search history'} · Press Enter" aria-label="Search current section"></label>
  <button class="ico outline" id="reverse" title="Reverse display order" aria-label="Reverse display order" aria-pressed="${sortNew}">${icon('sort')}</button>`;
 $('lookup').oninput=e=>{lookupDraft=e.target.value};
 window.ApexEnter.bind($('lookup'),()=>{
   query=$('lookup').value.trim();page=1;
   if(panel==='materials')renderRows();else refresh();
 });
 renderRows();
}
function renderRows(){
 let r=live(),next=queue()[0],o=r||next,headers,rows,empty;
 const product=o=>`<button class="prodLink" data-open="${o.id}">${packshot(o)}<span>${esc(o.item)}<small>${idTitle(o)}</small></span></button>`;
 const arrow=(data,label='Details')=>`<button class="quiet edge" ${data}>${label} ${icon('right')}</button>`;
 $('records').classList.toggle('lineQueue',panel==='queue');
 if(panel==='queue'){
  headers=['Product / order','Customer PO / source','Due date','Planned','Produced','Remaining','Status',''];
  const list=state.rows.map(x=>getOrder(x.id));
  rows=list.map(x=>[product(x),`<b class="po">${esc(x.customerRef)}</b><small>${esc(x.child)}</small>`,dateShort(x.due),nf(x.qty),`<span>${nf(x.produced)}${x.loss?`<small>${nf(x.loss)} waste</small>`:''}</span>`,`<span><b>${nf(remaining(x))}</b> ${outputUnit(x)}</span>`,stateMark(x)+(x.draft?'<small class="savedTag">Draft saved</small>':''),rowAction(x,r)]);
  empty=`<b>No orders waiting on ${esc(shortLine(line))}</b>`
 }else if(panel==='batches'){
  headers=['Batch number','Product / order','Customer PO / source','Manufactured','Produced','Location','Quality status',''];
  rows=batchRows().map(({o,b,key})=>[`<button class="quiet" data-openq="${key}">${esc(b.batch)}</button>`,product(o),esc(o.customerRef),dateShort(b.mfg),`<b>${nf(b.qty)}</b> ${outputUnit(o)}`,esc(b.location),qaMark(b),arrow(`data-openq="${key}"`,'Inspect')]);
  empty='No output batches on this line.'
 }else if(panel==='materials'){
  headers=['Material / lot','Production order','Reserved','Issued','Consumed','Unreconciled',''];
  rows=(o?[o]:[]).flatMap(o=>o.materials.map(m=>[esc(m.name)+`<small>${esc(m.batch)}</small>`,idTitle(o),...[m.booked,m.issued,m.consumed,unreconciled(m)].map(n=>nf(n)+' '+esc(m.uom)),arrow(`data-open="${o.id}" data-tab="materials"`,r?'Manage':'Details')]));
  empty='No materials assigned to this line.'
 }else{
  headers=['Product / order','Status','Started','Finished','Produced','Waste',''];
  rows=state.rows.map(x=>getOrder(x.id)).map(x=>[product(x),stateMark(x),dateText(x.started),dateText(x.completed),nf(x.produced)+' '+outputUnit(x),nf(x.loss)+' '+outputUnit(x),arrow(`data-open="${x.id}" data-tab="history"`,'History')]);empty='No runs recorded on this line.'
 }
 const needle=query.trim().toLowerCase();
 if(needle&&panel==='materials')rows=rows.filter(row=>row.join(' ').replace(/<[^>]*>/g,' ').toLowerCase().includes(needle));
 if(sortNew&&panel==='materials')rows.reverse();
 const total=panel==='materials'?rows.length:state.pager.total,pages=panel==='materials'?Math.max(1,Math.ceil(total/pageSize)):Math.max(1,state.pager.pages);page=Math.min(pages,page);
 $('records').innerHTML=rows.length?table(headers,panel==='materials'?rows.slice((page-1)*pageSize,page*pageSize):rows)+(pages>1?`<div class="pager"><span>${total} records</span><div class="flex"><button class="ico" data-page="-1" ${page===1?'disabled':''}>${icon('left')}</button>${page} / ${pages}<button class="ico" data-page="1" ${page===pages?'disabled':''}>${icon('right')}</button></div></div>`:''):`<div class="none">${icon('tray')}${needle?'No matching records.':empty}</div>`
}


function closeWork(){
 for(const id of ['picker','production-preview'])if($(id).open)$(id).close();
 inspector=null;recordTick=null
}
function openPicker(mode,choose=null){pickRows.clear();pickPage=1;
 if(mode==='start'&&live())return;
 pickMode=mode;picked=new Set(choose?[choose]:[]);
 const add=mode==='add';
 text('pickLine',lineTitle(line)+'   /   '+(add?'Sales orders':'Queued orders'));
 text('pickTitle',add?'Add to production':'Start production');
 text('pickHint',add?'Select one or more POs to add to this line. Adding POs leaves any running or paused order unchanged.':'Select a production order to start or resume. Each order retains its previous batches and remaining quantity.');
 pickVersion++;candidates=[];pickQuery=$('pickQuery').value='';
 $('choices').replaceChildren();$('pickSubmit').disabled=true;text('pickTotal','Press Enter to search');
 $('picker').showModal();$('picker').scrollTop=0;$('pickQuery').focus()
}
function paintChoices(){
 const add=pickMode==='add',q=pickQuery.toLowerCase().trim();
 const rows=eligible();
 $('choices').innerHTML=rows.map(o=>`<label class="pickRow"><input type="${add?'checkbox':'radio'}" name="order-selection" value="${o.id}" ${picked.has(o.id)?'checked':''}>${packshot(o)}<span><b>${esc(o.item)}</b><small>${add?esc(o.child):idTitle(o)} &nbsp;·&nbsp; ${esc(o.customerRef)}</small></span><span><b>${nf(remaining(o))} ${outputUnit(o)}${o.started?' left':''}</b><small>${o.direct?esc(o.child):'Due '+dateShort(o.due)}</small></span></label>`).join('')||`<div class="none">${icon('tray')}${q?'No matching orders.':add?'All sample orders have been assigned.':'This queue is empty.'}</div>`;
 updateChoice()
}
function updateChoice(){
 const n=picked.size,add=pickMode==='add';
 text('pickTotal',n?`${n} selected · ${nf([...picked].reduce((t,k)=>t+remaining(pickRows.get(k)),0))} ${!add&&pickRows.get([...picked][0])?.direct?pickRows.get([...picked][0]).unit:'pcs'}`:`${eligible().length} available`);
 $('pickSubmit').disabled=!n;
 $('pickSubmit').innerHTML=add?icon('plus')+' Add to '+esc(shortLine(line)):icon('play')+' Review'
}
function revealBatch(){
 const b=qs('#batchMenu .chosen');if(!b)return;
 const menu=$('batchMenu');const rect=b.getBoundingClientRect(),bounds=menu.getBoundingClientRect();
 if(rect.bottom>bounds.bottom||rect.top<bounds.top)menu.scrollTop+=rect.top-bounds.top;
 if(rect.left<bounds.left||rect.right>bounds.right)menu.scrollLeft+=rect.left-bounds.left
}
function openQualityAction(){
 const el=$('qDialog');el.hidden=false;$('recordDetail').classList.add('editing');
 el.scrollIntoView({block:'nearest'});qs('input:not([disabled]),select,textarea',el)?.focus({preventScroll:true})
}
function closeQualityAction(){
 $('qDialog').hidden=true;$('recordDetail').classList.remove('editing');qModal=null;
 $('qDialogBody').replaceChildren()
}
function showRecord(){
 drawRecord();if(!$('production-preview').open)$('production-preview').showModal();
 $('production-preview').scrollTop=0;
 qs('#batchMenu .chosen')?.scrollIntoView({block:'nearest',inline:'nearest'})
}
function filterBatches(){
 const items=qAll();
 $('batchMenu').innerHTML=items.map(({o,b,key})=>`<button class="batchChoice ${key===qKey?'chosen':''}" data-bkey="${key}"><b>${esc(b.batch)}</b><small>${esc(o.item)}</small><span>${esc(o.customerRef)} · ${lineName(o)}</span><span>${nf(b.quarantine)} in quarantine · ${nf(b.qty)} total</span>${qaMark(b)}</button>`).join('')||'<div class="none">No matching batches.</div>';
 $('batchMenu').insertAdjacentHTML('beforeend',pager(state.pager,'qpage'));return items
}
function drawRecord(){
 const {o,b}=inspector,qa=!!b;
 $('production-preview').classList.toggle('quality',qa);$('batchSide').hidden=!qa;
 text('recordScope',qa?'Sierra Life  /  All lines':o.line+'  /  '+idTitle(o));
 text('recordTitle',qa?'Quarantine & quality':o.item);
 if(qa)filterBatches();
 const mode=visualMode(o,b),context=qa?`<div class="batchHeading"><div><h3>${esc(b.batch)}</h3><small>${esc(o.item)} · <b>${esc(o.customerRef)}</b> · ${idTitle(o)} · ${esc(b.location)}</small></div>${qaMark(b)}</div>`:`<div class="batchHeading"><b>${nf(o.qty)} ${outputUnit(o)} · ${esc(o.customerRef)} · ${esc(o.child)}${o.direct?'':' · Due '+dateShort(o.due)}</b>${stateMark(o)}</div>`;
 const count=(name,n)=>`<div><small>${name}</small><b>${nf(n)}</b></div>`;
 $('contextHero').innerHTML=context+`<div class="miniScene">${lineArt(mode,'record')}</div><div class="recordStats">${qa?count('Produced',b.qty)+count('Quarantine',b.quarantine)+count('Released',b.released)+count('Rejected',b.rejected):count('Planned',o.qty)+count('Produced',o.produced)+count('Waste',o.loss)+count('Remaining',o.status==='CANCELLED'?0:remaining(o))}${!qa&&o.editable&&waiting(o)&&!live()?`<button class="primary" data-start="${o.id}">${icon('play')} ${o.started?'Resume':'Start'}</button>`:qa&&b.permissions.release&&canReviewRelease(b)?`<button class="primary" data-qdecision="release">Release to inventory</button>`:''}</div>`;
 recordTick=motionScene(qs('#contextHero .line-art'),mode);recordTick(!qa&&o.frameTime!=null?o.frameTime:.35);
 renderPanel()
}
function annotateFields(){for(const el of root.querySelectorAll('#finishDialog table')){let headers=[...el.tHead.rows[0].cells];for(const row of el.tBodies[0].rows)[...row.cells].forEach((td,i)=>td.dataset.label=headers[i].textContent)}}
function suggestUsage(e){
 let o=getOrder(finishOrder);if(!o)return;
 const target=e?.target;
 if(target?.closest('#consumeInputs'))manualUse.add(target.closest('tr').dataset.mid);
 const b=[...$('batchInputs').rows].map(getFields),q=b.reduce((t,x)=>t+Math.max(0,Number(x.qty)||0),0),l=b.reduce((t,x)=>t+Math.max(0,Number(x.loss)||0),0);
 for(const r of $('consumeInputs').rows){
  if(manualUse.has(r.dataset.mid))continue;
  const m=o.materials.find(x=>x.id===r.dataset.mid),left=unreconciled(m);
  const round=n=>Number(n.toFixed(/^(pcs|piece)$/i.test(m.uom)?0:9)),used=round(Math.min(left,left*q/remaining(o)));
  r.querySelector('[data-field=consumed]').value=used;
  r.querySelector('[data-field=loss]').value=round(Math.min(Math.max(0,left-used),left*l/remaining(o)));
  r.querySelector('[data-field=returned]').value=0
 }
 updateFinish()
}
function completionReview(o,b,q,l,full){
 const title=full?'Finish production?':'Record partial output?',dest=b.filter(x=>x.qty);
 $('review').innerHTML=`<div class="dialog-header"><div><p class="eyebrow">${esc(o.line)} / ${idTitle(o)} / ${esc(o.customerRef)}</p><h2 id="reviewTitle">${title}</h2></div><button class="ico" data-dismiss aria-label="Back to edit">${icon('x')}</button></div>
  <div class="dialog-body"><div class="routeHeading">${icon('factory')} ${esc(shortLine(line))} ${icon('arrow')} ${icon(q?'shield':'waste')} ${q?'Quarantine':'Waste only'}</div>
  <h3>${esc(o.item)}</h3>${q?table(['Batch','Quantity','Quarantine location'],dest.map(x=>[esc(x.batch),nf(x.qty)+' '+outputUnit(o),esc(x.location)])):''}
  <div class="modal-summary"><div><small>To quarantine</small><strong>${nf(q)} ${outputUnit(o)}</strong></div><div><small>Waste</small><strong>${nf(l)} ${outputUnit(o)}</strong></div><div><small>Remaining</small><strong>${nf(remaining(o)-q-l)} ${outputUnit(o)}</strong></div></div>
  <div class="notice">${full?'This will complete the order and return the line to standby.':queueAfter()?'The remaining quantity will return to the queue and free this line.':'This order will continue running.'} ${q?'The new output stays in quarantine until Quality releases it.':'No output will move to quarantine.'}</div></div>
  <div class="dialog-foot"><button data-dismiss>Edit quantities</button><button class="primary" id="postOutput">${icon(q?'truck':'ok')}${q?(full?'Finish & send to quarantine':queueAfter()?'Send & requeue balance':'Send to quarantine'):'Confirm waste'}</button></div>`;
 $('review').showModal()
}
function journey(mode,o,batches,full){
 const start=mode==='receive',q=batches.reduce((n,b)=>n+b.qty,0);
 const labels=start?['Materials reserved','Issuing to line','Production started']:['Output recorded','In transit','In quarantine'];
 $('transport').innerHTML=`<div class="moveHead"><div><p class="eyebrow">${esc(o.customerRef)} &nbsp; / &nbsp; ${idTitle(o)} &nbsp; / &nbsp; ${esc(o.item)}</p><h2 id="moveTitle">${start?'Starting '+shortLine(line):'Delivering to quarantine'}</h2></div><button id="skip" class="quiet">Skip animation ${icon('right')}</button></div>
  <div class="routeScene">${lineArt(mode,'route')}</div><div class="track"><div class="routeRail"><i id="tripProgress"></i></div>${labels.map((l,i)=>`<span id="milestone${i}"><i>${icon(['box','truck',start?'factory':'shield'][i])}</i>${l}</span>`).join('')}</div>
  <div class="moveFoot" id="tripCaption" aria-live="polite">${start?nf(o.qty)+' '+outputUnit(o)+' · '+o.materials.length+' material lots':nf(q)+' '+outputUnit(o)+' · '+batches.map(b=>esc(b.location)).join(' / ')}</div>`;
 $('transport').showModal();transit={o,start,batches,q,full,t:performance.now(),tick:motionScene(qs('#transport svg.line-art'),mode)};
 moveJourney(transit.t);if(dim.matches)finishJourney();
}
function moveJourney(now){
 if(!transit)return;
 const p=Math.min(1,Math.max(0,(now-transit.t)/(transit.start?3100:3650)));
 transit.tick(p);$('tripProgress').style.width=Math.min(100,p*110)+'%';
 for(let i=0;i<3;i++)$('milestone'+i).classList.toggle('reached',p>=[0,.27,.86][i]);
 if(p>=1)finishJourney()
}
function finishJourney(){
 if(!transit)return;
 const {o,start,batches,q,full,tick}=transit;transit=null;tick(1);
 if(start){$('transport').close();mainTime=.02;notify(shortLine(line)+' is running · '+idTitle(o)+' started.');return}
 text('moveTitle','Delivered to quarantine');$('skip').hidden=true;
 $('tripProgress').style.width='100%';for(let i=0;i<3;i++)$('milestone'+i).classList.add('reached');
 $('tripCaption').innerHTML=`<div><b>${nf(q)} ${outputUnit(o)} · ${batches.map(x=>esc(x.location)).join(' / ')}</b><small>${full?'Order finished. '+shortLine(line)+' is on standby.':o.status==='QUEUED'?nf(remaining(o))+' '+outputUnit(o)+' returned to the queue.':nf(remaining(o))+' '+outputUnit(o)+' remaining. '+shortLine(line)+' is still running.'}</small></div>
 <div class="flex"><button class="outline" data-dismiss>Back to line</button><button class="primary" id="toQuality" data-openq="${qBatchKey(o,batches[0])}">Open quarantine ${icon('right')}</button></div>`;
 $('toQuality').focus({preventScroll:true})
}


function nextBatchCode(o){
 const names=new Set([...o.batches.map(b=>b.batch),...Array.from($('batchInputs').rows,row=>getFields(row).batch)].map(s=>s.trim().toUpperCase()));
 let i=(o.batchPagination?.total||o.batches.length)+1;
 while(names.has('SL-'+o.id+'-'+pad(i)))i++;
 return 'SL-'+o.id+'-'+pad(i)
}
function addBatchRow() {
    let id = ++serial;
    let row = document.createElement('tr');
    row.dataset.bid = id;
    row.innerHTML = `<td><input class="batch" data-field="batch" maxlength="128" required aria-label="Batch number"></td><td><input type="date" data-field="mfg" max="${today()}" required aria-label="Manufacturing date"></td><td><input type="date" data-field="exp" required aria-label="Expiry date"></td><td><input type="number" data-field="qty" min="0" step="1" value="0" required aria-label="Produced quantity"></td><td><input type="number" data-field="loss" min="0" step="1" value="0" required aria-label="Rejected quantity"></td><td><input class="location" data-field="location" readonly maxlength="32" required aria-label="Location reference"></td><td><button type="button" class="small-action danger" data-remove-batch="${id}" aria-label="Remove batch">×</button></td>`;
    $('batchInputs').append(row)
}

function openFinish(fill=false) {
    let o = current();
    if(!o||o.status!=='RUNNING'||o!==live())return;
    text('finishTitle',o.draft?'Edit production draft':fill?'Finish production':'Update production');
    qs('#afterChoice input[value="continue"]').checked=true;
    finishOrder = o.id;
    $('finishSubtitle').textContent = `${o.customerRef} · PRD-${o.id} · ${o.item} · ${o.line}`;
    $('fRemaining').textContent = nf(remaining(o));
    $('batchInputs').innerHTML = '';
    addBatchRow();
    $('consumeInputs').innerHTML = o.materials.map(m => `<tr data-mid="${m.id}"><td>${esc(m.name)}<small>${esc(m.batch)}</small></td><td>${nf(unreconciled(m))} ${esc(m.uom)}</td><td><select aria-label="Input unit for ${esc(m.name)}"><option>${esc(m.uom)}</option></select></td>${['consumed','returned','loss'].map(k=>`<td><input type="number" min="0" step="any" required value="0" data-field="${k}" aria-label="${k} ${esc(m.name)}"></td>`).join('')}</tr>`).join('');
    $('finishRemarks').value = '';
    $('finishError').textContent = '';
    updateFinish();
    initBatch();
    if(o.draft)restoreDraft(o);
    else if(!fill){qs('#batchInputs [data-field=qty]').value='';suggestUsage()}
    $('finishDialog').showModal();$('finishDialog').scrollTop=0
}
const getFields = row => Object.fromEntries([...row.querySelectorAll('[data-field]')].map(i => [i.dataset.field, i.value]));

function updateFinish() { annotateFields();
    text('finishError','');
    const rows=$('batchInputs').rows;
    for(const b of $('batchInputs').querySelectorAll('[data-remove-batch]'))b.disabled=rows.length<2;
    $('addBatch').disabled=rows.length>=50;

    let o = orders.find(x => x.id === finishOrder);
    if (!o) return;
    let b = [...$('batchInputs').rows].map(getFields);
    let q = b.reduce((n, x) => n + Math.max(0, Number(x.qty) || 0), 0),
        l = b.reduce((n, x) => n + Math.max(0, Number(x.loss) || 0), 0),
        left = remaining(o) - q - l;
    $('fProduced').textContent = nf(q);
    $('fWaste').textContent = nf(l);
    $('fAfter').textContent = nf(left);
    $('fAfter').style.color = left < 0 ? '#bc3f58' : left === 0 ? '#008c72' : '';
    $('finishNote').classList.toggle('warning', left < 0);
    $('afterChoice').hidden=left<=0;
    text('reviewFinish',left===0?'Review completion →':'Review output →');
    $('finishNote').textContent=left<0?'Output and waste exceed the production order balance.':left===0?'The entire quantity is accounted for. Confirm material use to finish this order.':(q?'Only '+nf(q)+' finished '+(o.direct?o.unit:'pcs')+' will enter quarantine for '+o.customerRef+'. ':'Enter the quantity produced in this update. ')+(queueAfter()?nf(left)+' '+(o.direct?o.unit:'pcs')+' will return to the queue.':'This order will keep running.');
}
$('finishForm').addEventListener('input', suggestUsage);
$('addBatch').onclick = () => {
    if ($('batchInputs').rows.length < 50) {
      const o=orders.find(x=>x.id===finishOrder);addBatchRow();
      const row=$('batchInputs').rows[$('batchInputs').rows.length-1];
      const defaults={mfg:today(),exp:datePlus(365),location:'FG-QUARANTINE',batch:nextBatchCode(o)};
      for(const el of row.querySelectorAll('input'))if(defaults[el.dataset.field])el.value=defaults[el.dataset.field];
      row.querySelector('input').focus()
    }
    updateFinish()
};
$('batchInputs').addEventListener('click', e => {
    let b = e.target.closest('[data-remove-batch]');
    if (b && $('batchInputs').rows.length > 1) {
        b.closest('tr').remove();
        suggestUsage()
    }
});
function initBatch() {
    let o = orders.find(x => x.id === finishOrder);
    $('batchInputs').innerHTML = '';
    addBatchRow();
    let row = $('batchInputs').rows[0],
        vals = {
            batch: nextBatchCode(o),
            mfg: today(),
            exp: datePlus(365),
            qty: remaining(o),
            loss: 0,
            location: 'FG-QUARANTINE'
        };
    row.querySelectorAll('[data-field]').forEach(x => x.value = vals[x.dataset.field]);
    [...$('consumeInputs').rows].forEach(r => {
        let m = o.materials.find(x => x.id === r.dataset.mid);
        r.querySelector('[data-field=consumed]').value = unreconciled(m);
        r.querySelector('[data-field=returned]').value = 0;
        r.querySelector('[data-field=loss]').value = 0
    });
    manualUse.clear();updateFinish()
};
$('sampleFill').onclick=()=>{
 const rows=Array.from($('batchInputs').rows),last=rows.at(-1),left=remaining(getOrder(finishOrder));
 const prior=rows.reduce((total,row)=>{const x=getFields(row);return total+(Number(x.loss)||0)+(row===last?0:(Number(x.qty)||0))},0);
 if(prior>left){text('finishError','Review earlier quantities before filling the last batch.');return}
 qs('[data-field=qty]',last).value=left-prior;
 suggestUsage()
};
$('finishForm').addEventListener('submit',e=>reviewOutput(e,false));
async function reviewOutput(e,confirmed){
    e.preventDefault();
    let o = orders.find(x => x.id === finishOrder),
        fail = m => {if($('review').open)$('review').close();text('finishError',m)};text('finishError','');
    if (!o || o.status !== 'RUNNING'||o!==live()||!$('finishDialog').open||(confirmed&&!$('review').open)) return fail('Order is no longer running.');
    let b = [...$('batchInputs').rows].map(getFields);
    let q = 0,
        l = 0,
        seen = new Set(o.batches.map(x => x.batch.toUpperCase()));
    for (let x of b) {
        x.qty = Number(x.qty);
        x.loss = Number(x.loss);
        if (!Number.isSafeInteger(x.qty) || !Number.isSafeInteger(x.loss) || x.qty < 0 || x.loss < 0 || x.qty + x.loss <= 0) return fail('Enter produced or rejected quantity on each output row.');
        x.batch = x.batch.trim();
        x.location = x.location.trim();
        if (!x.batch || seen.has(x.batch.toUpperCase())) return fail('Enter each batch number once.');
        seen.add(x.batch.toUpperCase());
        if (!x.mfg || !x.exp || x.mfg > today() || x.exp <= x.mfg || !x.location) return fail('Review MFG, EXP and location references.');
        q += x.qty;
        l += x.loss
    }
    if (q + l > remaining(o)) return fail('Output and waste exceed the production order balance.');
    let full = q + l === remaining(o),
        reason = $('finishRemarks').value.trim();
    if (l && !reason) return fail('Completion remarks are required for rejected / waste output.');
    let entries = [],
        anyConsumed = false;
    for (let r of $('consumeInputs').rows) {
        let m = o.materials.find(x => x.id === r.dataset.mid),
            x = getFields(r);
        for (let k of ['consumed', 'returned', 'loss']) x[k] = Number(x[k]);
        if (Object.values(x).some(n => !Number.isFinite(n) || n < 0)) return fail('Enter valid material quantities.');
        let sum = x.consumed + x.returned + x.loss,
            left = unreconciled(m);
        if (sum > left + 1e-10 || (full && Math.abs(sum - left) > 1e-10)) return fail(`Reconcile the remaining ${nf(left)} ${esc(m.uom)} of ${m.name}.`);
        if (x.consumed > 0) anyConsumed = true;
        entries.push({
            m,
            x
        })
    }
    if (q && !anyConsumed) return fail('Record actual consumption for the produced output.');
    if(!confirmed)return completionReview(o,b,q,l,full);
    sendOrder('complete',o,{request_key:o.requestKey,remarks:reason,park:!full&&queueAfter(),
      batches:b.map(x=>({...x,mfg_date:x.mfg,exp_date:x.exp})),consumption:entries.map(({m,x})=>({...x,id:m.id}))},
      result=>{$('review').close();$('finishDialog').close();closeWork();
        if(q)journey('dispatch',o,result.batches,full);else notify('Waste recorded. No stock was transferred.')},fail)
}

for (const [a, b] of [
        ['finishClose', 'finishDialog'],
        ['finishBack', 'finishDialog'],
        ['startClose', 'startDialog'],
        ['startBack', 'startDialog']
    ]) $(a).onclick = () => $(b).close();
function qDialog(type, opts = {}) {
    let x = qFind(qKey);
    if (!x) return;
    let {
        o,
        b
    } = x;
    if (!qualityPage || !b.quarantine || !(type==='decision'?b.permissions.release:b.permissions.inspect) || (type==='decision' && opts.mode==='release' && !canReviewRelease(b)))return;
    qModal = {
        type,
        key: x.key,
        ...opts
    };
    $('qDialogSubtitle').textContent = `${b.batch} · ${o.customerRef} · PRD-${o.id} · ${o.item}`;
    $('qDialogError').textContent = '';
    let title = '',
        body = '',
        confirmText = 'Save';
    if (type === 'test') {
        let c = b.qa.checks.find(c => c.id === opts.id);
        if (!c) return;
        title = 'Inspection notes';
        body = `<div class="notice">${esc(c.name)} · ${c.status==='PENDING'?'Pending':resultText[c.status]}</div>
          <label class="modal-label">Inspection notes<textarea id="qRemarks" rows="3" maxlength="2000" required placeholder="Add your observations">${esc(c.remarks)}</textarea></label>`;
        confirmText = 'Save notes'
    } else if (type === 'add') {
        title = 'Add required check';
        body = `<label class="modal-label">Test or check<input id="qCheckName" maxlength="180" required></label><label class="modal-label">Reason<textarea id="qRemarks" required maxlength="2000" rows="2"></textarea></label>`;
        confirmText = 'Add check'
    } else if (type === 'other') {
        title = 'Quality action';
        body = `<div class="forms-grid"><label>Action<select id="qOther"><option value="investigate">Investigation</option>${b.qa.held?'<option value="clear">Clear hold</option>':'<option value="hold">Place on hold</option>'}<option value="qa_rework">Record rework</option><option value="estimate">Estimate release date</option></select></label><label>Estimated release date<input id="qEstimate" type="date" value="${esc(b.qa.estimate)}"></label></div><label class="modal-label">Reason or findings<textarea id="qRemarks" maxlength="2000" required rows="2"></textarea></label>`;
        confirmText = 'Record action'
    } else {
        const release=opts.mode==='release';
        title = release?'Release to inventory':'Reject quantity';
        const input=(id,value,label)=>`<input class="q-decision-qty" id="${id}" type="number" min="0" step="1" max="${b.quarantine}" value="${value}" required aria-label="${label}">`;
        body=`<div class="modal-summary"><div><small>Quarantine balance</small><strong>${nf(b.quarantine)}</strong></div><div><small>${release?'Previously released':'Previously rejected'}</small><strong>${nf(release?b.released:b.rejected)}</strong></div><div><small>Remaining after decision</small><strong id="qAfter"></strong></div></div>
        <div class="notice ${release?'':'warning'}">${release?'All inspections passed. Any balance stays in quarantine.':'Only the quantity entered below will be rejected. Any balance stays in quarantine.'}</div>
        <div class="q-parts">${table(['Production order','Remaining',...(release?['Release Qty']:[]),'Reject Qty'],[[`PRD-${o.id}<small>${esc(o.child)} · ${esc(o.customerRef)}</small>`,nf(b.quarantine),...(release?[input('qRelease',b.quarantine,'Release quantity')]:[]),input('qReject',release?0:b.quarantine,'Reject quantity')]])}
        <div class="form-actions">${release?'<button type="button" id="qFullRelease">Release all</button>':''}<button type="button" id="qFullReject" class="danger">Reject all</button></div></div>
        <label class="q-hold-label"><input type="checkbox" id="qVerified"> ${release?'I verified the quarantine period, inspection results and release requirements.':'I verified the batch and quantity to reject.'}</label>
        <label class="modal-label">Quality remarks<textarea id="qRemarks" required maxlength="2000" rows="2" placeholder="Record the reason for this decision"></textarea></label>`;
        confirmText=release?'Confirm quality decision':'Confirm rejection'
    }
    $('qDialogTitle').textContent = title;
    $('qDialogBody').innerHTML = body;
    $('qDialogConfirm').textContent = confirmText;
    if (type === 'decision') {
        function update() {
            let val = b.quarantine - Number($('qRelease')?.value||0) - Number($('qReject').value);
            $('qAfter').textContent = nf(val);
            $('qDialogConfirm').textContent=Number($('qRelease')?.value||0)===0?'Confirm rejection':'Confirm quality decision';
            $('qAfter').style.color = val < 0 ? '#bc3f58' : ''
        }
        $('qDialogBody').oninput = update;
        if ($('qFullRelease')) $('qFullRelease').onclick = () => {
            $('qRelease').value = b.quarantine;
            $('qReject').value = 0;
            update()
        };
        $('qFullReject').onclick = () => {
            if ($('qRelease')) $('qRelease').value = 0;
            $('qReject').value = b.quarantine;
            update()
        };
        update()
    } else $('qDialogBody').oninput = null;
    openQualityAction()
}
$('qForm').addEventListener('submit', e => {
    e.preventDefault();
    let m = qModal,
        x = m && qFind(m.key),
        fail = t => $('qDialogError').textContent = t;
    if (!qualityPage || !x || x.key!==qKey || x.b.quarantine<=0) return fail('Batch no longer available.');
    let {
        o,
        b
    } = x, qa = b.qa, remarks = $('qRemarks').value.trim();
    if (m.type!=='test'&&!remarks) return fail('Enter Quality remarks.');
    const action=m.type==='other'?$('qOther').value:m.type==='add'?'add_check':m.type;
    const check=qa.checks.find(c=>c.id===m.id);
    if(action==='decision'&&!$('qVerified').checked)return fail('Verify this quality decision.');
    const rejecting=action==='decision'&&Number($('qRelease')?.value||0)===0;
    saveQA(b,{action,remarks,check_id:m.id,result:check?.status,estimate:$('qEstimate')?.value,
      name:$('qCheckName')?.value,release:$('qRelease')?.value||'0',reject:$('qReject')?.value||'0',
      verified:!!$('qVerified')?.checked,mode:rejecting?'reject':m.mode},fail)
});

$('qDialogClose').onclick = $('qDialogBack').onclick = () => closeQualityAction();


const phases=[
 ['pending','Pending','Materials reserved','The booked lots are staged. They are issued only when the operator confirms the start.'],
 ['running','Started','Production in progress','Material feeds the filling line. Only confirmed batches count toward the order total.'],
 ['finished','Finished','Output reconciled','The operator accounts for the planned quantity, waste and issued materials. Finished batches go to quarantine.'],
 ['qa','Quarantine','Quality inspection','Each batch stays in quarantine until all inspections pass and any quality holds are cleared.'],
 ['released','Released','Released to inventory','Quality confirms the quantity to release. Any remaining balance stays in quarantine.']
];
let mainTime=.29,wideTime=.29,mainTick=null,wideTick=null,stage=0,touring=false,widePaused=false,last=0,autoAdvance=false;
animationPaused=dim.matches;
function syncMotion(){
 const paused=live()?.status==='PAUSED';
 animationPaused=dim.matches||paused;
 for(const id of ['motionToggle','widePause']){
  const btn=$(id);if(!btn)continue;
  const tour=id==='widePause'&&touring;
  const off=tour?widePaused:paused,word=off?(tour?'Play':'Resume'):'Pause';
  btn.title=word+(tour?' walkthrough':' production');
  btn.setAttribute('aria-label',btn.title);
  btn.innerHTML=icon(off?'play':'pause')+(tour?'':'<span>'+word+'</span>')
 }
 const status=qs('#wideVisual .signal');
 if(status&&!touring&&model?.elapsed)status.textContent=paused?'Paused':'Running'
}
function updateElapsed(){
 if(!model?.elapsed)return;
 const o=model.o,sec=Math.max(0,Math.floor(runMillis(o)/1000));
 const t=[Math.floor(sec/3600),Math.floor(sec/60)%60,sec%60].map(n=>String(n).padStart(2,'0')).join(':');
 if($('elapsed'))text('elapsed',t);if($('wideElapsed'))text('wideElapsed',t);
}
function drawWide(resetTime=true){
 const [mode,label,heading,copy]=phases[stage];
 const name=touring?mode:model.mode;
 $('tour').classList.toggle('zoomed',!touring);
 text('tourTitle',touring?'Production cycle':model.o.item);
 text('tourSub',touring?'Illustrated walkthrough · Read-only preview':'PRD-'+model.o.id+' · '+model.o.line);
 $('stageNav').hidden=$('tourFoot').hidden=!touring;
 if(touring){
 $('stageNav').innerHTML=phases.map(([_,l],i)=>`${i?`<span class="${i<=stage?'past':''}"></span>`:''}<button data-step="${i}" class="${i===stage?'on':i<stage?'past':''}" aria-pressed="${i===stage}"><i>${i<stage?icon('check'):i+1}</i>${l}</button>`).join('');
 text('tourHeading',heading);text('tourText',copy);
 $('tourPrev').disabled=stage===0;$('tourNext').innerHTML=stage===4?'Replay '+icon('reset'):'Next stage '+icon('right');
 }
 $('tourGraphic').innerHTML=scene(name,touring?['Material staging','Production line','Packing area','Quality station','Inventory'][stage]:model.title,'wide',!touring&&model.elapsed);
 if(resetTime)wideTime=touring?0:mainTime;
 wideTick=motionScene(qs('svg.line-art',$('tourGraphic')),name);wideTick(wideTime+.001);
 syncMotion();updateElapsed();
 if(touring){const btn=qs('#stageNav .on');$('stageNav').scrollLeft=btn.offsetLeft-$('stageNav').offsetLeft-8}
}
function openWide(isTour){
 touring=isTour;stage=0;autoAdvance=isTour;widePaused=isTour?dim.matches:animationPaused;
 $('tour').showModal();drawWide();
}
function changeStage(n){
 if(n<0||n>4)return;
 stage=n;drawWide()
}
function frame(now){
 if(document.hidden||window.ApexTabActivity?.active===false){raf=0;return}
 if(now-last>=1000/30){
  let dt=Math.min(.1,(now-last)/1000);last=now;
  if(!document.hidden){
   if($('transport').open&&transit){moveJourney(now)}
   else if(qualityPage){if(recordTick&&!dim.matches&&!qModal)recordTick(now/1000)}
   else if($('production-preview').open&&recordTick){if(!dim.matches&&inspector&&!['PAUSED','QUEUED'].includes(inspector.o.status))recordTick(now/1000)}
   else if($('tour').open&&wideTick){
    if(!widePaused){
     wideTime+=dt;wideTick(wideTime);
     if(touring){
      let length=stage===1?8:5;
      qs('.timeline',$('tourGraphic')).style.transform='scaleX('+Math.min(1,wideTime/length)+')';
      if(wideTime>=length&&autoAdvance){
       if(stage!==4)changeStage(stage+1);else{autoAdvance=false;widePaused=true;syncMotion()}
      }
     }
    }
   }else if(mainTick&&!animationPaused&&!qs('dialog[open]')&&model?.mode==='running'){
     mainTime+=dt;mainTick(mainTime);
   }
  }
 }
 raf=requestAnimationFrame(frame);
}
$('tourBtn').onclick=()=>openWide(true);
$('tourClose').onclick=()=>$('tour').close();
$('tour').onclose=()=>{if(!touring){mainTime=wideTime;mainTick?.(mainTime);syncMotion()}wideTick=null;touring=false;$('tourGraphic').replaceChildren()};
$('tour').onkeydown=e=>{if(!touring)return;if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();changeStage(stage+(e.key==='ArrowRight'?1:-1))}};
$('tourNext').onclick=()=>{if(stage===4){autoAdvance=true;widePaused=false;changeStage(0)}else changeStage(stage+1)};
$('tourPrev').onclick=()=>changeStage(stage-1);

const menuItems=[['more','moreMenu']];
function closeMenus(){for(const [trigger,menu] of menuItems){$(trigger).setAttribute('aria-expanded',false);$(menu).hidden=true}}
function popMenu(id){const name=menuItems.find(([key])=>key===id)[1],off=$(name).hidden;closeMenus();if(off){$(name).hidden=false;$(id).setAttribute('aria-expanded','true')}}
window.ApexEnter.bind($('pickQuery'),()=>{pickQuery=$('pickQuery').value.trim();pickPage=1;choices()});
$('choices').onchange=e=>{
 const id=e.target.value;
 if(pickMode==='start')picked.clear();
 if(e.target.checked)picked.add(id);else picked.delete(id);
 updateChoice()
};
$('pickSubmit').onclick=useSelection;
window.ApexEnter.bind($('batchQuery'),filterQuality);
window.ApexEnter.bind($('batchFilter'),filterQuality);
$('production-preview').addEventListener('close',()=>{
 if($('production-preview').open||qualityPage)return;
 inspector=null;recordTick=null;
 $('recordDetail').hidden=false;active=live()?.id||queue()[0]?.id||0;
});
$('transport').addEventListener('cancel',e=>{if(transit){e.preventDefault();finishJourney()}});
$('quickTour').onclick=()=>openWide(true);
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'){closeMenus();if(qModal)closeQualityAction()}
});
root.addEventListener('click',e=>{
 const btn=e.target.closest('button');
 if(btn&&menuItems.some(([id])=>id===btn.id)){popMenu(btn.id);return}
 closeMenus();if(!btn||btn.disabled)return;
 const d=btn.dataset,id=btn.id;
 if(d.qpage){page=Number(d.qpage);refresh()}else if(d.pickpage){pickPage=Number(d.pickpage);choices()}else if(d.dismiss!=null)btn.closest('dialog')?.close();
 else if(d.line){line=d.line;resetPanel();refresh()}
 else if(d.view==='quality'||d.openq)goPage(d.openq);
 else if(d.view==='production'){if(qualityPage)goPage(false);else{resetPanel();render()}}
 else if(d.panel){resetPanel(d.panel);refresh()}
 else if(d.pickmode)openPicker(d.pickmode);
 else if(id==='reverse'){sortNew=!sortNew;page=1;refresh()}
 else if(d.page){page+=Number(d.page);if(panel==='materials')renderRows();else refresh()}
 else if(d.open)openRecord(d.open,d.tab||'details');
 else if(d.bkey)refresh(d.bkey);
 else if(d.section){sub=d.section;renderPanel()}
 else if(d.start){prepareStart(d.start)}
 else if(id==='returnQueue')returnOrder();
 else if(id==='finishOpen'||d.output){active=live()?.id;if(active&&(!d.output||d.output===active))openFinish(id==='finishOpen')}
 else if(id==='postOutput')reviewOutput(e,true);
 else if(id==='skip')finishJourney();
 else if(d.play){
  if(d.play==='wide'&&touring){
   if(touring&&!autoAdvance&&stage===4){autoAdvance=true;widePaused=false;changeStage(0)}
   else {widePaused=!widePaused;if(touring&&!widePaused)autoAdvance=true}
  }else toggleRun();
  syncMotion()
 }else if(d.expand!=null){openWide(false);if(!model.elapsed){text('tourTitle',lineTitle(line));text('tourSub','Standby · No active order')}}
 else if(d.step!=null){autoAdvance=true;changeStage(Number(d.step))}
 else if(d.qtest)qDialog('test',{id:d.qtest});
 else if(d.qaction)qDialog(d.qaction);
 else if(d.qdecision)qDialog('decision',{mode:d.qdecision});
 else if(id==='cancelOrder'&&current()?.status==='PENDING'){
  const o=current(),reason=$('cancelReason').value.trim();
  if(!reason){text('cancelError','Enter a reason for cancellation.');return}
sendOrder('cancel',o,{remarks:reason},()=>{closeWork();notify('Booking cancelled.')})
 }
});
dim.addEventListener?.('change',e=>{widePaused=e.matches||(!touring&&live()?.status==='PAUSED');if(e.matches&&transit)finishJourney();syncMotion()});

// Local view state is discarded on navigation. Issued lots, draft rows and clocks all come from Life.
const config=root.dataset,manualUse=new Set(),pad=n=>String(n).padStart(2,'0'),pickRows=new Map();
let state=JSON.parse($('studioData').textContent),busy=false,version=0,pickVersion=0,raf=0,pickQuery='',pickPage=1,candidates=[];
const lineTitle=i=>state.lines?.find(x=>x.id===i)?.name||'No assigned line',shortLine=lineTitle;
const getOrder=id=>orders.find(o=>o.id===id),live=()=>state.focus&&isLive(state.focus)?state.focus:null;
const queue=()=>[state.focus,state.next].filter(waiting),batchRows=()=>qAll(),qBatchKey=(o,b)=>b.id;
const key=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
const eligible=()=>candidates;
function pager(p,k){
 if(!p||p.pages<2)return '';
 return '<div class="pager"><button data-'+k+'="'+(p.page-1)+'" '+(p.page===1?'disabled':'')+'>'+icon('left')+'</button>'+p.page+' / '+p.pages+'<button data-'+k+'="'+(p.page+1)+'" '+(p.page>=p.pages?'disabled':'')+'>'+icon('right')+'</button></div>'
}
function formatOrder(o){
 if(!o)return;
 for(const k of ['started','completed','stopped'])if(typeof o[k]==='string')o[k]=Date.parse(o[k]);
 for(const m of o.materials||[])for(const k of ['booked','issued','consumed','returned','loss'])m[k]=Number(m[k]||0);
 for(const b of o.batches||[])b.qa.checks??=[];
 return o
}
function qAll(){
 const rows=state.rows.slice(),d=state.detail;
 if(d&&!rows.some(b=>b.id===d.id))rows.unshift(d);
 return rows.map(row=>{
  const b=row.id===d?.id?d:row;
  return {key:b.id,b,o:{...b,id:b.productionId,qty:b.qty,due:null,batches:[b],history:b.qa.events||[],materials:[]}}
 })
}
function guard(){
 if(!state.quality)root.querySelectorAll('[data-openq],[data-view=quality]').forEach(b=>{if(b.hasAttribute('data-openq'))b.disabled=true;else b.hidden=true});
 if(!qualityPage){
  const direct=$('directProduction');
  if(direct){
    direct.hidden=!state.directAllowed;
    const target=new URL(direct.href,location.href);target.searchParams.set('line_id',state.line);
    direct.href=target.href;
  }
  root.querySelectorAll('[data-pickmode=add]').forEach(b=>b.hidden=!state.editable);
  root.querySelectorAll('#motionToggle').forEach(b=>b.hidden=!live()?.editable)
 }
}
function render(){
 if(qualityPage){
  const b=state.detail;
  $('qaKpi').innerHTML='<b>'+state.count+'</b> batches · <b>'+nf(state.total)+'</b> pcs in quarantine';
  if(b?.id!==qKey)sub='checks';
  qKey=b?.id||'';inspector=qFind(qKey);$('recordDetail').hidden=!b;
  $('returnProduction').hidden=!state.production;
  if(!b){filterBatches();recordTick=null;return}
  drawRecord();revealBatch();
  const url=new URL(location.href);url.searchParams.set('batch_id',qKey);history.replaceState(history.state,'',url);
  return
 }
 line=state.line;
 const records=panel==='batches'?[]:state.rows;
 orders=Array.from(new Map([...records,state.next,state.selected,state.focus].filter(Boolean).map(o=>[o.id,formatOrder(o)])).values());
 $('lines').innerHTML=state.lines.map(l=>'<button id="line-'+l.id+'" data-line="'+l.id+'" aria-pressed="'+(l.id===line)+'" class="'+(l.counts[2]?'held':l.counts[1]?'busy':'')+'" title="'+l.counts[0]+' queued"><i></i>'+esc(l.name)+'</button>').join('');
 text('navQCount',state.count);
 const run=live(),next=queue()[0];
 if(model?.o?.id!==run?.id)mainTime=run?runMillis(run)/1000:.29;
 active=run?.id||next?.id;
 machinePanel(run,next);controlPanel(run,next);renderBench();guard()
}
async function requestJSON(url,body){
 const options={cache:'no-store',headers:{Accept:'application/json'}};
 if(body){options.method='POST';options.headers['Content-Type']='application/json';options.headers['X-CSRFToken']=config.token;options.body=JSON.stringify(body)}
 const r=await fetch(url,options),data=await r.json().catch(()=>null);
 if(!r.ok||!data||data.ok===false)throw Error(data?.message||data?.error||'Review your access and refresh the current record.');
 return data
}
function read(mode,params){return requestJSON(config.post+'/'+mode+'?'+new URLSearchParams(params))}
function filterQuality(){
 if(qModal)return;
 query=$('batchQuery').value.trim();filterStatus=$('batchFilter').value;page=1;refresh()
}
async function refresh(batchId){
 const stamp=++version,params={page,panel,q:query,reverse:sortNew?'1':'0'};
 if(qualityPage){params.filter=filterStatus||'all';if(batchId)params.batch_id=batchId}
 else params.line_id=line;
 try{
  const data=await read(state.mode,params);
  if(stamp!==version)return;
  const focus=document.activeElement===$('lookup');
  state=data;render();
  if(focus){$('lookup').focus();$('lookup').setSelectionRange(lookupDraft.length,lookupDraft.length)}
 }catch(e){if(stamp===version)notify(e.message)}
}
function goPage(id){
 const url=new URL(id===false?config.floor:config.quality,location.href);
 if(id&&id!==false)url.searchParams.set('batch_id',id);
 if(id===false&&state.detail?.lineId)url.searchParams.set('line_id',state.detail.lineId);
 location.assign(url)
}
async function perform(url,body,ok,fail=notify){
 if(busy)return;
 busy=true;version++;root.setAttribute('aria-busy','true');
 try{
  const saved=await requestJSON(url,body);
  await ok(saved)
 }catch(e){fail(e.message)}
 finally{busy=false;root.removeAttribute('aria-busy')}
}
function sendOrder(action,o,data={},after=()=>{},fail=notify){
 if(!o?.editable)return;
 return perform(config.post,{action,id:o.id,revision:o.revision,...data},async saved=>{
   if(action!=='pause'&&action!=='resume')resetPanel();
   await refresh();after(saved);
   if($('tour').open&&!touring){widePaused=live()?.status==='PAUSED'||dim.matches;syncMotion()}
 },fail)
}
function toggleRun(){const o=live();if(o)sendOrder(o.status==='PAUSED'?'resume':'pause',o)}
$('returnYes').onclick=()=>{if(live()?.id===returnId)sendOrder('return',live(),{},()=>$('returnDialog').close())};
async function orderDetail(id){
 const o=formatOrder(await read('order',{id}));
 orders=orders.filter(x=>x.id!==id);orders.push(o);
 if(state.focus?.id===id)state.focus=o;
 active=id;return o
}
async function prepareStart(id){try{await orderDetail(id);openStart()}catch(e){notify(e.message)}}
async function openRecord(id,tab='details'){
 try{inspector={o:await orderDetail(id),b:null};sub=tab;showRecord()}catch(e){notify(e.message)}
}
$('startForm').onsubmit=e=>{
 e.preventDefault();const o=getOrder(startId);
 sendOrder('start',o,{outgoing:switchId,outgoing_revision:live()?.revision,slot_id:$('slotId').value,remarks:$('startRemarks').value},()=>{
  $('startDialog').close();closeWork();
  if(!o.started)journey('receive',o,[],false);else notify('Production resumed.')
 },msg=>text('startError',msg))
};
$('saveDraft').onclick=()=>{
 const manual={};for(const r of $('consumeInputs').rows)if(manualUse.has(r.dataset.mid))manual[r.dataset.mid]=getFields(r);
 sendOrder('draft',live(),{draft:{batches:[...$('batchInputs').rows].map(getFields),manual,note:$('finishRemarks').value,park:queueAfter()}},
  ()=>{$('finishDialog').close();notify('Draft saved. No output posted.')},m=>text('finishError',m))
};
async function choices(){
 const stamp=++pickVersion;$('pickSubmit').disabled=true;
 try{
  const result=await read(pickMode==='add'?'eligible':'waiting',{line_id:line,q:pickQuery,page:pickPage});
  if(stamp!==pickVersion)return;
  candidates=result.rows.map(o=>({produced:0,loss:0,...o}));
  candidates.forEach(o=>pickRows.set(o.id,o));paintChoices();
  $('choices').insertAdjacentHTML('beforeend',pager(result.pager,'pickpage'));
  if(pickMode==='add')for(const row of root.querySelectorAll('.pickRow')){
   const o=pickRows.get(row.querySelector('input').value);
   const detail=document.createElement('a');detail.textContent='Choose lots or partial quantity';detail.href=o.manual;row.children[2].append(detail)
  }
 }catch(e){if(stamp===pickVersion)notify(e.message)}
}
function useSelection(){
 const chosen=[...picked].map(id=>pickRows.get(id));if(!chosen.length)return;
 if(pickMode==='start')return prepareStart(chosen[0].id);
 perform(config.post,{action:'book',line_id:line,orders:chosen.map(o=>({schedule_id:o.id,bom_id:o.bom,qty:o.qty,request_key:key()}))},
 async()=>{$('picker').close();resetPanel();await refresh();notify('Orders added to the queue.')})
}
$('production-preview').addEventListener('click',e=>{
 const btn=e.target.closest('[data-correct-save],[data-extra-save]');if(!btn)return;
 const o=current(),id=btn.dataset.correctSave||btn.dataset.extraSave,correct=!!btn.dataset.correctSave;
 const data={action:correct?'correct':'extra_issue',usage_id:id,revision:o.revision,remarks:$((correct?'correct':'extra')+'-reason-'+id).value};
 if(correct)for(const k of ['consumed','returned','loss'])data[k]=qs('[data-correct="'+k+'"][data-mid="'+id+'"]').value;
 else data.qty=$('extra-qty-'+id).value;
 perform(o.actionUrl,data,async()=>{await refresh();await openRecord(o.id,'materials');notify('Materials updated.')})
});
function saveQA(b,fields,fail){
 const decision=fields.action==='decision';
 perform(decision?config.post:config.batch,{batch_id:b.id,revision:b.revision,request_key:b.requestKey,...fields},async()=>{
  closeQualityAction();await refresh(b.id);notify(decision?'Quality decision recorded.':'Inspection updated.')
 },fail)
}
$('dataBody').addEventListener('change',e=>{
 const el=e.target.closest('[data-inspection]'),b=inspector?.b;if(!el||!b||!b.permissions.inspect)return;
 if(busy){drawRecord();return}
 const c=b.qa.checks.find(c=>c.id===el.dataset.inspection);if(!c||c.status===el.value)return;
 root.querySelectorAll('[data-inspection]').forEach(s=>s.disabled=true);
 saveQA(b,{action:'test',check_id:c.id,result:el.value,remarks:c.remarks||''},m=>{drawRecord();notify(m)})
});
function wake(){
 if(!raf&&!document.hidden&&window.ApexTabActivity?.active!==false){last=performance.now();raf=requestAnimationFrame(frame)}
}
window.addEventListener('apex:tab-activity',wake);
document.addEventListener('visibilitychange',wake);
qualityPage=state.mode==='quality';
if(qualityPage){
 $('qualityDesk').append($('inspectShell'));$('recordDetail').append($('qDialog'));
 $('batchFilter').innerHTML=qaFilters.map(([v,n])=>'<option value="'+v+'">'+n+'</option>').join('');
 sub='checks'
}
render();
if(state.selected||(!qualityPage&&location.pathname.includes('/orders/')&&state.focus)){
 const o=state.selected||state.focus;active=o.id;inspector={o,b:null};sub='details';showRecord()
}
setInterval(()=>{if(!document.hidden&&window.ApexTabActivity?.active!==false)updateElapsed()},1000);wake();

})();
