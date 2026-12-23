{
// Data lives in data/companies.js (window.GAME_DATA) and data/logos.js (window.GAME_LOGOS),
// loaded before this file, so the data pipeline can regenerate them without touching game code.
const DATA_AS_OF = window.GAME_DATA.asOf;
const COMPILED = window.GAME_DATA.compiled;
const LOGOS = window.GAME_LOGOS || {};
const CO = window.GAME_DATA.companies.map(c=>({t:c.ticker,n:c.name,s:c.sector,cap:c.marketCapB,pe:c.pe,dy:c.dividendYield,city:c.city,st:c.state,lat:c.lat,lon:c.lon,ex:c.explainer,al:c.aliases}));
// Short sector labels fit the tiles on a phone; the end card shows the full GICS name.
const FULL = {"Tech":"Information Technology","Comm Svcs":"Communication Services","Cons Disc":"Consumer Discretionary","Cons Staples":"Consumer Staples","Finance":"Financials","Industry":"Industrials","Basic Matls":"Materials","Utility":"Utilities"};
const BY = Object.fromEntries(CO.map(c=>[c.t,c]));

// US Census regions, used for the "close" HQ rule.
const REG = {Northeast:"CT ME MA NH RI VT NJ NY PA",Midwest:"IL IN MI OH WI IA KS MN MO NE ND SD",South:"DE FL GA MD NC SC VA DC WV AL KY MS TN AR LA OK TX",West:"AZ CO ID MT NV NM UT WY AK CA HI OR WA"};
const regionOf = st => Object.keys(REG).find(k=>REG[k].split(" ").includes(st));

// Daily answer
// data/schedule.js lists one answer per day (days[0] = puzzle 1), written by the data pipeline and
// never reshuffled, so a puzzle number always means the same company. Answers come from a pool of
// the largest companies; every company can still be guessed. Day number counts local calendar days
// since launch. If the schedule is missing or runs out, fall back to a seeded shuffle of the pool.
const SCHED = window.GAME_SCHEDULE || {launch:"2026-12-21",pool:CO.map(c=>c.t),days:[]};
const LAUNCH = SCHED.launch.split("-").map((x,i)=>+x-(i===1?1:0)); // year, month (0-based), day
const POOL = SCHED.pool.filter(t=>BY[t]);
function dayNum(d=new Date()){const a=Date.UTC(d.getFullYear(),d.getMonth(),d.getDate()),b=Date.UTC(...LAUNCH);return Math.floor((a-b)/864e5)}
function rng(seed){return()=>{seed|=0;seed=seed+0x6D2B79F5|0;let t=Math.imul(seed^seed>>>15,1|seed);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}
const ORDER = (()=>{const a=POOL.slice(),r=rng(20261221);for(let i=a.length-1;i>0;i--){const j=Math.floor(r()*(i+1));[a[i],a[j]]=[a[j],a[i]]}return a})();
const dailyTicker = n => BY[SCHED.days[n]] ? SCHED.days[n] : ORDER[((n%ORDER.length)+ORDER.length)%ORDER.length];

// Comparison rules
// Each returns {k: "hit"|"near"|"miss", a: arrow}. Arrow ↑ = the answer is higher than your guess.
const ratio = (x,y)=>Math.max(x,y)/Math.min(x,y);
const dir = (g,ans)=>ans>g?"↑":"↓";
const RULES = {
  // Sector: exact or nothing (11 GICS sectors).
  s:(g,a)=>({k:g.s===a.s?"hit":"miss"}),
  // Market cap spans 40B to 4T, so compare ratios, not differences: within 10% = hit, within 2x = close.
  cap:(g,a)=>{const r=ratio(g.cap,a.cap);return r<=1.1?{k:"hit"}:{k:r<=2?"near":"miss",a:dir(g.cap,a.cap)}},
  // P/E also multiplicative: within 10% = hit, within 35% = close. Null means the company lost money.
  pe:(g,a)=>{if(g.pe==null||a.pe==null)return{k:g.pe==a.pe?"hit":"miss"};const r=ratio(g.pe,a.pe);return r<=1.1?{k:"hit"}:{k:r<=1.35?"near":"miss",a:dir(g.pe,a.pe)}},
  // Dividend yield is a small additive number (0% to 7%), so compare points: within 0.25 = hit, within 1 = close.
  dy:(g,a)=>{const d=Math.abs(g.dy-a.dy);return d<=0.25?{k:"hit"}:{k:d<=1?"near":"miss",a:dir(g.dy,a.dy)}},
  // HQ: same state = hit, same Census region = close, plus a compass arrow toward the answer.
  hq:(g,a)=>g.st===a.st?{k:"hit"}:{k:regionOf(g.st)===regionOf(a.st)?"near":"miss",a:compass(g,a)},
};
function compass(g,a){const y=a.lat-g.lat,x=(a.lon-g.lon)*Math.cos((g.lat+a.lat)/2*Math.PI/180);const deg=(Math.atan2(x,y)*180/Math.PI+360)%360;return["⬆","↗","➡","↘","⬇","↙","⬅","↖"][Math.round(deg/45)%8]}

// Formatting
const fCap = b=>b>=1000?"$"+(b/1000).toFixed(b>=10000?0:1)+"T":"$"+Math.round(b)+"B";
const fPe = p=>p==null?"loss":p.toFixed(0);
const fDy = y=>y===0?"0%":(y<0.1?y.toFixed(2):y.toFixed(1))+"%";
const esc = s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const EMO = {hit:"🟩",near:"🟨",miss:"⬜"};

// State
const MAX = 6, KEY = "mystery-ticker-v1";
let st = {mode:"daily", day:dayNum(), guesses:[], practice:null};
const answer = ()=>BY[st.mode==="daily"?dailyTicker(st.day):st.practice];
const won = ()=>st.guesses.includes(answer().t);
const over = ()=>won()||st.guesses.length>=MAX;
function save(){try{if(st.mode==="daily")localStorage.setItem(KEY,JSON.stringify({day:st.day,guesses:st.guesses}))}catch(e){}}
function loadDaily(){st.mode="daily";st.day=dayNum();st.guesses=[];try{const s=JSON.parse(localStorage.getItem(KEY)||"null");if(s&&s.day===st.day)st.guesses=s.guesses.filter(t=>BY[t])}catch(e){}}

const $ = id=>document.getElementById(id);
const q=$("q"), list=$("list"), msg=$("msg");

function cell(k,v,a){return`<div class="tile ${k}"><span class="v">${esc(v)}</span>${a?`<span class="a" aria-label="${a==="↑"?"higher":a==="↓"?"lower":"direction"}">${a}</span>`:""}</div>`}
function render(fresh){
  const ans=answer(), n=st.mode==="daily"?st.day+1:null;
  $("mode").innerHTML = st.mode==="daily"?`Puzzle ${n}<small>${new Date().toLocaleDateString(undefined,{weekday:"long",month:"long",day:"numeric"})}</small>`:`Practice<small>a random company, not today's</small>`;
  $("practice").textContent = st.mode==="daily"?"Practice round":"Another practice round";
  $("daily").hidden = st.mode==="daily";
  let h=`<div class="row head"><div>Guess</div><div>Sector</div><div>Mkt cap</div><div>P/E</div><div>Yield</div><div>HQ</div></div>`;
  st.guesses.forEach(t=>{const g=BY[t],w=t===ans.t,c=k=>RULES[k](g,ans);
    const s=c("s"),cp=c("cap"),pe=c("pe"),dy=c("dy"),hq=c("hq");
    h+=`<div class="row${w?" win":""}${fresh&&t===st.guesses[st.guesses.length-1]?" new":""}"><div class="tile co"><span class="v">${esc(g.t)}</span><small>${esc(g.n)}</small></div>${cell(s.k,g.s)}${cell(cp.k,fCap(g.cap),cp.a)}${cell(pe.k,fPe(g.pe),pe.a)}${cell(dy.k,fDy(g.dy),dy.a)}${cell(hq.k,g.st,hq.a)}</div>`});
  for(let i=st.guesses.length;i<MAX;i++)h+=`<div class="row" aria-hidden="true">${'<div class="tile"></div>'.repeat(6)}</div>`;
  $("board").innerHTML=h;
  q.disabled=over(); q.placeholder=over()?"Done for today":"Name or ticker";
  $("left").textContent = over()?" ":st.guesses.length?`${MAX-st.guesses.length} of ${MAX} guesses left.`:`${MAX} guesses. The logo gets clearer after each miss.`;
  $("end").innerHTML = over()?endCard(ans):"";
  drawLogo(ans);
  const cb=$("copy"); if(cb)cb.onclick=copyShare;
}
function shareText(){
  const ans=answer(),score=won()?st.guesses.length:"X";
  const head=st.mode==="daily"?`Mystery Ticker #${st.day+1} ${score}/${MAX}`:`Mystery Ticker practice ${score}/${MAX}`;
  return head+"\n"+st.guesses.map(t=>["s","cap","pe","dy","hq"].map(k=>EMO[RULES[k](BY[t],ans).k]).join("")).join("\n");
}
function endCard(a){
  const facts=[["Sector",FULL[a.s]||a.s],["Market cap",fCap(a.cap)],["P/E",fPe(a.pe)],["Yield",fDy(a.dy)],["HQ",`${a.city}, ${a.st}`]];
  return`<section class="end"><h2>${won()?`Solved in ${st.guesses.length}`:"Out of guesses"}: ${esc(a.n)} (${esc(a.t)})</h2>
  <dl class="facts">${facts.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
  <p>${esc(a.ex)}</p><pre>${esc(shareText())}</pre>
  <button class="pri" id="copy" type="button">Copy result</button> ${st.mode==="practice"?"":`<span style="color:var(--mute);font-size:14px">A new company tomorrow.</span>`}</section>`;
}
async function copyShare(){const t=shareText(),b=$("copy");try{await navigator.clipboard.writeText(t);b.textContent="Copied"}catch(e){const r=document.createRange();r.selectNodeContents(document.querySelector(".end pre"));getSelection().removeAllRanges();getSelection().addRange(r);b.textContent="Selected, press Ctrl+C"}}

// Logo clue
// Pixelation: draw the logo onto a tiny canvas (e.g. 4x4 cells), which averages each cell,
// then blow it back up with smoothing off so the cells stay as hard squares.
// More wrong guesses = more cells = more detail. The game end shows the real logo in brand colour.
const CELLS = [4,6,9,14,22,34];
let logoJob = 0;
function drawLogo(a){
  const wrong = st.guesses.filter(t=>t!==a.t).length, done = over(), lvl = Math.min(wrong, CELLS.length-1);
  $("clueTxt").textContent = done ? (LOGOS[a.t]?"":"No logo on file, so this was a monogram") : `Sharpness ${lvl+1} of ${CELLS.length}`;
  const L = LOGOS[a.t], col = done ? "#"+(L?L[0]:"141414") : "#0b0d14";
  const mark = L ? `<path fill="${col}" d="${L[1]}"/>` : `<text x="12" y="12.5" text-anchor="middle" dominant-baseline="central" font-family="Arial,Helvetica,sans-serif" font-weight="700" font-size="19" fill="${col}">${esc(a.n[0])}</text>`;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-3 -3 30 30" width="240" height="240">${mark}</svg>`;
  const img = new Image(), job = ++logoJob, cv = $("logo"), W = cv.width, ctx = cv.getContext("2d");
  img.onload = ()=>{ if(job!==logoJob) return; ctx.clearRect(0,0,W,W);
    if(done){ ctx.imageSmoothingEnabled = true; ctx.drawImage(img,0,0,W,W); return; }
    const n = CELLS[lvl], off = document.createElement("canvas"); off.width = off.height = n;
    const o = off.getContext("2d"); o.imageSmoothingQuality = "high"; o.drawImage(img,0,0,n,n);
    ctx.imageSmoothingEnabled = false; ctx.drawImage(off,0,0,W,W); };
  img.src = "data:image/svg+xml;charset=utf-8,"+encodeURIComponent(svg);
}

// Autocomplete
let hits=[], sel=0;
function search(v){v=v.trim().toLowerCase();if(!v)return[];
  return CO.filter(c=>!st.guesses.includes(c.t)).map(c=>{const t=c.t.toLowerCase(),n=c.n.toLowerCase();
    const sc=t===v?0:t.startsWith(v)?1:n.startsWith(v)?2:n.split(/[\s.&-]+/).some(w=>w.startsWith(v))?3:(n.includes(v)||c.al.includes(v))?4:9;return[sc,c]})
   .filter(x=>x[0]<9).sort((a,b)=>a[0]-b[0]||a[1].n.localeCompare(b[1].n)).slice(0,8).map(x=>x[1])}
function drawList(){list.innerHTML=hits.map((c,i)=>`<li role="option" id="o${i}" aria-selected="${i===sel}" data-t="${esc(c.t)}">${esc(c.n)}<span>${esc(c.t)}</span></li>`).join("");q.setAttribute("aria-expanded",hits.length>0)}
q.addEventListener("input",()=>{hits=search(q.value);sel=0;drawList();msg.textContent=""});
q.addEventListener("keydown",e=>{
  if(e.key==="ArrowDown"&&hits.length){sel=(sel+1)%hits.length;drawList();e.preventDefault()}
  else if(e.key==="ArrowUp"&&hits.length){sel=(sel-1+hits.length)%hits.length;drawList();e.preventDefault()}
  else if(e.key==="Escape"){hits=[];drawList()}
  else if(e.key==="Enter"){e.preventDefault();if(hits[sel])guess(hits[sel].t);else msg.textContent=q.value.trim()?`That one isn't in the game. Pick a name from the list; the game has the ${CO.length} companies in the S&P 500.`:""}
});
list.addEventListener("click",e=>{const li=e.target.closest("li");if(li)guess(li.dataset.t)});
document.addEventListener("click",e=>{if(!e.target.closest(".find")){hits=[];drawList()}});

function guess(t){if(over()||!BY[t]||st.guesses.includes(t))return;st.guesses.push(t);q.value="";hits=[];drawList();save();render(true);
  msg.textContent="";if(!over())q.focus()}

$("practice").onclick=()=>{let t;do t=POOL[Math.floor(Math.random()*POOL.length)];while(t===st.practice&&POOL.length>1);st={...st,mode:"practice",practice:t,guesses:[]};msg.textContent="";render();q.focus()};
$("daily").onclick=()=>{loadDaily();msg.textContent="";render()};

// Boot
$("dataDate").textContent=`Prices as of the ${DATA_AS_OF} close`;
$("foot").textContent=`${CO.length} companies. Market cap, P/E and yield use prices from the ${DATA_AS_OF} close and are not updated live. ${window.GAME_DATA.source||""} Collected ${COMPILED}. P/E uses the last 12 months of earnings; "loss" means the company lost money. Logos come from Simple Icons and belong to their companies. This is a game, not investment advice.`;
function start(d){loadDaily();if(d&&d.mode==="practice"&&BY[d.practice]){st={...st,mode:"practice",practice:d.practice,guesses:(d.guesses||[]).filter(t=>BY[t])}}render()}
window.claude?.hot?.snapshot?.(()=>({mode:st.mode,practice:st.practice,guesses:st.guesses}));
window.claude?.hot?.ready?window.claude.hot.ready(start):start(window.claude?.hot?.data??{});
window.__mt={CO,POOL,ORDER,RULES,dailyTicker,dayNum,BY};
}
