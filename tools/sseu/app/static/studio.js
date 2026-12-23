(() => {
  'use strict';
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const dirtyForms = new Set();
  let navigating = false, toastTimer;
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const amount = n => (n / 100).toFixed(2);
  const toast = (message, kind = 'success') => {
    const box = $('#toast'); clearTimeout(toastTimer);
    box.textContent = message; box.dataset.kind = kind; box.hidden = false;
    toastTimer = setTimeout(() => { box.hidden = true; }, 6500);
  };
  async function confirmAction(message) {
    const dialog = $('#confirm-dialog');
    if (!dialog.showModal) return window.confirm(message);
    const trigger = document.activeElement;
    $('#confirm-description').textContent = message;
    dialog.returnValue = 'cancel'; dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => {
      if (trigger?.isConnected) trigger.focus();
      resolve(dialog.returnValue === 'confirm');
    }, {once: true}));
  }
  function feedback(form, message, error = true) {
    let node = $('[data-form-feedback]', form);
    if (!node) { node = document.createElement('p'); node.dataset.formFeedback = ''; node.tabIndex = -1; form.append(node); }
    node.className = error ? 'form-error' : 'form-result';
    node.setAttribute('role', error ? 'alert' : 'status'); node.textContent = message;
    if (error) node.focus();
  }
  const readMessage = async response => {
    if (response.headers.get('content-type')?.includes('json')) {
      const data = await response.json();
      return typeof data.detail === 'string' ? data.detail : '请检查必填项、格式和数值范围后重新提交。';
    }
    const html = new DOMParser().parseFromString(await response.text(), 'text/html');
    return $('[data-result-message]', html)?.textContent.trim() || '操作未完成。请检查输入，或刷新状态后再处理。';
  };
  document.addEventListener('input', event => {
    const form = event.target.closest('form');
    if (form && form.method !== 'dialog') dirtyForms.add(form);
    if (form?.id === 'prompt-editor') form.dataset.revision = String(Number(form.dataset.revision || 0) + 1);
    if (form?.id === 'create-batch') { form.dataset.revision = String(Number(form.dataset.revision || 0) + 1); $('#formula-preview').hidden = true; }
  });
  document.addEventListener('change', event => {
    const form = event.target.closest('form');
    if (form && form.method !== 'dialog') dirtyForms.add(form);
    if (form?.id === 'prompt-editor') form.dataset.revision = String(Number(form.dataset.revision || 0) + 1);
    if (form?.id === 'create-batch') { form.dataset.revision = String(Number(form.dataset.revision || 0) + 1); $('#formula-preview').hidden = true; }
  });
  window.addEventListener('beforeunload', event => {
    if (dirtyForms.size && !navigating) { event.preventDefault(); event.returnValue = ''; }
  });
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.method === 'dialog') return;
    event.preventDefault();
    if (form.dataset.pending || !form.reportValidity()) return;
    form.dataset.pending = 'true';
    const submitter = event.submitter;
    if (form.dataset.confirm && !await confirmAction(form.dataset.confirm)) { delete form.dataset.pending; return; }
    const body = new FormData(form);
    const previewing = submitter?.name === 'preview';
    const previewRevision = form.dataset.revision;
    body.set('csrf', csrf);
    if (submitter?.name) body.append(submitter.name, submitter.value);
    const image = body.get('image');
    if (image instanceof File && image.size > 5 * 1024 * 1024) {
      feedback(form, '图片超过 5 MB，请选择更小的图片。'); delete form.dataset.pending; return;
    }
    $('[data-form-feedback]', form)?.remove();
    const buttons = $$('button[type="submit"],button:not([type])', form);
    const disabledBefore = buttons.map(b => b.disabled);
    const quickInputs = form.id === 'prompt-quick' ? $$('input:not([type="hidden"]),select', form) : [];
    const quickDisabled = quickInputs.map(node => node.disabled);
    const oldContents = submitter ? [...submitter.childNodes] : [];
    buttons.forEach(b => { b.disabled = true; });
    quickInputs.forEach(node => { node.disabled = true; });
    if (submitter) submitter.textContent = form.id === 'prompt-quick' ? 'AI正在看图生成脚本…' : (form.id === 'prompt-editor' && submitter.value === 'ai' ? 'AI正在创作，请稍候…' : (form.hasAttribute('data-download') ? '正在准备下载…' : '正在提交…'));
    form.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(previewing ? submitter.formAction : form.action, {method: 'POST', body, headers: {'X-CSRF-Token': csrf}});
      const promptRevision = response.headers?.get?.('X-Prompt-Revision');
      if (form.id === 'prompt-editor' && promptRevision) form.elements.revision.value = promptRevision;
      if (!response.ok) { feedback(form, await readMessage(response)); return; }
      if (form.id === 'prompt-editor' && form.dataset.revision !== previewRevision) {
        feedback(form, '请求期间输入有修改，已保留在当前页面。服务器版本已保存；请先检查AI调用记录和历史，再保存或离开。'); return;
      }
      if (previewing) {
        const data = await response.json();
        if (form.dataset.revision !== previewRevision) { feedback(form, '预览期间输入已改变，请重新预览。'); return; }
        $('#formula-copy').value = data.script.copy_text;
        $('#formula-preview-status').textContent = '本地脚本草稿已生成，未创建任务或预留费用。';
        $('#formula-preview').hidden = false;
        $('#formula-copy').focus();
        return;
      }
      if (form.hasAttribute('data-download')) {
        const url = URL.createObjectURL(await response.blob());
        const anchor = document.createElement('a'); anchor.href = url;
        anchor.download = response.headers.get('content-disposition')?.match(/filename="?([^";]+)/)?.[1] || 'videos.zip';
        document.body.append(anchor); anchor.click(); anchor.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
        toast('导出文件已准备完成。'); return;
      }
      dirtyForms.delete(form);
      if (form.hasAttribute('data-inline-result')) {
        feedback(form, await readMessage(response), false); return;
      }
      if (dirtyForms.size) {
        toast('此项已保存；其他未保存的输入已保留。更新页面前请先保存。');
        const refresh = $('#new-results'); if (refresh) refresh.hidden = false;
        return;
      }
      sessionStorage.setItem('studio-flash', form.action.includes('/settings/models') ? '模型配置已保存，新任务可以选择。' : '操作已完成，任务状态已保存。');
      navigating = true;
      location.href = response.url;
    } catch {
      feedback(form, '连接中断，无法确认操作是否完成。请先检查任务状态，避免重复提交。输入已保留。');
    } finally {
      form.removeAttribute('aria-busy'); delete form.dataset.pending;
      buttons.forEach((b, i) => { b.disabled = disabledBefore[i]; });
      quickInputs.forEach((node,i) => { node.disabled = quickDisabled[i]; });
      if (submitter) submitter.replaceChildren(...oldContents);
    }
  });
  document.addEventListener('click', async event => {
    const button = event.target.closest('.copy');
    if (!button) return;
    try { await navigator.clipboard.writeText(document.getElementById(button.dataset.target).value); toast('内容已复制。'); }
    catch { toast('复制失败，请选中文案后手动复制。', 'error'); }
  });
  $('#nav-toggle')?.addEventListener('click', event => {
    const open = $('#app-nav').classList.toggle('open');
    const button = event.currentTarget;
    button.setAttribute('aria-expanded', String(open)); button.setAttribute('aria-label', open ? '收起导航' : '展开导航');
  });
  function updateEstimate() {
    const form = $('#create-batch'); if (!form) return;
    const count = Number(form.elements.count.value) || 0;
    const cost = Number(form.elements.unit_cost.value) || 0;
    const budget = Number(form.elements.budget.value) || 0;
    $('#estimate-count').textContent = `${count} 条`;
    $('#estimate-cost').textContent = (count * cost).toFixed(2);
    $('#estimate-budget').textContent = budget.toFixed(2);
    const hint = $('#budget-hint');
    hint.textContent = count === 0 ? '请至少选择一种已审核定稿的视频类型。' : (count * cost > budget ? '整批预估超过预算，建议先生成样片；预算不足时会停止后续提交。' : '预估未超过预算，以提交前的预算检查为准。');
  }
  $('#create-batch')?.addEventListener('input', updateEstimate);
  $('#create-batch')?.addEventListener('change', updateEstimate); updateEstimate();
  const productChoice = $('#product-choice');
  if (productChoice) {
    const sync = () => { const option = productChoice.selectedOptions[0]; const german = $('#script-formula')?.value === 'de_scenario_v1'; $('#country').value = german ? 'DE' : option.dataset.country; $('#language').value = german ? 'de' : option.dataset.language; };
    productChoice.addEventListener('change', sync); sync();
    const formula = $('#script-formula');
    formula?.addEventListener('change', () => {
      if (formula.value === 'de_scenario_v1') {
        $('#country').value = 'DE'; $('#language').value = 'de';
        const duration = $('#create-batch').elements.duration;
        if (Number(duration.value) < 10) duration.value = '10';
      }
    });
  }
  const search = $('#list-search'), product = $('#filter-product'), state = $('#filter-phase');
  const params = new URLSearchParams(location.search);
  if (search) search.value = params.get('q') || '';
  if (product && [...product.options].some(o => o.value === params.get('product'))) product.value = params.get('product');
  if (state && [...state.options].some(o => o.value === params.get('state'))) state.value = params.get('state');
  function filter(updateUrl = false) {
    const query = search?.value.trim().toLocaleLowerCase() || '';
    const phase = state?.value || '', productId = product?.value || '';
    const items = $$('[data-filter-item]'); let shown = 0;
    items.forEach(item => {
      const matchedPhase = !phase || item.dataset.phase === phase || (phase === 'completed' && ['ready','needs_review'].includes(item.dataset.phase));
      const visible = (!query || item.dataset.search.toLocaleLowerCase().includes(query)) && (!productId || item.dataset.product === productId) && matchedPhase;
      item.hidden = !visible; shown += visible ? 1 : 0;
    });
    if ($('#filtered-count')) $('#filtered-count').textContent = `显示 ${shown} / ${items.length} 项`;
    if ($('#filter-empty')) $('#filter-empty').hidden = shown > 0 || items.length === 0;
    if ($('#list-empty')) $('#list-empty').hidden = items.length > 0;
    if (updateUrl) {
      const url = new URL(location.href);
      [['q', query],['product', productId],['state', phase]].forEach(([key,value]) => value ? url.searchParams.set(key,value) : url.searchParams.delete(key));
      history.replaceState(null, '', url);
    }
  }
  search?.addEventListener('input', () => filter(true));
  product?.addEventListener('change', () => filter(true)); state?.addEventListener('change', () => filter(true));
  $('#clear-filters')?.addEventListener('click', () => { if (search) search.value = ''; if (product) product.value = ''; if (state) state.value = ''; filter(true); search?.focus(); });
  filter();
  function status(node, phase, label) { if (!node) return; node.className = 'status'; node.dataset.phase = phase; node.textContent = label; }
  function createBatchRow(b) {
    const row = document.createElement('tr'); row.id = `batch-${b.id}`; row.dataset.filterItem = '';
    row.innerHTML = '<td><a class="row-title"><span></span></a><small></small></td><td data-cell="status"><span class="status"></span></td><td><strong data-cell="progress"></strong><small data-cell="issues"></small></td><td class="number"><span data-cell="cost"></span><small>含待核对费用预留</small></td><td><time></time></td><td><a class="table-action">查看任务</a></td>';
    const link = $('.row-title', row); link.href = `/batches/${b.id}`; link.prepend(document.createTextNode(`任务 #${b.id}`));
    $('span', link).textContent = b.product_name;
    $('td>small', row).textContent = `${b.sku} · ${b.language} · ${b.model} · ${b.resolution_label}`;
    $('time', row).textContent = b.created;
    $('.table-action', row).href = `/batches/${b.id}`;
    return row;
  }
  let previousRevision = '', pollTimer, pollController, failures = 0;
  const live = $('[data-live]');
  function applySnapshot(data) {
    if (product) data.products.forEach(p => {
      if (![...product.options].some(o => o.value === String(p.id))) product.add(new Option(p.name, String(p.id)));
    });
    $$('[data-summary]').forEach(n => { n.textContent = data.summary[n.dataset.summary]; });
    $$('[data-money-summary]').forEach(n => { n.textContent = amount(data.summary[n.dataset.moneySummary]); });
    if ($('#batch-count')) $('#batch-count').textContent = data.batches.length;
    data.batches.forEach(b => {
      const container = $('#batch-rows');
      let row = document.getElementById(`batch-${b.id}`);
      if (!row && container) { row = createBatchRow(b); container.prepend(row); }
      if (row) {
        row.dataset.product = String(b.product_id); row.dataset.phase = b.phase;
        row.dataset.search = `任务 #${b.id} ${b.product_name} ${b.sku}`;
        status($('[data-cell="status"] .status', row), b.phase, b.label);
        const cell = $('[data-cell="status"]', row);
        let note = $('small', cell);
        if (b.paused) {
          if (!note) { note = document.createElement('small'); cell.append(note); }
          note.textContent = '已暂停新提交';
        } else note?.remove();
        $('[data-cell="progress"]', row).textContent = `${b.done} / ${b.total} 已生成`;
        $('[data-cell="issues"]', row).textContent = `${b.failed} 失败 · ${b.attention} 提交待核对`;
        $('[data-cell="cost"]', row).textContent = `${amount(b.spent)} / ${amount(b.reserved)} / ${amount(b.budget)}`;
      }
      const costRow = $(`[data-cost-batch="${b.id}"]`);
      if (costRow) {
        status($('[data-cost-cell="status"] .status', costRow), b.phase, b.label);
        ['spent','reserved'].forEach(key => { $(`[data-cost-cell="${key}"]`, costRow).textContent = amount(b[key]); });
      } else if (live?.dataset.live === 'costs') $('#new-results').hidden = false;
      if (live?.dataset.live === 'detail') {
        status($('#batch-live-state'), b.phase, b.label);
        $('#batch-live-count').textContent = `${b.done} / ${b.total} 已生成 · ${b.failed} 失败 · ${b.attention} 提交待核对`;
        $('#batch-reason').textContent = b.reason;
        const textState=$('#auto-text-state');if(textState)textState.textContent=({pending:'等待并行创作',running:'AI并行创作中 · 已就绪类型立即生成视频',partial:'部分脚本已就绪 · 对应视频继续生成，其余类型请查看状态',blocked:'暂停 · 请处理脚本或核对调用',ready:'全部脚本已就绪 · 视频状态见下方'})[b.text_plan_state] || '请查看关联脚本';
        (b.text_types || []).forEach(type => {
          const node=$(`[data-text-kind="${type.kind}"] [data-text-type-state]`);
          if (!node) return;
          const labels={pending:'脚本排队中',running:'AI创作中',ready:'脚本已就绪 · 已放行视频队列',blocked:'此类型暂停 · 请打开脚本处理'};
          let label=labels[type.state] || '请查看脚本';
          if (type.state==='running' && type.retry_state==='waiting') label='等待自动重试';
          if (type.state==='running' && type.attempts) label+=` · 第 ${type.attempts}/3 次`;
          node.textContent=label;
        });
        $$('[data-detail-money]').forEach(n => { n.textContent = amount(b[n.dataset.detailMoney]); });
      }
    });
    data.videos.forEach(v => {
      const card = $(`[data-video-id="${v.id}"]`);
      if (!card) { if (live?.dataset.live === 'library') $('#new-results').hidden = false; return; }
      const chip = $('[data-live-badge] .status', card) || $('.status', card);
      status(chip, v.phase, v.label);
      if (live?.dataset.live === 'library') card.dataset.phase = v.phase;
      const error = $('[data-video-error]', card);
      if (error) { error.textContent = v.error; error.hidden = !v.error; }
      if (live?.dataset.live === 'detail') {
        const initialAvailable = card.dataset.available === '1';
        const phaseChanged = ['failed','attention'].includes(v.phase) && card.dataset.phase !== v.phase;
        if (initialAvailable !== v.available || Number(card.dataset.version) !== v.version || phaseChanged) $('#new-results').hidden = false;
      }
    });
    if (live?.dataset.live === 'library' && previousRevision && previousRevision !== data.revision) $('#new-results').hidden = false;
    previousRevision = data.revision; filter();
  }
  async function poll() {
    clearTimeout(pollTimer);
    if (!live || document.hidden || pollController) return;
    const controller = new AbortController(); pollController = controller;
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const endpoint = live.dataset.batchId ? `/api/status?batch_id=${live.dataset.batchId}` : '/api/status';
      const response = await fetch(endpoint, {cache:'no-store', signal:controller.signal});
      if (!response.ok) throw new Error('status');
      const data = await response.json();
      if (controller.signal.aborted || document.hidden) return;
      applySnapshot(data); failures = 0; live.classList.remove('offline');
      $('#sync-status').textContent = `已同步 ${new Date(data.updated_at).toLocaleTimeString('zh-CN',{hour12:false})} · 每 3 秒更新`;
    } catch {
      if (!document.hidden) { failures++; live.classList.add('offline'); $('#sync-status').textContent = '状态更新中断，显示上次结果'; }
    } finally {
      clearTimeout(timeout); pollController = null;
      if (!document.hidden) pollTimer = setTimeout(poll, Math.min(30000, 3000 * 2 ** failures));
    }
  }
  $('#sync-retry')?.addEventListener('click', poll);
  document.addEventListener('visibilitychange', () => {
    clearTimeout(pollTimer);
    if (document.hidden) pollController?.abort(); else poll();
  });
  window.addEventListener('pagehide', () => { clearTimeout(pollTimer); pollController?.abort(); });
  $('#new-results')?.addEventListener('click', async () => {
    if (dirtyForms.size && !await confirmAction('有未保存的输入。更新页面会丢弃这些输入，是否继续？')) return;
    navigating = true; location.reload();
  });
  const flash = sessionStorage.getItem('studio-flash');
  if (flash) { sessionStorage.removeItem('studio-flash'); toast(flash); }
  poll();
})();
