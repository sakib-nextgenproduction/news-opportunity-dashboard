// In-browser brand crawler. Runs on the brand's own origin (same-origin fetches only).
// Inputs: Q (compact query string), KN (known child counts from registry, used if the index fails).
// Output: rendered as tab-separated text into the page body for collection.
const n=s=>{s=s.toLowerCase();return s.length>3&&s.endsWith('s')&&!s.endsWith('ss')?s.slice(0,-1):s};
const qs=Q.split(';').map(x=>{const[id,k,p]=x.split('|');return{id,k,p:p.split(',').map(y=>{const[a,w]=y.split(':');return{t:a.split('-').map(n),w:+w}})}});
const pool=async(a,c,f)=>{let i=0;await Promise.all(Array.from({length:c},async()=>{while(i<a.length){const j=i++;try{await f(a[j])}catch(e){}}}))};
const H=[],C=[],B=[];let ixs=0,kids=[];
try{const r=await fetch('/sitemap_index.xml',{cache:'no-store'});ixs=r.status;if(r.ok){const t=await r.text();kids=[...t.matchAll(/<loc>\s*([^<\s]+)\s*<\/loc>/g)].map(m=>m[1]).filter(u=>/\/(course|bundle_course|post)-sitemap\d*\.xml$/.test(u))}}catch(e){ixs=-1}
if(!kids.length){const mk=(f,k)=>Array.from({length:k},(_,i)=>location.origin+'/'+f+(i?i+1:'')+'.xml');kids=[...mk('course-sitemap',KN.c),...mk('post-sitemap',KN.b),...mk('bundle_course-sitemap',KN.bc||0)]}
await pool(kids,4,async u=>{let st=0,cnt=0;try{const r=await fetch(u,{cache:'no-store'});st=r.status;if(r.ok){const t=await r.text();const L=[...t.matchAll(/<url>[\s\S]*?<loc>\s*([^<\s]+)\s*<\/loc>([\s\S]*?)<\/url>/g)];cnt=L.length;const isB=/\/post-sitemap/.test(u);for(const m of L){const url=m[1].replace(/&amp;/g,'&');const lm=(m[2].match(/<lastmod>([^<]+)/)||[])[1]||'';const p=new URL(url).pathname;if(isB){if(/^\/(blogs?)?\/?$/.test(p)||/\/(category|tag|author|page)\//.test(p))continue;B.push([url,lm])}else{if(p.split('/').filter(Boolean).length<2||/\/(category|tag|author|page)\//.test(p))continue;C.push([url,lm])}}}}catch(e){st=-1}H.push([u.split('/').pop(),st,cnt])});
const toks=u=>{const seg=new URL(u).pathname.split('/').filter(Boolean).pop()||'';return new Set(seg.split('-').map(n))};
const CT=C.map(x=>[x[0],toks(x[0])]),BT=B.map(x=>[x[0],toks(x[0])]);
const R=[];
for(const q of qs){const S=(q.k==='c'?CT:BT).map(([u,t])=>{let s=0;for(const p of q.p)if(p.t.every(z=>t.has(z)))s+=p.w;return[u,s-t.size*0.05]}).filter(x=>x[1]>=(q.k==='c'?5:8)).sort((a,b)=>b[1]-a[1]).slice(0,q.k==='c'?3:2);for(const [u,s] of S)R.push([q.id,u,s.toFixed(2)])}
const V={};const uniq=[...new Set(R.map(r=>r[1]))];
const dec=s=>{const d=document.createElement('textarea');d.innerHTML=s||'';return d.value.replace(/\s+/g,' ').trim()};
await pool(uniq,6,async u=>{const o={st:0};try{const r=await fetch(u,{redirect:'follow'});o.st=r.status;o.fin=r.url===u?1:(new URL(r.url).pathname===new URL(u).pathname?1:0);const t=await r.text();o.ti=dec(((t.match(/<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']*)/i)||[])[1])||((t.match(/<title[^>]*>([^<]*)/i)||[])[1]));const cn=(t.match(/<link[^>]+rel=["']canonical["'][^>]+href=["']([^"']+)/i)||[])[1]||'';o.can=cn?(new URL(cn,u).pathname===new URL(u).pathname?1:0):2;const bc=(t.match(/<body[^>]+class=["']([^"']*)/i)||[])[1]||'';o.ty=(bc.match(/single-(course|product|post|bundle_course|page)/)||[])[1]||'?';o.ni=/<meta[^>]+name=["']robots["'][^>]+noindex/i.test(t)?1:0;o.pd=((t.match(/article:published_time["'][^>]+content=["']([^"']+)/i)||[])[1]||'').slice(0,10)}catch(e){o.st=-1}V[u]=o});
const out=['BRAND\t'+location.host+'\tindex:'+ixs+'\tcourses:'+C.length+'\tposts:'+B.length];
for(const h of H.sort())out.push('H\t'+h.join('\t'));
for(const [q,u,s] of R){const v=V[u]||{};out.push(['Q',q,u.replace(location.origin,''),s,v.st,v.fin,v.can,v.ty,v.ni,v.pd,(v.ti||'').slice(0,90)].join('\t'))}
document.body.innerHTML='';const pre=document.createElement('pre');pre.textContent=out.join('\n');document.body.appendChild(pre);document.title='crawl';out.length
