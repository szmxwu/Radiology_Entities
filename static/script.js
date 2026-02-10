async function postJSON(url, payload){
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const text = await res.text();
  let data;
  try{ data = JSON.parse(text); }catch(e){ data = { error: text }; }
  if(!res.ok){
    const msg = data && data.error ? data.error : `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function sleep(ms){
  return new Promise(resolve => setTimeout(resolve, ms));
}

function setProgress(visible, processed=0, total=0){
  const wrap = document.getElementById('progressWrap');
  const bar = document.getElementById('progressBar');
  const text = document.getElementById('progressText');
  if(!wrap || !bar || !text) return;
  wrap.style.display = visible ? 'block' : 'none';

  let pct = 0;
  if(total > 0) pct = Math.min(100, Math.floor((processed / total) * 100));
  bar.style.width = `${pct}%`;
  text.textContent = total > 0 ? `${pct}% (${processed}/${total})` : `${processed}`;
}

function setStatusLoading(){
  const el = document.getElementById('status');
  el.className = 'status';
  el.innerHTML = `<span class="loading"><span class="dot"></span><span class="dot"></span><span class="dot"></span><span>检索中…</span></span>`;
}

function setStatusText(msg, isError=false){
  const el = document.getElementById('status');
  el.className = 'status' + (isError ? ' error' : '');
  el.textContent = msg;
}

function renderResults(results){
  const wrap = document.getElementById('results');
  wrap.innerHTML = '';

  if(!results || results.length === 0){
    wrap.innerHTML = `<div class="empty">暂无结果</div>`;
    return;
  }

  const table = document.createElement('table');
  table.className = 'resultTable';

  table.innerHTML = `
    <thead>
      <tr>
        <th style="width:90px">ID</th>
        <th style="width:160px">Accession</th>
        <th style="width:80px">Modality</th>
        <th style="width:70px">方位</th>
        <th style="width:200px">部位</th>
        <th>影像表现</th>
        <th style="width:260px">确诊结果</th>
        <th style="width:260px">Evidence Sentences</th>
        <th style="width:120px">Quality Flag</th>
      </tr>
    </thead>
  `;

  const tbody = document.createElement('tbody');

  results.forEach(r => {
    const tr = document.createElement('tr');
  const gt = (r.ground_truth || '').trim();
  const gtClass = gt ? 'gtCell' : 'gtCell gtCell--empty';
  const evRaw = r.evidence_sentences;
  const evText = Array.isArray(evRaw) ? evRaw.join(',') : String(evRaw ?? '');
  const ev = evText.trim();
  const evClass = ev ? 'gtCell' : 'gtCell gtCell--empty';

    tr.innerHTML = `
      <td class="mono">${escapeHTML(String(r.id ?? ''))}</td>
      <td class="mono">${escapeHTML(String(r.accession_number ?? ''))}</td>
      <td class="mono">${escapeHTML(String(r.modality ?? ''))}</td>
      <td>${escapeHTML(String(r.orientation ?? ''))}</td>
      <td>${escapeHTML(String(r.partlist ?? ''))}</td>
      <td class="sentence">${escapeHTML(String(r.sentence ?? ''))}</td>
      <td class="${gtClass}">${escapeHTML(gt)}</td>
      <td class="${evClass}">${escapeHTML(ev)}</td>
      <td class="mono">${escapeHTML(String(r.quality_flag ?? ''))}</td>
    `;
    tbody.appendChild(tr);
  });

  table.appendChild(tbody);
  wrap.appendChild(table);
}

function renderKeywordResults(rows){
  const wrap = document.getElementById('keywordResults');
  if(!wrap) return;
  wrap.style.display = 'block';
  wrap.innerHTML = '';

  if(!rows || rows.length === 0){
    wrap.innerHTML = `<div class="empty">暂无关键词统计结果</div>`;
    return;
  }

  const table = document.createElement('table');
  table.className = 'resultTable';
  table.innerHTML = `
    <thead>
      <tr>
        <th style="width:60%">关键词</th>
        <th style="width:40%">病例数量</th>
      </tr>
    </thead>
  `;

  const tbody = document.createElement('tbody');
  rows.forEach(r => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td>${escapeHTML(String(r.keyword ?? ''))}</td>
      <td class="mono">${escapeHTML(String(r.count ?? 0))}</td>
    `;
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  wrap.appendChild(table);
}

function escapeHTML(s){
  return s.replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

async function doSearch(){
  const query = document.getElementById('query').value.trim();
  const modeEl = document.querySelector('input[name="mode"]:checked');
  const mode = modeEl ? modeEl.value : 'rerank';
  const threshold = parseFloat(document.getElementById('threshold')?.value ?? '0.35');
  const batch_size = parseInt(document.getElementById('batchSize')?.value ?? '1000', 10);
  const display_limit = parseInt(document.getElementById('displayLimit')?.value ?? '100', 10);
  const require_ground_truth = Boolean(document.getElementById('toggleGroundTruth')?.checked);
  const require_evidence_sentences = Boolean(document.getElementById('toggleEvidence')?.checked);

  if(!query){
    alert('请输入检索内容');
    return;
  }

  setStatusLoading();
  renderResults([]);
  setProgress(false);

  // reset summary
  const summary = document.getElementById('summary');
  if(summary) summary.style.display = 'none';

  try{
    const data = await postJSON('/api/search', {
      query,
      mode,
      threshold,
      batch_size,
      display_limit,
      require_ground_truth,
      require_evidence_sentences
    });
    const m = data.mode || mode;

    if(m === 'export'){
      const taskId = data.task_id;
      if(!taskId) throw new Error('后端未返回 task_id');

      setStatusText(`导出任务已提交：${taskId}（开始处理中…）`);
      setProgress(true, 0, 0);

      // 轮询 status
      for(;;){
        await sleep(800);
        const st = await fetch(`/api/export/status?task_id=${encodeURIComponent(taskId)}`).then(r=>r.json());
        if(st.error) throw new Error(st.error);

        const processed = st.processed ?? 0;
        const total = st.total ?? 0;
        setProgress(true, processed, total);
        setStatusText(`导出中：${processed}/${total || '?'}（task=${taskId}）`);

        if(st.status === 'error'){
          throw new Error(st.error || '导出失败');
        }
        if(st.status === 'done'){
          break;
        }
      }

      // done 后拉取结果
      const result = await fetch(`/api/export/result?task_id=${encodeURIComponent(taskId)}`).then(r=>r.json());
      if(result.error) throw new Error(result.error);

      setStatusText(`导出完成：展示 ${result.count} 条（前 ${display_limit}），zip 已生成`);
      renderResults(result.results || []);
      setProgress(false);

      if(result.summary){
        const summary = document.getElementById('summary');
        if(summary) summary.style.display = 'block';
        const totalEl = document.getElementById('sumTotal');
        const processedEl = document.getElementById('sumProcessed');
        if(totalEl) totalEl.textContent = String(result.summary.total ?? '-');
        if(processedEl) processedEl.textContent = String(result.summary.processed ?? '-');

        const dl = document.getElementById('download');
        if(dl){
          if(result.download_url){
            dl.textContent = result.download_url;
            dl.href = result.download_url;
          }else{
            dl.textContent = '-';
            dl.href = '#';
          }
        }

        const dist = document.getElementById('dist');
        if(dist){
          const ori = result.summary.orientation_dist || {};
          const topParts = result.summary.part_dist_top20 || {};
          const oriTop = Object.entries(ori).sort((a,b)=>b[1]-a[1]).slice(0, 10);
          const partTop = Object.entries(topParts).slice(0, 10);
          dist.innerHTML = `
            <div><b>Orientation Top10</b>：${oriTop.map(([k,v])=>`${escapeHTML(String(k))}(${v})`).join('，') || '-'}</div>
            <div style="margin-top:6px"><b>Part Top10</b>：${partTop.map(([k,v])=>`${escapeHTML(String(k))}(${v})`).join('，') || '-'}</div>
          `;
        }
      }

      return;
    }

    // rerank 模式
    setStatusText(`模式：${m}；返回 ${data.count} 条结果`);
    renderResults(data.results || []);
  }catch(err){
    console.error(err);
    setStatusText(`检索失败：${err.message}`, true);
    alert(`检索失败：${err.message}`);
    setProgress(false);
  }
}

document.getElementById('searchBtn').addEventListener('click', doSearch);
document.getElementById('query').addEventListener('keydown', (e)=>{
  if(e.key === 'Enter') doSearch();
});

async function doKeywordCount(){
  const fileInput = document.getElementById('keywordFile');
  const threshold = parseFloat(document.getElementById('threshold')?.value ?? '0.35');
  if(!fileInput || !fileInput.files || fileInput.files.length === 0){
    alert('请先选择 txt 文件');
    return;
  }

  const file = fileInput.files[0];
  const text = await file.text();
  const keywords = text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if(keywords.length === 0){
    alert('文件为空或没有有效关键词');
    return;
  }

  setStatusText(`关键词统计任务提交中…`);
  renderKeywordResults([]);
  setProgress(true, 0, keywords.length);

  try{
    const start = await postJSON('/api/keywords/start', { keywords, threshold });
    const taskId = start.task_id;
    if(!taskId) throw new Error('后端未返回 task_id');

    for(;;){
      await sleep(800);
      const st = await fetch(`/api/keywords/status?task_id=${encodeURIComponent(taskId)}`).then(r=>r.json());
      if(st.error) throw new Error(st.error);
      setProgress(true, st.processed ?? 0, st.total ?? keywords.length);
      setStatusText(`关键词统计中：${st.processed}/${st.total}（task=${taskId}）`);

      if(st.status === 'error'){
        throw new Error(st.error || '关键词统计失败');
      }
      if(st.status === 'done') break;
    }

    const result = await fetch(`/api/keywords/result?task_id=${encodeURIComponent(taskId)}`).then(r=>r.json());
    if(result.error) throw new Error(result.error);
    renderKeywordResults(result.results || []);
    setStatusText(`关键词统计完成：${result.processed}/${result.total}`);
  }catch(err){
    console.error(err);
    setStatusText(`关键词统计失败：${err.message}`, true);
    alert(`关键词统计失败：${err.message}`);
  }finally{
    setProgress(false);
  }
}

document.getElementById('keywordBtn')?.addEventListener('click', doKeywordCount);
