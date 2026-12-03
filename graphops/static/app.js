'use strict';
const $ = id => document.getElementById(id);
let current = null, requestBody = null;
async function api(path, body) {
  const options = {headers:{Authorization:'Bearer '+$('key').value.trim()}};
  if(body){options.method='POST';options.headers['Content-Type']='application/json';options.body=JSON.stringify(body);}
  const res=await fetch(path,options);let json=await res.json();
  if(!res.ok)throw Error(typeof json.detail==='string'?json.detail:JSON.stringify(json.detail));return json;
}
function node(tag,text,cls){const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;}
function svg(tag,attrs,text){const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(text)n.textContent=text;return n;}
function render(s){
 current=s;$('incident').value=s.incident_id;$('mode').textContent=s.mode;$('status').textContent=s.status;$('round').textContent=s.round??'—';
 const ev=[...(s.graph_evidence||[]),...(s.metric_evidence||[]),...(s.log_evidence||[])];$('count').textContent=ev.length;
 const h=s.hypothesis||{};$('candidate').textContent=h.candidate||'No validated candidate';$('summary').textContent=h.summary||'';
 $('evaluation').textContent=s.evaluation?(s.evaluation.passed?'Evidence checks passed (not proof of causation)':'Evidence checks failed: '+s.evaluation.reasons.join('; ')):'';
 $('uncertainties').textContent=(h.uncertainties||[]).join(' ');$('citations').textContent='Cited evidence: '+(h.evidence_ids||[]).join(', ');
 $('approval').hidden=!s.pending_approval?.length;$('handoff').hidden=!s.handoff&&!s.decision;$('handoff').textContent=JSON.stringify(s.handoff||s.decision||{},null,2);
 $('evidence').replaceChildren(...ev.map(e=>{const row=node('div','','evidence-row');row.append(node('strong',e.kind.toUpperCase()+' · '+e.service),node('p',e.summary),node('small',e.source+' · '+e.id));return row;}));
 const graph=$('graph');graph.replaceChildren();const paths=ev.filter(e=>e.kind==='dependency').map(e=>e.data.nodes);const names=[...new Set([s.service,...paths.flat()])].slice(0,12);const xy=Object.create(null);const cols=Math.min(4,names.length);names.forEach((n,i)=>xy[n]=[90+(i%cols)*185,48+Math.floor(i/cols)*90]);
 const defs=svg('defs',{});const marker=svg('marker',{id:'arrow',markerWidth:8,markerHeight:8,refX:7,refY:3,orient:'auto'});marker.append(svg('path',{d:'M0 0 L7 3 L0 6 Z',fill:'#7596af'}));defs.append(marker);graph.append(defs);
 const edges=new Set();paths.forEach(p=>p.slice(1).forEach((b,i)=>{const a=p[i];if(!xy[a]||!xy[b]||a===b)return;const k=a+'>'+b;if(edges.has(k))return;edges.add(k);const [x,y]=xy[a],[u,v]=xy[b];const len=Math.hypot(u-x,v-y),dx=(u-x)/len,dy=(v-y)/len;const margin=Math.min(62,Math.min(Math.abs(dx)>0?72/Math.abs(dx):Infinity,Math.abs(dy)>0?20/Math.abs(dy):Infinity));graph.append(svg('line',{x1:x+dx*margin,y1:y+dy*margin,x2:u-dx*margin,y2:v-dy*margin,stroke:'#7596af','stroke-width':1.8,'marker-end':'url(#arrow)'}));}));
 const anomalous=new Set(ev.filter(e=>e.kind==='metric'&&e.data.anomaly).map(e=>e.service));names.forEach(n=>{const [x,y]=xy[n];graph.append(svg('rect',{x:x-72,y:y-20,width:144,height:40,rx:9,fill:anomalous.has(n)?'#612a3d':'#17364a',stroke:anomalous.has(n)?'#ff8e9b':'#55dec4'}));graph.append(svg('text',{x,y:y+4,'text-anchor':'middle',fill:'#fff','font-size':11},n.length>22?n.slice(0,21)+'…':n));});
}
async function perform(fn){$('message').textContent='Processing…';const buttons=[...document.querySelectorAll('button')];buttons.forEach(b=>b.disabled=true);try{render(await fn());$('message').textContent='Investigation state loaded.';}catch(e){$('message').textContent=e.message+' — reuse incident ID to recover when applicable.';}finally{buttons.forEach(b=>b.disabled=false);}}
$('investigate').addEventListener('submit',e=>{e.preventDefault();const end=new Date();const service=$('service').value.trim(),question=$('question').value,minutes=Number($('window').value);if(!requestBody||requestBody.service!==service||requestBody.question!==question||requestBody.minutes!==minutes||current?.incident_id===requestBody.incident_id){requestBody={incident_id:crypto.randomUUID(),service,question,start:new Date(end-minutes*60000).toISOString(),end:end.toISOString(),minutes};}const {minutes:_,...body}=requestBody;$('incident').value=body.incident_id;perform(()=>api('/api/v1/investigations',body));});
$('lookup').addEventListener('submit',e=>{e.preventDefault();perform(()=>api('/api/v1/investigations/'+encodeURIComponent($('incident').value.trim())));});
for(const [id,approved] of [['approve',true],['reject',false]])$(id).addEventListener('click',()=>{const reason=$('reason').value.trim();if(!current||!reason){$('message').textContent='Enter a decision rationale.';return;}perform(()=>api('/api/v1/investigations/'+current.incident_id+'/approval',{approved,reason}));});
