import React, {useEffect, useState} from 'react';
import {api, splitTags, downloadDiagnostics} from './api.js';

export default function App() {
  const [config,setConfig]=useState(null), [overview,setOverview]=useState({runs:[],sources:[]});
  const [groups,setGroups]=useState(''), [privateChats,setPrivate]=useState(''), [officials,setOfficials]=useState('');
  const [since,setSince]=useState(''), [until,setUntil]=useState(''), [publish,setPublish]=useState(true);
  const [message,setMessage]=useState(''), [busy,setBusy]=useState(false), [selected,setSelected]=useState(null);
  const [apiKey,setKey]=useState(''), [token,setToken]=useState('');
  const [diagnostics,setDiagnostics]=useState(null);
  const [includeText,setIncludeText]=useState(''),[excludeText,setExcludeText]=useState('');
  const task=overview.task, running=busy || task?.state==='running';
  async function refresh(){ const data=await api('/overview');setOverview(data);return data; }
  useEffect(()=>{api('/config').then(c=>{setConfig(c);setGroups(c.sources.groups.presets.join('\n'));setPrivate(c.sources.private_chats.presets.join('\n'));setOfficials(c.sources.official_accounts.presets.join('\n'));setIncludeText(c.research.include_keywords.join('\n'));setExcludeText(c.research.exclude_keywords.join('\n'));}).catch(e=>setMessage(e.message));refresh().catch(e=>setMessage(e.message));},[]);
  useEffect(()=>{if(task?.state!=='running')return;const id=setInterval(()=>refresh().catch(e=>setMessage(e.message)),1500);return()=>clearInterval(id);},[task?.state]);
  async function action(fn){setBusy(true);setMessage('');try{await fn();await refresh();}catch(e){setMessage(e.message);}finally{setBusy(false);}}
  function overrides(){return {llm:{...config.llm,api_key:apiKey},tencent_docs:{...config.tencent_docs,token},paths:{wechat_data_dir:config.paths.wechat_data_dir||null},crawler:{...config.crawler,browser_path:config.crawler.browser_path||null},research:{...config.research,include_keywords:splitTags(includeText),exclude_keywords:splitTags(excludeText)},sources:{groups:{presets:splitTags(groups)},private_chats:{presets:splitTags(privateChats)},official_accounts:{presets:splitTags(officials)}}};}
  async function save(){const c=await api('/config',{method:'PUT',body:{overrides:overrides()}});setConfig(c);setKey('');setToken('');}
  async function start(){await save();let criteria;if(since||until){if(!since||!until)throw new Error('请同时填写开始和结束时间');criteria={start_time:new Date(since).toISOString(),end_time:new Date(until).toISOString()};}
    await api('/tasks',{method:'POST',body:{groups:splitTags(groups),private_chats:splitTags(privateChats),official_accounts:splitTags(officials),criteria,publish}});}
  const run=overview.runs.find(r=>r.id===selected)||overview.runs[0];
  if(!config)return <main><p>{message||'正在加载本地工作台…'}</p></main>;
  return <main>
    <header><div><span className="eyebrow">WECHAT RESEARCH DESK</span><h1>微信固收研报工作台</h1><p>微信群 · 私聊 · 公众号 → 债券研究观点 → 腾讯文档</p></div><a href={config.tencent_docs.file_url} target="_blank" rel="noreferrer">打开腾讯文档 ↗</a></header>
    {message&&<div className="notice" role="alert">{message}</div>}
    <div className="columns"><section className="panel"><h2>采集来源</h2><p className="muted">每行一个名称或微信 ID。私聊使用完整备注名或 wxid 精确匹配。</p>
      <label>微信群<textarea value={groups} onChange={e=>setGroups(e.target.value)} placeholder="固收研究交流群"/></label>
      <label>私聊<textarea value={privateChats} onChange={e=>setPrivate(e.target.value)} placeholder="联系人完整备注名 / wxid"/></label>
      <label>公众号<textarea value={officials} onChange={e=>setOfficials(e.target.value)} placeholder="关注的固收研究公众号 / gh_ 标识"/></label>
      <div className="dates"><label>开始时间<input type="datetime-local" value={since} onChange={e=>setSince(e.target.value)}/></label><label>结束时间<input type="datetime-local" value={until} onChange={e=>setUntil(e.target.value)}/></label></div>
      <p className="muted">留空默认最近 {config.research.days} 个自然日（北京时间）。通过筛选的内容去重后全部收录，不再随机抽样。</p>
      <label className="check"><input type="checkbox" checked={publish} onChange={e=>setPublish(e.target.checked)}/>提炼完成后自动写入腾讯文档的新日期子表</label>
      <div className="actions"><button disabled={running} onClick={()=>action(start)}>开始采集与提炼</button><button className="secondary" disabled={running} onClick={()=>action(save)}>保存配置</button></div>
    </section><section className="panel"><h2>连接设置</h2>
      <label>模型接口<input value={config.llm.base_url} onChange={e=>setConfig({...config,llm:{...config.llm,base_url:e.target.value}})}/></label>
      <label>模型名称<input value={config.llm.model} onChange={e=>setConfig({...config,llm:{...config.llm,model:e.target.value}})}/></label>
      <label>模型 API Key · {config.llm.api_key_configured?'已配置':'未配置'}<input type="password" value={apiKey} onChange={e=>setKey(e.target.value)} placeholder="留空保留已保存的 Key" autoComplete="new-password"/></label>
      <label>腾讯文档 Token · {config.tencent_docs.token_configured?'已配置':'未配置'}<input type="password" value={token} onChange={e=>setToken(e.target.value)} placeholder="留空保留已有 Token" autoComplete="new-password"/></label>
      <label>腾讯文档 file_id<input value={config.tencent_docs.file_id} onChange={e=>setConfig({...config,tencent_docs:{...config.tencent_docs,file_id:e.target.value}})}/></label>
      <label>腾讯文档链接<input value={config.tencent_docs.file_url} onChange={e=>setConfig({...config,tencent_docs:{...config.tencent_docs,file_url:e.target.value}})}/></label>
      <label>本机微信数据库根目录<input value={config.paths.wechat_data_dir||''} onChange={e=>setConfig({...config,paths:{...config.paths,wechat_data_dir:e.target.value}})} placeholder="留空自动发现；换电脑后检查此路径"/></label>
      <label>本机 Chrome/Edge 程序路径<input value={config.crawler.browser_path||''} onChange={e=>setConfig({...config,crawler:{...config.crawler,browser_path:e.target.value}})} placeholder="留空自动发现，如 C:/Program Files/.../msedge.exe"/></label>
      <button className="secondary" disabled={running} onClick={()=>action(async()=>{await save();const r=await api('/tencent-docs/check',{method:'POST'});setMessage(`腾讯文档连接成功，共 ${r.sheet_count} 个子表`);})}>保存并检查腾讯文档连接</button>
      <p className="muted">仅读取本机已登录且兼容的微信数据库；验证页、登录限制和图片正文会记录为待处理。</p>
    </section></div>
    <section className="panel results"><h2>筛选与收录规则</h2><p className="muted">合格内容全部收录。关键词按普通文本匹配，不区分英文大小写；可用换行或逗号分隔，保存后下次采集生效。AI 仍会检查债券/固收研究观点与原文证据。</p>
      <div className="columns"><div><label>主题关键词<textarea value={includeText} onChange={e=>setIncludeText(e.target.value)} placeholder="例如：国债、资金面、二永债"/></label><label className="check"><input type="checkbox" checked={config.research.require_title_keyword} onChange={e=>setConfig({...config,research:{...config.research,require_title_keyword:e.target.checked}})}/>标题也必须命中至少一个主题关键词</label><p className="muted">主题词留空时关闭关键词预筛选，保留正文长度和 AI 质量检查。</p></div>
      <div><label>排除关键词<textarea value={excludeText} onChange={e=>setExcludeText(e.target.value)} placeholder="例如：广告、招聘、个股"/></label><label className="check"><input type="checkbox" checked={config.research.exclude_in_body} onChange={e=>setConfig({...config,research:{...config.research,exclude_in_body:e.target.checked}})}/>同时检查正文中的排除词（默认只检查标题）</label><p className="muted">任一排除词命中即跳过；留空表示不使用排除词。</p></div></div>
      <div className="dates"><label>默认最近天数<input type="number" min="1" max="365" value={config.research.days} onChange={e=>setConfig({...config,research:{...config.research,days:Number(e.target.value)}})}/></label><label>正文最低中文字符数<input type="number" min="100" value={config.research.minimum_chinese_chars} onChange={e=>setConfig({...config,research:{...config.research,minimum_chinese_chars:Number(e.target.value)}})}/></label><label>正文主题词最低累计命中次数<input type="number" min="1" value={config.research.minimum_bond_hits} onChange={e=>setConfig({...config,research:{...config.research,minimum_bond_hits:Number(e.target.value)}})}/></label></div>
      <label>额外筛选要求<textarea value={config.research.instructions} onChange={e=>setConfig({...config,research:{...config.research,instructions:e.target.value}})} placeholder="例如：重点关注利率债和久期策略，排除可转债"/></label><button className="secondary" disabled={running} onClick={()=>action(async()=>{await save();setMessage('筛选规则已保存，下次采集将按新规则全部收录。');})}>保存筛选规则</button>
    </section>
    <section className="panel results"><h2>环境检查与错误日志</h2><p className="muted">检查本机路径、内置证书与证书环境变量，不连接外部接口。诊断包只包含脱敏的阶段、异常类型和调用栈，不含密钥、微信正文或数据库；可交给 AI 排查。</p><div className="actions"><button className="secondary" disabled={running} onClick={()=>action(async()=>{await save();setDiagnostics(await api('/diagnostics/check',{method:'POST'}));})}>检查本机环境</button><button className="secondary" disabled={busy} onClick={()=>action(downloadDiagnostics)}>导出诊断日志</button></div>{diagnostics&&<ul>{diagnostics.checks.map(check=><li key={check.code}><strong>{check.status.toUpperCase()} · {check.code}</strong>：{check.message}{check.path&&<span> · {check.path}</span>}</li>)}</ul>}</section>
    {task&&<section className="task"><strong>{task.message}</strong><span>{task.state} · {task.stage} · {task.current}/{task.total}{task.diagnostic_id&&` · 日志编号 ${task.diagnostic_id.slice(0,8)}`}</span>{task.state==='running'&&<button className="secondary" onClick={()=>action(()=>api(`/tasks/${task.id}/stop`,{method:'POST'}))}>停止任务</button>}</section>}
    <section className="panel results"><div className="result-header"><div><h2>研报记录</h2><p className="muted">正文证据、筛选规则和写入状态保存在本机。每次写入追加新子表。</p></div><select value={run?.id||''} onChange={e=>setSelected(e.target.value)}>{overview.runs.map(r=><option key={r.id} value={r.id}>{r.window_end.slice(0,10)} · {r.rows.length} 篇 · {r.state} · {r.id.slice(0,6)}</option>)}</select></div>
      {!run?<div className="empty">填写来源后开始采集，合格的债券固收研究观点将显示在这里。</div>:<>
        <div className="run-meta"><span>合格候选 {run.qualified_pool_size} 篇 / {run.collection_mode==='all'?'收录':'历史抽样'} {run.rows.length} 篇 / 跳过 {run.skipped.length} 条</span>{run.publication?.url&&<a href={run.publication.url} target="_blank" rel="noreferrer">{run.publication.name} · {run.publication.verified?'已回读验证':'待核对'} ↗</a>}{!run.publication&&run.state==='ready'&&run.rows.length>0&&<button disabled={running} onClick={()=>action(()=>api(`/runs/${run.id}/publish`,{method:'POST'}))}>写入腾讯文档</button>}</div>
        <div className="table-scroll"><table><thead><tr>{['团队','多空判断','分析逻辑','策略','姓名'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{run.rows.map(row=><tr key={row.id}><td>{row.team}<details><summary>查看原文与证据</summary><p>{row.title}</p><p>{row.published_date} · {row.source_site}</p>{row.source_url&&<a href={row.source_url} target="_blank" rel="noreferrer">原文链接 ↗</a>}<p>{row.notes}</p>{row.publisher_name&&<p>公众号发布者：{row.publisher_name}</p>}{row.team_evidence&&<p>团队署名证据：{row.team_evidence}</p>}<pre>{row.raw_text}</pre></details></td><td>{row.stance}</td><td>{row.logic}</td><td>{row.strategy}</td><td></td></tr>)}</tbody></table></div>
        {run.notes?.map((note,i)=><p className="muted" key={i}>{note}</p>)}
        {Object.keys(run.errors).length>0&&<details open><summary>未完成项与数量说明</summary>{Object.entries(run.errors).map(([k,v])=><p key={k}>{v}</p>)}</details>}
        {run.skipped.length>0&&<details><summary>跳过记录</summary>{run.skipped.map((x,i)=><p key={i}>{x.title} · {x.reason}</p>)}</details>}
      </>}
    </section><footer>本地采集 · 原文可追溯 · 姓名列始终留空</footer>
  </main>;
}
