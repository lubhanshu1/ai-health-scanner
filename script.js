const API=String(document.body.dataset.apiUrl||"").replace(/\/$/,"");
let mode="simple",riskChart=null,lastResult=null,lastPayload=null,lastMode="simple",chatHistory=[],chatStorageKey=null;
const $=id=>document.getElementById(id);
const token=()=>{
 const current=sessionStorage.getItem("token");
 if(current)return current;
 const legacy=localStorage.getItem("token");
 if(legacy){sessionStorage.setItem("token",legacy);localStorage.removeItem("token");return legacy}
 return null;
};
function setToken(value){sessionStorage.setItem("token",value);localStorage.removeItem("token")}
function clearToken(){sessionStorage.removeItem("token");localStorage.removeItem("token")}

function jsonHeaders(auth=true){const h={"Content-Type":"application/json"};if(auth&&token())h.Authorization="Bearer "+token();return h}
function toast(message){const el=$("toast");el.textContent=message;el.classList.remove("hidden");el.classList.add("show");clearTimeout(window.__toast);window.__toast=setTimeout(()=>el.classList.add("hidden"),2800)}
function formatApiError(data,fallback){const d=data?.detail;if(Array.isArray(d))return d.map(x=>{const loc=Array.isArray(x?.loc)?x.loc.filter(Boolean).join(" → "):"";return loc?loc+": "+(x?.msg||"Invalid value"):(x?.msg||"Invalid value")}).join(" | ");if(typeof d==="string")return d;if(d&&typeof d==="object")return d.message||d.msg||JSON.stringify(d);return data?.message||fallback}
async function api(path,options={}){
 const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),20000);
 try{
  const {signal,...fetchOptions}=options;
  const res=await fetch(API+path,{...fetchOptions,signal:signal||controller.signal});
  let data={};try{data=await res.json()}catch{}
  const authEndpoint=path==="/login"||path==="/register";
  if(res.status===401&&!authEndpoint&&token()){clearToken();showLogin();throw Error("Session expired. Please log in again")}
  if(!res.ok)throw Error(formatApiError(data,"Request failed ("+res.status+")"));
  return data;
 }catch(e){
  if(e.name==="AbortError")throw Error("The request timed out. Please try again.");
  if(e instanceof TypeError)throw Error("Could not reach the server. Check your connection and try again.");
  throw e;
 }finally{clearTimeout(timeout)}
}

