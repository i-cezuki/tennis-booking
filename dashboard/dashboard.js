'use strict';
const $ = id => document.getElementById(id);
let snapshot = null, visible = 50, currentLog = 'watch.log', logText = '', refreshing = false;
const names = {success:'成功',failed:'失敗',interrupted:'中断',running:'実行中'};
const healthNames = {healthy:'正常に稼働しています',error:'エラーを検出しました',warning:'実行状況を確認してください',stopped:'監視は停止しています',scheduled:'監視時間外です'};
const date = seconds => new Date(seconds * 1000);
const timeFormat = new Intl.DateTimeFormat('ja-JP',{timeZone:'Asia/Tokyo',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
const dateFormat = new Intl.DateTimeFormat('ja-JP',{timeZone:'Asia/Tokyo',month:'2-digit',day:'2-digit'});
const stamp = s => `${dateFormat.format(date(s))} ${timeFormat.format(date(s))}`;
const fullStamp = s => new Intl.DateTimeFormat('ja-JP',{timeZone:'Asia/Tokyo',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(date(s));
const num = v => v == null ? '—' : Number(v).toLocaleString('ja-JP');
const secs = v => v == null ? '未計測' : `${Number(v).toFixed(1)} 秒`;
const size = v => v < 1024 ? `${v} B` : v < 1048576 ? `${(v/1024).toFixed(1)} KB` : `${(v/1048576).toFixed(1)} MB`;
function metric(id, value, unit=''){const el=$(id);el.replaceChildren(document.createTextNode(value));if(unit){const small=document.createElement('small');small.textContent=unit;el.append(small);}}
function elapsed(s,now){const age=Math.max(0,Math.floor(now-s));return age<60?`${age}秒前`:age<3600?`${Math.floor(age/60)}分前`:age<86400?`${Math.floor(age/3600)}時間前`:`${Math.floor(age/86400)}日前`;}
async function api(path){const response=await fetch(path,{cache:'no-store'});if(!response.ok)throw new Error(`HTTP ${response.status}`);return response.json();}
function statusBadge(status){const span=document.createElement('span');span.className=`status-tag ${status}`;span.textContent=names[status]||status;return span;}
function render(){
 const s=snapshot;
 $('health-banner').className=`health-banner ${s.health}`;
 $('health-symbol').textContent=({healthy:'✓',error:'!',stopped:'Ⅱ',warning:'!',scheduled:'◷'})[s.health];
 $('health-title').textContent=healthNames[s.health];$('health-reason').textContent=s.reason;
 $('running-badge').hidden=!s.running;$('interval').textContent=`${s.watcher.interval} 秒`;
 metric('success-rate',s.success_rate==null?'—':s.success_rate.toFixed(1),'%');
 metric('total',num(s.total));metric('failures',num(s.counts.failed+s.counts.interrupted));
 metric('duration',s.average_duration==null?'—':s.average_duration.toFixed(1),'秒');
 $('success-caption').textContent=`${num(s.counts.success)} 回の成功 / ${num(s.total-s.counts.running)} 回の完了`;
 $('total-caption').textContent=`過去${s.hours===168?'7日間':`${s.hours}時間`}の実行`;
 $('failure-caption').textContent=s.counts.failed+s.counts.interrupted?'履歴からエラー詳細を確認できます':'この期間のエラーはありません';
 $('duration-caption').textContent=s.p95_duration==null?'過去ログの実行時間は未計測':`95%の実行が ${s.p95_duration.toFixed(1)} 秒以内`;
 $('success-count').textContent=num(s.counts.success);$('failed-count').textContent=num(s.counts.failed+s.counts.interrupted);
 $('last-success').textContent=s.last_success?timeFormat.format(date(s.last_success)):'記録なし';
 $('success-ago').textContent=s.last_success?`${dateFormat.format(date(s.last_success))} · ${elapsed(s.last_success,s.now)}`:'取得記録を待っています';
 const success=s.runs.find(r=>r.status==='success');
 $('slots').textContent=success?.slots==null?'—':`${num(success.slots)} 枠`;
 $('dates').textContent=success?.dates==null?'—':`${num(success.dates)} 日`;
 $('openings').textContent=`${num(s.openings)} 件`;
 $('history-count').textContent=num(s.total);
 const timeline=$('timeline');timeline.replaceChildren();
 for(const b of s.timeline){const el=document.createElement('div');el.className=`timeline-cell ${b.failed?'failed':b.running?'running':b.success?'success':''}`;el.title=`${stamp(b.time)}〜\n成功 ${b.success} / 失敗・中断 ${b.failed} / 実行中 ${b.running}`;timeline.append(el);}
 timeline.setAttribute('aria-label',`過去${s.hours}時間: 成功${s.counts.success}回、失敗・中断${s.counts.failed+s.counts.interrupted}回`);
 $('timeline-start').textContent=stamp(s.now-s.hours*3600);$('timeline-end').textContent=timeFormat.format(date(s.now));
 $('updated-at').textContent=`最終更新 ${timeFormat.format(date(s.now))} JST`;
 renderRows();
 const total=s.log_sizes.reduce((sum,v)=>sum+v.bytes,0);$('log-size').textContent=`ログ合計 ${size(total)} / 通常上限 約28MB`;
}
function renderRows(){
 if(!snapshot)return;
 const filter=$('filter').value;
 const runs=snapshot.runs.filter(r=>filter==='all'||(filter==='failed'?['failed','interrupted'].includes(r.status):r.status===filter));
 const tbody=$('runs-body');tbody.replaceChildren();
 for(const run of runs.slice(0,visible)){
  const tr=document.createElement('tr');
  const when=document.createElement('td');when.append(document.createTextNode(timeFormat.format(date(run.started_at))));const d=document.createElement('span');d.className='date';d.textContent=dateFormat.format(date(run.started_at));when.append(d);tr.append(when);
  const state=document.createElement('td');state.append(statusBadge(run.status));tr.append(state);
  for(const text of [run.status==='running'?'計測中':secs(run.duration),run.slots==null?'—':`${run.slots} 枠`,run.openings==null?'—':`${run.openings} 件`]){const td=document.createElement('td');td.textContent=text;tr.append(td);}
  const cell=document.createElement('td'),button=document.createElement('button');button.className='detail-link';button.textContent='ログを表示';button.setAttribute('aria-label',`${stamp(run.started_at)} ${names[run.status]}のログを表示`);button.addEventListener('click',()=>showDetail(run.id));cell.append(button);tr.append(cell);tbody.append(tr);
 }
 $('empty-history').hidden=runs.length>0;$('load-more').hidden=runs.length<=visible;
 $('table-caption').textContent=`${num(runs.length)} 件中 ${num(Math.min(visible,runs.length))} 件を表示 · 新しい順`;
}
async function showDetail(id){
 const dialog=$('detail');$('detail-meta').replaceChildren();$('detail-error').hidden=true;$('detail-logs').textContent='読み込み中…';if(!dialog.open)dialog.showModal();
 try{const r=await api(`/api/runs/${encodeURIComponent(id)}`);const cells=[['実行日時',fullStamp(r.started_at)],['ステータス',names[r.status]],['実行時間',secs(r.duration)],['確認した枠',r.slots==null?'—':`${r.slots} 枠`],['新しい空き',r.openings==null?'—':`${r.openings} 件`],['記録元',r.source==='legacy'?'過去ログから取込':'実行計測']];
  for(const [label,value]of cells){const div=document.createElement('div'),span=document.createElement('span'),strong=document.createElement('strong');span.textContent=label;strong.textContent=value;div.append(span,strong);$('detail-meta').append(div);}
  $('detail-error').hidden=!r.error;$('detail-error').textContent=r.error||'';$('detail-logs').textContent=r.logs||'この実行の出力はまだありません。';
 }catch{ $('detail-logs').textContent='実行の詳細を読み込めませんでした。';}
}
async function refreshLog(){const selected=currentLog;try{const result=await api(`/api/logs?name=${encodeURIComponent(selected)}`);if(selected!==currentLog)return;logText=result.text;const pre=$('log-content');const atEnd=pre.scrollHeight-pre.scrollTop-pre.clientHeight<40;pre.textContent=logText||'このログには出力がありません。';if(atEnd)pre.scrollTop=pre.scrollHeight;}catch{$('log-content').textContent='ログを読み込めませんでした。';}}
async function refresh(){if(refreshing)return;refreshing=true;$('refresh').disabled=true;try{snapshot=await api(`/api/status?hours=${$('range').value}`);render();$('connection-error').hidden=true;$('refresh-state').textContent='10秒ごとに自動更新';}catch{$('connection-error').hidden=false;$('refresh-state').textContent='接続を確認中';}finally{await refreshLog();refreshing=false;$('refresh').disabled=false;}}
$('range').addEventListener('change',()=>{visible=50;refresh();});$('filter').addEventListener('change',()=>{visible=50;renderRows();});$('load-more').addEventListener('click',()=>{visible+=100;renderRows();});$('refresh').addEventListener('click',refresh);$('close-detail').addEventListener('click',()=>$('detail').close());$('detail').addEventListener('click',e=>{if(e.target===$('detail')){const rect=e.target.getBoundingClientRect();if(e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom)e.target.close();}});
for(const tab of document.querySelectorAll('[data-log]'))tab.addEventListener('click',()=>{currentLog=tab.dataset.log;for(const t of document.querySelectorAll('[data-log]'))t.setAttribute('aria-selected',String(t===tab));$('log-content').textContent='読み込み中…';refreshLog();});
$('copy-log').addEventListener('click',async()=>{try{await navigator.clipboard.writeText(logText);$('copy-log').textContent='コピーしました';}catch{$('copy-log').textContent='コピーできませんでした';}setTimeout(()=>$('copy-log').textContent='コピー',1800);});
for(const link of document.querySelectorAll('nav a'))link.addEventListener('click',()=>{for(const a of document.querySelectorAll('nav a'))a.classList.toggle('active',a===link);});
refresh();setInterval(refresh,10000);
