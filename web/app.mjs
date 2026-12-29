import {fresh,fmt,kinds,evaluate,validUrl,validate,mergeSnapshot} from "./planner.mjs";
const $ = id => document.getElementById(id);
const KEY = "residency.plan.v1";
let state = fresh();
const status = text => { $("message").textContent = text; };
try { const saved = localStorage.getItem(KEY); if (saved) state = validate(JSON.parse(saved)); }
catch { status("Stored plan could not be read. Export a backup before making changes."); }
const device = () => state.devices.find(d => d.id === state.active);
const add = (parent, tag, value, cls) => {const n=document.createElement(tag); if(value!==undefined)n.textContent=value;if(cls)n.className=cls;parent.append(n);return n;};
const action = (parent,label,fn) => {const b=add(parent,"button",label,"smallbutton");b.type="button";b.addEventListener("click",fn);return b;};
const save = () => {try{localStorage.setItem(KEY,JSON.stringify(state));}catch{status("Browser storage unavailable. Export your plan before closing.");}};
const id = () => globalThis.crypto?.randomUUID?.() ?? `item-${Date.now()}-${Math.random().toString(36).slice(2)}`;
const number = v => v==="" ? null : Number(v);
for(const [key,kind] of Object.entries(kinds)){const o=add($("kind"),"option",kind.label);o.value=key;}
function render(fillInputs=true) {
  const d=device(), model=evaluate(d), tabs=$("device-tabs");
  tabs.replaceChildren();
  for(const dev of state.devices){const b=action(tabs,dev.name,()=>{state.active=dev.id;save();render();});b.setAttribute("aria-current",String(dev.id===d.id));}
  $("free-value").textContent=fmt(d.free); $("capacity-value").textContent=fmt(d.capacity);
  $("target-value").textContent=fmt(model.target);
  $("need-value").textContent=fmt(model.needed);
  $("status").textContent=!model.ready?"Enter a snapshot":model.needed>0?"Headroom gap":"Target met";
  $("status").className="state "+(!model.ready?"":model.needed>0?"warn":"good");
  $("used-bar").style.width=model.ready?`${100*(d.capacity-d.free)/d.capacity}%`:"0%";
  $("reserve-bar").style.width=model.ready?`${100*Math.min(d.free,model.target)/d.capacity}%`:"0%";
  $("measurement").textContent=d.measuredAt?`Measured ${new Date(d.measuredAt).toLocaleString()}${d.ai!==null?` · Apple Intelligence observed: ${fmt(d.ai)}`:""}`:"No current measurement.";
  $("settings-path").textContent=d.type==="iphone"?"Settings → General → iPhone Storage":"System Settings → General → Storage (or import desktop probe)";
  $("help-link").href=d.type==="iphone"?"https://support.apple.com/en-us/108429":"https://support.apple.com/en-us/102624";
  if(fillInputs)for(const field of ["capacity","free","ai","reserve","update","growth"]){$("snapshot-form").elements[field].value=d[field]??"";}
  const plan=$("plan");plan.replaceChildren();
  $("estimate-label").textContent=model.ready?`${fmt(model.estimated)} estimated`:"—";
  if(!model.ready)add(plan,"p","Save a storage snapshot to calculate the headroom gap.","empty");
  else if(model.needed===0)add(plan,"p","Your measured available space already meets your target.","empty");
  else if(!model.picked.length)add(plan,"p","No eligible candidates yet. Add verifiable, low-disruption options below.","empty");
  else for(const i of model.picked){const item=add(plan,"div",undefined,"item");const top=add(item,"div",undefined,"item-top");add(top,"strong",i.name,"itemname");add(top,"span",fmt(i.size),"amount");add(item,"p",kinds[i.kind].advice,"small");const links=add(item,"div",undefined,"itemlinks");action(links,"Mark action done",()=>{i.done=true;save();render(false);});}
  if(model.ready&&model.remaining>0)add(plan,"p",`Uncovered gap after these estimates: ${fmt(model.remaining)}.`,"small");
  if(model.awaiting.length)add(plan,"p",`${model.awaiting.length} completed action(s). Re-measure available storage in system settings. Completed estimates are excluded until you measure again.`,"callout");
  const items=$("items");items.replaceChildren();
  if(!d.items.length)add(items,"p","No candidates recorded.","empty");
  for(const i of d.items){
    const item=add(items,"div",undefined,`item ${!i.eligible||i.kind==="system"?"unusable":""}`);
    const top=add(item,"div",undefined,"item-top");add(top,"strong",i.name,"itemname");add(top,"span",fmt(i.size),"amount");
    add(item,"p",`${kinds[i.kind].label} · ${i.done?"Action done; re-measure":i.kind==="system"?"Not counted as reclaimable":i.eligible?"Eligible estimate":"Not yet verified"}`,"small");
    const links=add(item,"div",undefined,"itemlinks");
    if(i.kind!=="system"&&!i.done)action(links,i.eligible?"Exclude from plan":"Mark eligible",()=>{i.eligible=!i.eligible;save();render(false);});
    if(i.done)action(links,"Undo done",()=>{i.done=false;save();render(false);});
    action(links,"Remove",()=>{d.items=d.items.filter(x=>x.id!==i.id);save();render(false);});
  }
  const shortcuts=$("shortcuts");shortcuts.replaceChildren();
  for(const i of d.items.filter(i=>validUrl(i.url))){const a=add(shortcuts,"a",i.name,"shortcut");a.href=validUrl(i.url);a.target="_blank";a.rel="noopener noreferrer";add(a,"span","↗");}
  if(!shortcuts.children.length)add(shortcuts,"p","Add an official HTTPS web URL with an app candidate to create a shortcut.","empty");
}
$("snapshot-form").addEventListener("submit",e=>{
  e.preventDefault();const f=new FormData(e.target),d=device();const values={};
  for(const field of ["capacity","free","ai","reserve","update","growth"])values[field]=number(f.get(field));
  if(values.capacity<=0||values.free<0||values.free>values.capacity||Object.values(values).some(v=>v!==null&&(!Number.isFinite(v)||v<0))){status("Check the numbers: available must not exceed capacity.");return;}
  Object.assign(d,values,{measuredAt:new Date().toISOString()});
  // Already-completed actions no longer represent prospective savings.
  d.items=d.items.filter(i=>!i.done||validUrl(i.url));
  for(const i of d.items.filter(i=>i.done)){i.eligible=false;i.done=false;i.size=0;}
  save();render();status("Measured snapshot saved. Completed actions are excluded; web shortcuts retained.");
});
$("item-form").addEventListener("submit",e=>{
  e.preventDefault();const f=new FormData(e.target),d=device(),raw=f.get("url").trim(),name=f.get("name").trim(),url=validUrl(raw);
  if(!name||!Number.isFinite(Number(f.get("size")))||Number(f.get("size"))<0){status("Enter a name and a valid estimate.");return;}
  if(raw&&!url){status("Only HTTPS web URLs without embedded credentials are allowed.");return;}
  d.items.push({id:id(),name,kind:f.get("kind"),size:Number(f.get("size")),url,eligible:f.get("eligible")==="on",done:false});
  e.target.reset();save();render(false);status("Candidate added.");
});
$("export").addEventListener("click",()=>{
  const link=document.createElement("a"), url=URL.createObjectURL(new Blob([JSON.stringify(state,null,2)],{type:"application/json"}));
  link.href=url;link.download="residency-plan.json";document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);status("Export prepared.");
});
$("import").addEventListener("click",()=>$("file").click());
$("file").addEventListener("change",async e=>{
  const file=e.target.files[0];if(!file)return;
  try{if(file.size>2e6)throw Error("Snapshot is too large.");const data=JSON.parse(await file.text());
      state=mergeSnapshot(JSON.parse(JSON.stringify(state)),data);save();render();status("Plan imported.");}
  catch(err){status("Import failed: "+err.message);}finally{e.target.value="";}
});
render();
if("serviceWorker" in navigator && location.protocol.startsWith("http"))navigator.serviceWorker.register("./sw.js").catch(()=>{});