function showLogin(){$("loginPage").classList.remove("hidden");$("dashboard").classList.add("hidden")}
function showDashboard(){$("loginPage").classList.add("hidden");$("dashboard").classList.remove("hidden")}
function persistChat(){if(chatStorageKey)try{sessionStorage.setItem(chatStorageKey,JSON.stringify(chatHistory.slice(-8)))}catch{}}
function restoreChat(email){
 chatStorageKey="ai-health-chat:"+String(email||"user").toLowerCase();
 try{
  const saved=JSON.parse(sessionStorage.getItem(chatStorageKey)||"[]");
  chatHistory=Array.isArray(saved)?saved.filter(x=>x&&["user","assistant"].includes(x.role)&&typeof x.content==="string").slice(-8):[];
 }catch{chatHistory=[]}
 const box=$("chatBox");box.replaceChildren();
 if(!chatHistory.length){const welcome=document.createElement("div");welcome.className="chat-welcome";welcome.innerHTML='<div class="welcome-icon">✦</div><strong>What would you like to understand?</strong><span>I can explain your screening inputs, risk factors, and general health information.</span>';box.appendChild(welcome);return}
 chatHistory.forEach(item=>appendChat(item.role==="user"?"You":"AI",item.content));
}
function setMode(next){
 mode=next;
 const titles={simple:"Overview screening",heart:"Heart risk screening",diabetes:"Diabetes risk screening"};
 $("modeTitle").textContent=titles[next];$("chartMode").textContent=next==="simple"?"All scans":next[0].toUpperCase()+next.slice(1);
 document.querySelectorAll(".mode-btn").forEach(b=>b.classList.toggle("active",b.dataset.mode===next));
 const groups={simple:$("simpleFields"),heart:$("heartFields"),diabetes:$("diabetesFields")};
 Object.entries(groups).forEach(([name,group])=>{const active=name===next;group.classList.toggle("hidden",!active);group.querySelectorAll("input,select").forEach(i=>i.disabled=!active)});
 $("healthForm").reset();$("result").classList.add("hidden");setEngine("READY","ready");
}
function setEngine(label,state){$("engineState").textContent=label;$("engineState").className="status-badge "+(state||"ready")}
async function login(){
 const email=$("authEmail").value.trim(),password=$("authPassword").value;$("loginStatus").textContent="";
 if(!email||!password){$("loginStatus").textContent="Enter your email and password.";return}
 try{const data=await api("/login",{method:"POST",headers:jsonHeaders(false),body:JSON.stringify({email,password})});setToken(data.access_token);await boot()}catch(e){$("loginStatus").textContent=e.message}
}
async function register(){
 const email=$("authEmail").value.trim(),password=$("authPassword").value;$("loginStatus").textContent="";
 if(!email||!password){$("loginStatus").textContent="Enter an email and password first.";return}
 if(password.length<8){$("loginStatus").textContent="Password must be at least 8 characters.";return}
 try{await api("/register",{method:"POST",headers:jsonHeaders(false),body:JSON.stringify({email,password})});$("loginStatus").textContent="Account created. Click Login.";toast("Account created successfully")}catch(e){$("loginStatus").textContent=e.message}
}
async function loadProfile(){const d=await api("/profile",{headers:jsonHeaders()});$("profileBox").textContent=d.email;$("avatar").textContent=(d.email||"U")[0].toUpperCase();restoreChat(d.email)}
async function loadAnalytics(){
 const d=await api("/analytics",{headers:jsonHeaders()});
 $("totalScans").textContent=d.total_scans??0;$("lowScans").textContent=d.low??0;$("moderateScans").textContent=d.moderate??0;$("highScans").textContent=d.high??0;$("chartTotal").textContent=d.total_scans??0;
 const empty=(d.total_scans??0)===0;$("chartEmpty").classList.toggle("hidden",!empty);$("chartCenter").classList.toggle("hidden",empty);
 if(riskChart){riskChart.destroy();riskChart=null;}
 if(typeof window.Chart!=="function"){$("chartEmpty").classList.remove("hidden");$("chartEmpty").textContent="Chart library unavailable. Your screening history is still accessible.";return;}
 riskChart=new Chart($("riskChart"),{type:"doughnut",data:{labels:["Low","Moderate","High"],datasets:[{data:[d.low??0,d.moderate??0,d.high??0],backgroundColor:["#38bdf8","#fb7185","#fb923c"],borderColor:"#0b1225",borderWidth:4,hoverOffset:7}]},options:{responsive:true,maintainAspectRatio:false,cutout:"75%",plugins:{legend:{display:false},tooltip:{callbacks:{label:ctx=>" "+ctx.label+": "+ctx.raw}}}}});
}
async function loadHistory(){
 const data=await api("/history",{headers:jsonHeaders()});const box=$("history");box.replaceChildren();
 if(!data.length){const p=document.createElement("p");p.className="muted";p.textContent="No screening events yet. Your first scan will appear here.";box.appendChild(p);return}
 data.forEach(item=>{const card=document.createElement("div");card.className="history-card";const type=document.createElement("strong");type.textContent=item.type;const mid=document.createElement("div");const pill=document.createElement("span");const cls=item.risk==="Low"?"risk-low":item.risk==="High"?"risk-high":"risk-moderate";pill.className="risk-pill "+cls;pill.textContent=item.risk;const score=document.createElement("span");score.className="score";score.textContent=Math.round(item.score*100)+"% score";mid.append(pill,score);const date=document.createElement("small");date.textContent=new Date(item.date).toLocaleString();card.append(type,mid,date);box.appendChild(card)})
}
async function loadTelemetry(){
 try{
  const d=await api("/health"),dm=d.models?.diabetes,hm=d.models?.heart;
  const label=m=>typeof m==="object"?((m.status||"ready")+(m.accuracy!=null?" • "+Math.round(m.accuracy*100)+"% validation":"")):String(m||"unknown");
  $("diabetesModel").textContent=label(dm);$("heartModel").textContent=label(hm);
  $("aiModel").textContent=d.chat==="openai"?"OpenAI":d.chat==="local-safe-assistant"?"Nexus local assistant":"Safe fallback";
  const storage=d.storage_backend||"unknown";
  $("storageStatus").textContent=d.persistent_storage?storage+" · persistent":storage+" · local / ephemeral";
  $("systemStatus").textContent="v"+d.version+" • live";
 }catch{$("systemStatus").textContent="API unavailable";$("storageStatus").textContent="Unavailable"}
}
function payloadForMode(){
 if(mode==="simple")return{age:+$("age").value,glucose:+$("glucose").value,bp:+$("bp").value,bmi:+$("bmi").value};
 if(mode==="heart")return{age:+$("h_age").value,sex:+$("sex").value,trestbps:+$("trestbps").value,chol:+$("chol").value,thalach:+$("thalach").value,oldpeak:+$("oldpeak").value};
 return{pregnancies:+$("pregnancies").value,glucose:+$("d_glucose").value,blood_pressure:+$("blood_pressure").value,skin_thickness:+$("skin_thickness").value,insulin:+$("insulin").value,bmi:+$("d_bmi").value,diabetes_pedigree:+$("diabetes_pedigree").value,age:+$("d_age").value}
}
function validateCurrent(){
 const ids=mode==="simple"?["age","glucose","bp","bmi"]:mode==="heart"?["h_age","trestbps","chol","thalach","oldpeak"]:["pregnancies","d_glucose","blood_pressure","skin_thickness","insulin","d_bmi","diabetes_pedigree","d_age"];
 for(const id of ids){
  const el=$(id),value=el.valueAsNumber,label=el.closest("label")?.childNodes[0]?.textContent?.trim()||id;
  if(!el.value.trim()||!Number.isFinite(value)){el.focus();return "Enter a valid value for "+label+"."}
  if(el.min!==""&&value<Number(el.min)){el.focus();return label+" must be at least "+el.min+"."}
  if(el.max!==""&&value>Number(el.max)){el.focus();return label+" must be no more than "+el.max+"."}
  if(!el.checkValidity()){el.focus();return "Check the value and step size for "+label+"."}
 }
 return null;
}
function buildResult(d){
 const wrap=document.createElement("div");wrap.className="result";
 const head=document.createElement("div");head.className="result-head";
 const left=document.createElement("div");const label=document.createElement("div");label.className="result-label";label.textContent="SCREENING SIGNAL";const title=document.createElement("div");title.className="risk-big";title.textContent=d.risk_level+" risk";left.append(label,title);
 const score=document.createElement("div");score.className="result-score";score.textContent=Math.round(d.risk_score*100)+"%";head.append(left,score);wrap.appendChild(head);
 const factorRow=document.createElement("div");factorRow.className="factor-row";(d.reasons?.length?d.reasons:["No major screening factors detected"]).forEach(x=>{const chip=document.createElement("span");chip.className="factor-chip";chip.textContent=x;factorRow.appendChild(chip)});wrap.appendChild(factorRow);
 const meta=document.createElement("div");meta.className="result-meta";[["ENGINE",d.method||"screening"],["SCORE MEANING",d.score_explanation||"Screening score; not a diagnosis"],["UPDATED",new Date().toLocaleTimeString()]].forEach(([k,v])=>{const cell=document.createElement("div");const s=document.createElement("span");s.textContent=k;const b=document.createElement("strong");b.textContent=v;cell.append(s,b);meta.appendChild(cell)});wrap.appendChild(meta);
 return wrap
}
async function runScan(e){
 e.preventDefault();const error=validateCurrent();if(error){toast(error);return}
 const btn=$("scanBtn"),progress=$("scanProgress"),result=$("result");btn.disabled=true;setEngine("RUNNING","ready");progress.classList.remove("hidden");result.classList.add("hidden");
 const stages=["Validating inputs…","Running screening model…","Generating explainable factors…","Saving live artifact…"];let n=0;const timer=setInterval(()=>{if(n<stages.length){$("progressText").textContent=stages[n];$("progressStep").textContent=String(n+1).padStart(2,"0")+" / 04";n++}},350);
 const path=mode==="simple"?"/predict-simple":mode==="heart"?"/heart-risk":"/diabetes-risk";
 const payload=payloadForMode();try{const d=await api(path,{method:"POST",headers:jsonHeaders(),body:JSON.stringify(payload)});lastResult=d;lastPayload=payload;lastMode=mode;result.replaceChildren();result.appendChild(buildResult(d));result.classList.remove("hidden");$("lastUpdated").textContent="Last scan · "+new Date().toLocaleTimeString();setEngine("COMPLETE","live");toast("Live screening artifact generated");const refresh=await Promise.allSettled([loadHistory(),loadAnalytics()]);if(refresh.some(x=>x.status==="rejected"))toast("Screening completed; some dashboard panels could not refresh.")}
 catch(e){result.classList.remove("hidden");result.textContent=e.message;setEngine("ERROR","safe");toast(e.message)}
 finally{clearInterval(timer);progress.classList.add("hidden");btn.disabled=false}
}
async function uploadImage(){
 const file=$("imageInput").files[0];
 if(!file){$("imageStatus").textContent="Choose an image first.";return}
 if(file.size>5*1024*1024){$("imageStatus").textContent="Image must be 5 MB or smaller.";return}
 if(!["image/jpeg","image/png","image/webp"].includes(file.type)){$("imageStatus").textContent="Choose a JPEG, PNG, or WebP image.";return}
 const b=$("imageBtn"),controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),20000);
 b.disabled=true;$("imageStatus").textContent="Uploading and validating…";
 try{
  const form=new FormData();form.append("image",file);
  const res=await fetch(API+"/scan-image",{method:"POST",headers:{Authorization:"Bearer "+token()},body:form,signal:controller.signal});
  let d={};try{d=await res.json()}catch{}
  if(res.status===401){clearToken();showLogin();throw Error("Session expired. Please log in again")}
  if(!res.ok)throw Error(formatApiError(d,"Upload failed"));
  $("imageStatus").textContent=d.message;toast("Image validated. No medical diagnosis was generated.");
 }catch(e){$("imageStatus").textContent=e.name==="AbortError"?"Upload timed out. Please try again.":e.message}
 finally{clearTimeout(timeout);b.disabled=false}
}
function appendChat(who,text){
 const box=$("chatBox");const welcome=box.querySelector(".chat-welcome");if(welcome)welcome.remove();
 const row=document.createElement("div");row.className="chat-message "+(who==="You"?"user":"ai");const bubble=document.createElement("div");bubble.className="bubble";bubble.textContent=text;const time=document.createElement("span");time.className="bubble-time";time.textContent=new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});bubble.appendChild(time);row.appendChild(bubble);box.appendChild(row);box.scrollTop=box.scrollHeight
}
function setTyping(on){$("typing").classList.toggle("hidden",!on)}
async function sendChat(prefilled){
 const input=$("chatInput"),message=(prefilled||input.value).trim();if(!message)return;if(!prefilled)input.value="";
 appendChat("You",message);chatHistory.push({role:"user",content:message});chatHistory=chatHistory.slice(-8);persistChat();
 const b=$("sendChat");b.disabled=true;setTyping(true);
 try{const d=await api("/chat",{method:"POST",headers:jsonHeaders(),body:JSON.stringify({message,history:chatHistory})});appendChat("AI",d.reply);chatHistory.push({role:"assistant",content:d.reply});chatHistory=chatHistory.slice(-8);persistChat();$("chatStatus").textContent=d.mode==="openai"?"OpenAI · contextual":d.mode==="safe-fallback"?"Safe fallback":"Nexus local · contextual"}catch(e){appendChat("AI",e.message)}finally{setTyping(false);b.disabled=false;input.focus()}
}
function downloadPDF(){
 if(!lastResult){toast("Run a screening first.");return}
 if(!window.jspdf||typeof window.jspdf.jsPDF!=="function"){toast("PDF library unavailable. Use your browser's Print option for now.");window.print();return}
 const {jsPDF}=window.jspdf,doc=new jsPDF();let y=20;
 const add=(label,value)=>{
  const text=doc.splitTextToSize(label+": "+String(value??"—"),170);
  if(y+text.length*7>280){doc.addPage();y=20}
  doc.setFont("helvetica","normal");doc.text(text,20,y);y+=text.length*7+2;
 };
 doc.setFont("helvetica","bold");doc.setFontSize(18);doc.text("AI Health Scanner - Screening Report",20,y);y+=12;
 doc.setFontSize(10);doc.setFont("helvetica","normal");doc.text("Educational screening summary - not a medical diagnosis",20,y);y+=12;
 doc.setFont("helvetica","bold");doc.text("SCREENING RESULT",20,y);y+=8;
 doc.setFont("helvetica","normal");doc.setFontSize(11);
 add("Screening type",lastMode==="simple"?"Overview":lastMode==="heart"?"Heart":"Diabetes");
 add("Risk category",lastResult.risk_level);
 add("Screening score",Math.round(Number(lastResult.risk_score||0)*100)+"%");
 add("Engine",lastResult.method||"Screening");
 add("Score meaning",lastResult.score_explanation||"Screening score; not a diagnosis");
 add("Factors",Array.isArray(lastResult.reasons)&&lastResult.reasons.length?lastResult.reasons.join(", "):"None listed");
 y+=4;doc.setFont("helvetica","bold");doc.text("INPUT MEASUREMENTS",20,y);y+=8;doc.setFont("helvetica","normal");
 Object.entries(lastPayload||{}).forEach(([key,value])=>add(key.replaceAll("_"," "),value));
 y+=4;add("Generated",new Date().toLocaleString());
 add("Important",lastResult.disclaimer||"Screening only; not a diagnosis. Discuss concerning results with a qualified healthcare professional.");
 doc.save("AI_Health_Scanner_Report.pdf");toast("Screening report downloaded");
}
function clearForm(){$("healthForm").reset();$("result").classList.add("hidden");setEngine("READY","ready");$("lastUpdated").textContent="Ready for a new screening";toast("Fields cleared")}
async function exportAccountData(){
 try{
  const data=await api("/account/export",{headers:jsonHeaders()});
  const blob=new Blob([JSON.stringify(data,null,2)],{type:"application/json"});
  const url=URL.createObjectURL(blob),link=document.createElement("a");
  link.href=url;link.download="ai-health-scanner-data.json";document.body.appendChild(link);link.click();link.remove();URL.revokeObjectURL(url);
  toast("Your account data export was downloaded.");
 }catch(e){toast(e.message)}
}
async function deleteAccount(){
 if(!window.confirm("Delete your account and all saved screening history? This cannot be undone."))return;
 try{
  await api("/account",{method:"DELETE",headers:jsonHeaders()});
  clearToken();if(chatStorageKey)sessionStorage.removeItem(chatStorageKey);
  chatHistory=[];chatStorageKey=null;lastResult=null;lastPayload=null;showLogin();toast("Your account and saved history were deleted.");
 }catch(e){toast(e.message)}
}
async function boot(){if(!token()){showLogin();return}showDashboard();setMode("simple");const results=await Promise.allSettled([loadProfile(),loadHistory(),loadAnalytics(),loadTelemetry()]);const authFailure=results.some(r=>r.status==="rejected"&&String(r.reason?.message||"").includes("Session expired"));if(authFailure){clearToken();showLogin();return}const failed=results.filter(r=>r.status==="rejected");if(failed.length)toast("Some dashboard data could not load. Use Refresh to try again.");}
$("loginBtn").onclick=login;$("registerBtn").onclick=register;$("logoutBtn").onclick=()=>{clearToken();if(chatStorageKey)sessionStorage.removeItem(chatStorageKey);chatHistory=[];chatStorageKey=null;lastResult=null;lastPayload=null;showLogin()};$("exportDataBtn").onclick=exportAccountData;$("deleteAccountBtn").onclick=deleteAccount;document.querySelectorAll(".mode-btn").forEach(b=>b.onclick=()=>setMode(b.dataset.mode));$("healthForm").onsubmit=runScan;$("refreshBtn").onclick=async()=>{const r=await Promise.allSettled([loadHistory(),loadAnalytics(),loadTelemetry()]);if(r.some(x=>x.status==="rejected"))toast("Some panels could not refresh. Check your connection and try again.")};$("historyRefresh").onclick=async()=>{const r=await Promise.allSettled([loadHistory(),loadAnalytics()]);if(r.some(x=>x.status==="rejected"))toast("History or analytics could not refresh. Try again.")};$("downloadBtn").onclick=downloadPDF;$("clearBtn").onclick=clearForm;$("imageBtn").onclick=uploadImage;$("chatToggle").onclick=()=>{$("chatbot").classList.toggle("hidden");if(!$("chatbot").classList.contains("hidden"))$("chatInput").focus()};$("closeChat").onclick=()=>{$("chatbot").classList.add("hidden")};$("sendChat").onclick=()=>sendChat();$("chatInput").addEventListener("keydown",e=>{if(e.key==="Enter")sendChat()});document.querySelectorAll("[data-prompt]").forEach(b=>b.onclick=()=>sendChat(b.dataset.prompt));boot();
