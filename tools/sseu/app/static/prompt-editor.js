(() => {
  'use strict';
  const form = document.getElementById('prompt-editor');
  if (!form) return;
  let changed = false;
  const markChanged = () => {
    changed = true;
    document.querySelectorAll('[data-requires-saved]').forEach(node => {
      if (node.tagName === 'BUTTON') node.disabled = true;
      node.setAttribute('aria-disabled', 'true');
    });
    const note = document.getElementById('prompt-unsaved-note');
    if (note) note.hidden = false;
  };
  form.addEventListener('input', markChanged);
  form.addEventListener('change', markChanged);
  document.querySelectorAll('[data-requires-saved]').forEach(node => node.addEventListener('click', event => {
    if (changed) { event.preventDefault(); form.scrollIntoView({block:'start'}); }
  }));
  document.querySelectorAll('[data-focus-issue]').forEach(link => link.addEventListener('click', event => {
    const control = [...form.querySelectorAll('[data-issue-field]')].find(node => node.dataset.issueField === link.dataset.focusIssue);
    if (!control) return;
    event.preventDefault();
    for (let parent = control.parentElement; parent; parent = parent.parentElement) {
      if (parent.tagName === 'DETAILS') parent.open = true;
    }
    control.focus(); control.scrollIntoView({block:'center'});
  }));
  const pending = document.querySelector('[data-ai-pending]');
  if (pending) {
    const poll = async () => {
      try {
        const response = await fetch('/prompts/' + pending.dataset.aiPending + '/status', {cache:'no-store'});
        if (response.ok) {
          const value = await response.json();
          const retrySummary=document.getElementById('text-retry-summary');
          if(retrySummary && value.retry)retrySummary.textContent=`${value.retry.state==='waiting'?'等待重试':value.retry.state==='paused'?'已暂停':value.retry.state==='completed'?'已完成':'正在创作'} · 已尝试 ${value.retry.attempts}/3 次（首次＋最多2次重试）`;
          if(value.ai_status==='sending'){
            const diag=value.diagnostics || {};
            if(value.retry?.state==='waiting'){pending.textContent=`首次或上次创作未得到可用脚本，等待自动重试；已尝试 ${value.retry.attempts}/3 次。`;setTimeout(poll,4000);return;}
            pending.textContent=diag.content_chars>0 ? `AI正在创作，已接收 ${diag.content_chars} 个字符，完成后自动显示脚本。` : (diag.received_events>0 ? '已连接供应商，正在处理图文并创作脚本。' : '正在等待供应商开始返回，页面会自动更新；请勿重复提交。');
          }
          if (value.ai_status !== 'sending') {
            if (!changed) { location.reload(); return; }
            pending.textContent = 'AI调用状态已更新，当前编辑内容已保留；请保存后刷新查看结果。'; return;
          }
        }
      } catch { pending.textContent = '暂时无法更新状态，原任务保留；正在重新连接。'; }
      setTimeout(poll, 4000);
    };
    setTimeout(poll, 4000);
  }
  const rebuild = form.querySelector('[data-prompt-rebuild]');
  rebuild?.addEventListener('click', event => {
    if (!window.confirm('将按当前商品资料重建七镜头骨架，当前镜头的台词与修改会被替换。已保存版本仍在历史中，继续？')) event.preventDefault();
  });
})();
