'use strict';
const $ = id => document.getElementById(id);
const paths = {
 home:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 clients:'M3 21V5l11-2v18m0-13 7 2v11M1 21h22M7 8h3m-3 4h3m-3 4h3m7-3h1m-1 4h1',
 apps:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2M10 5h4M11 19h2',
 api:'M2 12h5l3-9 4 18 3-9h5',
 model:'M12 2 2 7l10 5 10-5zM2 12l10 5 10-5M2 17l10 5 10-5',
 logs:'M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5m4-1v5l3 2',
 docs:'M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h5',
 console:'M3 4h18v16H3zM7 9l3 3-3 3m6 0h4',
 out:'M6 18 19 5M8 5h11v11', arrow:'M4 12h16m-6-6 6 6-6 6',
 refresh:'M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6m-5 5a8 8 0 0 0 14 4l3-3m0 6v-6h-6',
 menu:'M3 6h18M3 12h18M3 18h18',logout:'M10 4H4v16h6m-1-8h12m-5-5 5 5-5 5',
 plus:'M12 5v14M5 12h14', check:'M4 12l5 5L20 6',
 clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
 server:'M3 3h18v7H3zM3 14h18v7H3zM6 6.5h2m-2 11h2',
 box:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
 shield:'M12 2 3 6v5q0 7 9 11 9-4 9-11V6zM8 12l3 3 5-6',
 download:'M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6',
 chart:'M4 3v18h17M9 16v-4m5 4V6m5 10v-6',
 tools:'M15 7l4-4a6 6 0 0 0-8 7L3 18a2 2 0 0 0 3 3l8-8a6 6 0 0 0 7-8l-4 4z'
};
const icon = name => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const labels = {home:'平台總覽', clients:'客戶與授權', apps:'App 版本', api:'API 監控', model:'模型版本', logs:'操作紀錄'};
const products = {collector:'網路量測',maintenance:'網路維運',model:'品質預測模型'};
const states = {active:['green','使用中'],pending:['amber','待綁定'],paused:['gray','已暫停'],expired:['red','已到期']};
const badge=(color,text)=>`<span class="badge ${color}">${esc(text)}</span>`;
const tile=(name,color='blue')=>`<span class="tile ${color}">${icon(name)}</span>`;
const num=n=>n.toLocaleString('zh-TW');
const when=t=>new Date(t*1000).toLocaleString('zh-TW',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
const fmtTime=t=>new Date(t*1000).toTimeString().slice(0,5);
const link=(page,text='查看全部')=>`<a class="link" href="#${page}">${text} ${icon('arrow')}</a>`;
const action=(act,text,image='',cls='')=>`<button class="${cls}" data-action="${act}">${image?icon(image):''}${text}</button>`;
const nav=key=>`<a href="#${key}">${icon(key)}${labels[key]}</a>`;
const external=(url,img,title)=>`<a href="${url}" target="_blank" rel="noopener">${icon(img)}${title}${icon('out')}</a>`;
let token='',data,page='home',period=60,timer,sequence=0;
document.querySelectorAll('.brand').forEach(el=>el.append($('logo').content.cloneNode(true)));
for (const key of ['logout','menu','refresh']) $(key).innerHTML=icon(key);
$('nav').innerHTML=`<small>平台管理</small>${Object.keys(labels).map(nav).join('')}<small>開發工具</small>${external('/console','console','合成測試台')}${external('/docs','docs','API 文件')}`;
function flash(msg) {
  $('toast').textContent=msg; $('toast').hidden=false;
  clearTimeout(timer); timer=setTimeout(()=>$('toast').hidden=true,3000);
}
function login(msg='') {
  sequence++; token=''; data=null;
  try{sessionStorage.removeItem('wifi-token');}catch{/* Browser storage may be disabled. */}
  $('modal').close(); $('shell').hidden=true; $('auth').hidden=false;
  $('startup').hidden=true;
  $('view').replaceChildren(); $('fields').replaceChildren();
  $('loginError').textContent=msg; $('key').value=''; $('key').focus();
}
async function api(path,method='GET',body) {
  const headers={Authorization:'Bearer '+token};
  if(body) headers['Content-Type']='application/json';
  const signal=path==='overview'?AbortSignal.timeout(12000):undefined;
  const r=await fetch('/api/admin/'+path,{cache:'no-store',method,headers,signal,body:body?JSON.stringify(body):undefined});
  if(r.status===401){login('管理金鑰無效，請重新登入。');throw Error('登入失敗');}
  if(!r.ok){
    const msg=await r.json().catch(()=>({}));
    throw Error(r.status===422?'請檢查輸入格式、註冊碼與版本號。':msg.message || msg.error || (typeof msg.detail==='string'?msg.detail:'請求未完成，請重試。'));
  }
  return path.startsWith('apk/')?r.blob():r.json();
}
async function refresh(manual=false) {
  if(!token)return;
  const request=++sequence;
  $('refresh').classList.add('busy');
  try {
    const result=await api('overview');
    if(request!==sequence)return;
    data=result;
    $('problem').textContent='';
    $('auth').hidden=true;$('shell').hidden=false;$('startup').hidden=true;
    $('env').innerHTML=`<i></i>${esc(data.environment)}環境`;
    $('clock').textContent=`更新於 ${new Date().toTimeString().slice(0,8)}`;
    render();
    if(manual)flash('平台資料已更新');
  } catch(e) {
    if(request!==sequence)return;
    if(!data)login('無法載入管理後台，請檢查伺服器。');
    else {$('problem').textContent='更新失敗，以下為上次取得的資料。';$('env').textContent='連線中斷';}
    console.error(e);
  } finally {$('refresh').classList.remove('busy');}
}
function totals() {
  const series=data.traffic.series.slice(-period);
  const [count,bad,fail,ms]=series.reduce((row,b)=>row.map((v,i)=>v+b[i]),[0,0,0,0]);
  return {count,bad,fail,series,latency:count?(ms/count).toFixed(1):'—',rate:count?((bad+fail)*100/count).toFixed(1):'—'};
}
function metric(image,color,label,value,unit,sub) {
  return `<article class="card metric"><div>${tile(image,color)}${label}</div><b>${value}<small>${unit}</small></b><p>${sub}</p></article>`;
}
function metrics(){
  const list=data.customers,active=list.filter(x=>x.status==='active').length;
  const devices=list.some(x=>x.devices==null)?'—':num(list.reduce((sum,x)=>sum+x.devices,0));
  const {count,latency,rate,bad,fail}=totals();
  const span='近 '+period+' 分鐘';
  return `<div class="metrics">${page==='api'?
    metric('chart','blue','API 請求',num(count),'次',span)+metric('shield','purple','用戶端錯誤',num(bad),'次','HTTP 4xx')+metric('server','orange','伺服器錯誤',num(fail),'次','HTTP 5xx'):
    metric('clients','blue','登錄組織',list.length,'間',active+' 間使用中 ・ '+(list.length-active)+' 間未啟用')+
    metric('apps','purple','登錄裝置',devices,'台','所有組織的累計裝置數')+
    metric('api','teal','API 請求',num(count),'次',count?span+' ・ 錯誤率 '+rate+'%':span+' ・ 尚無請求')}
    ${metric('clock','orange','平均回應時間',latency,count?'ms':'',span+' ・ API 服務')}</div>`;
}
function chart(){
  const {count,series}=totals();
  const max=Math.max(4,Math.ceil(Math.max(...series.map(r=>r[0]))/4)*4);
  const start=data.traffic.minute-period+1;
  const times=[0,.25,.5,.75,1].map(p=>fmtTime((start+Math.round(p*(period-1)))*60));
  return `<article class="card panel"><div class="row"><h2>API 流量</h2><select id="period" aria-label="統計時間">${[15,30,60].map(n=>`<option value="${n}" ${period===n?'selected':''}>近 ${n} 分鐘</option>`).join('')}</select></div>
  <div class="legend"><span>全部請求</span><span>錯誤請求</span><small>次 / 分鐘</small></div>
  <div class="plot">
    ${[0,1,2,3,4].map(i=>`<div class="rule" style="top:${i*25}%"><span>${num(max-i*max/4)}</span></div>`).join('')}
    <div class="columns">${series.map(([all,a,b],i)=>`<div title="${fmtTime((start+i)*60)}　共 ${all} 次，錯誤 ${a+b} 次"><i style="height:${100*all/max}%"></i><i style="height:${100*(a+b)/max}%"></i></div>`).join('')}</div>
    ${count?'':`<div class="emptyplot">${icon('chart')}尚無 API 請求</div>`}
  </div><div class="ticks">${times.map(t=>`<span>${t}</span>`).join('')}</div>
  </article>`;
}
function resources(){
  const {used,total,seconds,cpu}=data.traffic;
  const disk=100*used/total;
  const up=seconds<60?seconds+' 秒':Math.floor(seconds/3600)+' 小時 '+Math.floor(seconds%3600/60)+' 分鐘';
  const bar=(label,percent,text)=>`<div class="meter"><div class="row"><span>${label}</span><strong>${text}</strong></div><progress max="100" value="${percent||0}"></progress></div>`;
  return `<article class="card panel"><div class="row"><h2>服務狀態</h2>${badge('green','運作中')}</div>
  <div class="uptime">${tile('server','teal')}<div><strong>WiFi-Sense API</strong><small>已運行 ${up}</small></div>${icon('api')}</div>
  ${bar('程序 CPU',cpu,cpu==null?'採樣中':cpu+'%')}
  ${bar('磁碟用量',disk,disk.toFixed(1)+'%')}
  <small>已用 ${(used/1e9).toFixed(1)} GB，共 ${(total/1e9).toFixed(1)} GB</small>
  </article>`;
}
function product(key,compact=false){
  const artifact=data.artifacts[key],release=data.releases[key],model=key==='model',first=key==='collector';
  const changed=release && !model && artifact?.sha!==release.sha;
  const title=(model?'':first?'App 1 ・ ':'App 2 ・ ')+products[key];
  const subtitle=model?'版本資訊':first?'Android · 量測人員':'Android · 客戶維修人員';
  const state=changed?badge('amber','檔案已變更'):release?badge('green','已發布'):artifact?badge('blue','待發布'):badge('gray',model?'尚未發布':'尚未建置');
  const version=changed?artifact?.version:release?.version||artifact?.version;
  const header=`<div class="product">${tile(model?'model':first?'api':'tools',first?'blue':'purple')}<div><strong>${title}</strong><small>${subtitle}</small></div><div class="right">${version?'<strong>v'+esc(version)+'</strong>':''}${state}</div></div>`;
  if(compact)return header;
  return `<article class="card panel package">${header}
    ${artifact?`<p>安裝檔 ・ ${esc(artifact.variant||'APK')} ・ ${(artifact.size/1048576).toFixed(2)} MB</p><small class="hash">SHA-256　${esc(artifact.sha)}</small>`:''}
    ${release?`<p>v${esc(release.version)} ・ ${when(release.at)} 發布</p><div class="notes">${esc(release.notes)}</div>`:''}
    ${changed?'<p class="error">原版本已停止供應。請確認安裝檔並重新發布。</p>':''}
    ${!model&&!artifact?`<p>尚未找到安裝檔。建置完成後，將伺服器的 <code>${first?'WIFI_SENSE_APK':'WIFI_SENSE_OPS_APK'}</code> 指向 APK。</p>`:''}
    ${model?'<p>此處只管理版本公告。尚未接入正式推論服務，發布公告不會執行模型或訓練客戶資料。</p>':''}
    <div class="buttons">${artifact?action('download-'+key,'下載 APK','download'):''}
    ${release?action('withdraw-'+key,'撤下'):''}
    ${artifact||model?action('publish-'+key,release?'更新資訊':'發布版本','','primary'):''}</div>
  </article>`;
}
function logs(compact=false){
  return `<article class="card panel"><div class="row"><h2>${compact?'最近操作':'最近 100 筆操作'}</h2>${compact?link('logs'):''}</div>
  ${data.events.length?data.events.slice(0,compact?3:100).map(r=>`<div class="entry">${icon('logs')}<div>${esc(r.event)}<strong>${esc(r.subject)}</strong></div><small>${when(r.at)}</small></div>`).join(''):
    `<div class="empty">${icon('logs')}<strong>尚無操作紀錄</strong><small>客戶授權與版本異動會顯示在這裡</small></div>`}</article>`;
}
function clients(){
  return `<article class="card panel"><div class="row"><h2>組織清單 <span>${data.customers.length}</span></h2><input type="search" aria-label="搜尋組織" id="search" placeholder="搜尋組織名稱"></div>
    <div class="table"><table><thead><tr><th>組織名稱</th><th>類型</th><th>授權狀態</th><th>授權到期日</th><th>裝置總數</th><th>操作</th></tr></thead>
    <tbody>${data.customers.map(c=>`<tr><td><strong>${esc(c.name)}</strong></td><td>${esc(c.kind)}</td><td>${badge(...states[c.status])}</td><td>${esc(c.expires||'無期限')}</td><td>${c.devices??'—'}</td><td>${action('edit-'+c.id,'管理')}</td></tr>`).join('')}</tbody></table></div>
    <p id="noResults" hidden>找不到相符的組織。</p></article>
    <div class="hint">${icon('shield')}<div><strong>客戶資料隔離</strong><p>每個組織使用獨立的量測與維運金鑰。團隊只能管理授權和查看裝置總數。既有工作區沿用啟動時設定的金鑰。</p></div></div>`;
}
function render(){
  if(!data)return;
  page=Object.hasOwn(labels,location.hash.slice(1))?location.hash.slice(1):'home';
  document.querySelectorAll('#nav a').forEach(a=>a.classList.toggle('active',a.hash==='#'+page));
  $('title').textContent=$('current').textContent=labels[page];
  document.title=labels[page]+' ｜ WiFi-Sense';
  $('actions').innerHTML=['home','clients'].includes(page)?action('add','新增客戶','plus','primary'):page==='api'?action('check','測試 API','api','primary'):'';
  const main=metrics()+`<div class="grid">${chart()}${resources()}</div>`;
  $('view').innerHTML={
    home:()=>main+`<div class="grid"><article class="card panel"><div class="row"><h2>App 版本</h2>${link('apps','管理版本')}</div>${product('collector',true)}${product('maintenance',true)}</article>${logs(true)}</div>`,
    clients,apps:()=>`<div class="stack">${product('collector')}${product('maintenance')}</div><p>發布後，對應角色可透過更新 API 取得公告與安裝檔。手機端須自行串接更新功能。</p>`,
    model:()=>product('model'),logs:()=>logs(),
    api:()=>main+`<article class="card panel"><h2>開發工具</h2><p>統計本次啟動後的 API 請求，排除後台自動更新和登入初始化。錯誤包含 HTTP 4xx 與 5xx。</p><div class="buttons">${external('/console','console','合成測試台')}${external('/docs','docs','API 文件')}</div></article>`
  }[page]();
  if($('period'))$('period').onchange=e=>{period=+e.target.value;render();};
  if($('search'))$('search').oninput=e=>{
    const rows=[...document.querySelectorAll('tbody tr')];
    rows.forEach(r=>r.hidden=!r.cells[0].textContent.toLowerCase().includes(e.target.value.trim().toLowerCase()));
    $('noResults').hidden=rows.some(r=>!r.hidden);
  };
}
function dialog(title,html,save,confirm='儲存'){
  $('fields').innerHTML=`<h2 id="formTitle">${title}</h2>${html}`;
  $('warning').textContent='';$('save').textContent=confirm;
  $('modal').showModal();
  $('edit').onsubmit=async e=>{
    e.preventDefault();$('save').disabled=true;
    try{
      const result=await save(Object.fromEntries(new FormData(e.currentTarget)));
      $('modal').close();flash(result);await refresh();
    }catch(error){$('warning').textContent=error.message;}
    finally{$('save').disabled=false;}
  };
}
function editCustomer(id){
  const c=data.customers.find(row=>row.id===id)||{enabled:1};
  dialog(id?'管理客戶授權':'新增客戶',`
  <label>組織名稱<input required name="name" maxlength="60" value="${esc(c.name)}" placeholder="輸入客戶組織名稱"></label>
  <div class="pair"><label>組織類型<select name="kind">${['學校','飯店','企業','其他','內部'].map(t=>`<option ${c.kind===t?'selected':''}>${t}</option>`).join('')}</select></label>
  <label>授權到期日（選填）<input type="date" name="expires" value="${esc(c.expires)}"></label></div>
  <label>授權狀態<select name="enabled"><option value="yes">啟用</option><option value="no" ${!c.enabled?'selected':''}>暫停</option></select></label>
  <small>到期日以台灣時間為準。暫停後，兩個 App 都會停止存取 API。</small>
  ${c.bound?'':`<label>客戶註冊碼（可稍後綁定）<textarea rows="3" name="registration" maxlength="129" placeholder="貼上客戶提供的註冊碼"></textarea></label>
    <small>請客戶在自己的電腦執行 python web/client_keys.py，只提供最後一行註冊碼。綁定後網站無法換發金鑰。</small>`}`,
    async f=>{
      f.expires=f.expires||null;f.enabled=f.enabled==='yes';
      if(f.registration&&!/^[0-9a-f]{64}\.[0-9a-f]{64}$/.test(f.registration))throw Error('請貼上完整註冊碼，勿輸入 App 金鑰。');
      await api('customers'+(id?'/'+id:''),id?'PUT':'POST',f);
      return id?'客戶授權已更新':'已新增客戶';
    });
}
function publish(key){
  const file=data.artifacts[key],old=data.releases[key];
  dialog('發布'+products[key]+'版本',`
  <label>版本號<input name="version" required maxlength="32" placeholder="例如 1.3" value="${esc(file?.version||old?.version)}" ${file?.version?'readonly':''}></label>
  <label>更新說明<textarea name="notes" required maxlength="400" rows="4" placeholder="填寫提供給客戶的版本說明">${esc(old?.notes)}</textarea></label>
  <small>${key==='model'?'僅發布模型版本資訊。':'發布後，所屬角色可經更新 API 取得這份 APK。請先確認建置版本。'}</small>`,
  async f=>{await api('releases/'+key,'PUT',{...f,sha:file?.sha||''});return '版本資訊已發布';},'確認發布');
}
$('view').addEventListener('click',handle);
$('actions').addEventListener('click',handle);
async function handle(e){
  const act=e.target.closest('[data-action]')?.dataset.action;
  if(!act)return;
  const [type,key]=act.split('-');
  try{
    if(type==='add'||type==='edit')editCustomer(key);
    if(type==='publish')publish(key);
    if(type==='withdraw')dialog('撤下版本資訊',`<p>撤下後，更新 API 將停止提供「${products[key]}」的版本資訊與相關檔案。</p>`,async()=>{
      await api('releases/'+key,'DELETE');return '已撤下版本資訊';
    },'確認撤下');
    if(type==='download'){
      const blob=await api('apk/'+key);
      const a=document.createElement('a');a.href=URL.createObjectURL(blob);
      a.download=key==='collector'?'WiFiSense.apk':'WiFiSense-Ops.apk';a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),10000);
    }
    if(type==='check'){
      const start=performance.now();await api('check');
      flash('API 連線正常 ・ '+Math.round(performance.now()-start)+' ms');await refresh();
    }
  }catch(error){flash(error.message);}
}
$('cancel').onclick=()=>$('modal').close();
$('refresh').onclick=()=>refresh(true);
$('menu').onclick=()=>document.body.classList.add('open');
$('shade').onclick=$('nav').onclick=()=>document.body.classList.remove('open');
$('logout').onclick=()=>{document.body.classList.remove('open');login();};
window.onhashchange=()=>{render();window.scrollTo(0,0);};
$('signin').onsubmit=async e=>{
  e.preventDefault();token=$('key').value.trim();await refresh();
  if(data){
    try{sessionStorage.setItem('wifi-token',token);}catch{/* Keep this login in memory only. */}
    $('key').value='';
  }
};
setInterval(()=>{
  if(data&&!document.hidden&&!$('modal').open&&['home','api'].includes(page)&&document.activeElement.id!=='period')refresh();
},30000);
(async()=>{
  try{
    const initial=await (await fetch('/api/bootstrap',{cache:'no-store',signal:AbortSignal.timeout(12000)})).json();
    token=initial.token;
    if(!token){try{token=sessionStorage.getItem('wifi-token');}catch{/* Manual login remains available. */}}
    if(token)await refresh();else login();
  }catch{login('無法連線，請確認伺服器已啟動。');}
})();
