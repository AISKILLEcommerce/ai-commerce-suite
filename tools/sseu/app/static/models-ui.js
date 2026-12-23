(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const video = byId('video-model-choice'), text = byId('text-model-choice');
  const quality = byId('resolution-choice'), form = byId('create-batch');
  const aspectControl = form?.querySelector?.('[name="aspect"]:not(:disabled)') || form?.elements.aspect;
  const selectedText = select => select?.selectedOptions[0]?.textContent || '暂无可运行模型';
  function update() {
    if (!video || !quality) return;
    const option = video.selectedOptions[0];
    const rk = option?.dataset.model === 'rk-re-minimax-h3';
    const oldH3 = option?.dataset.model === 'minimax-h3-01';
    const reelbox = option?.dataset.provider === 'reelbox';
    const fixedAspect = reelbox ? (option.dataset.model === 'standard' ? '16:9' : '9:16') : rk ? '9:16' : null;
    const duration = form.elements.duration;
    if (aspectControl.options) [...aspectControl.options].forEach(item => { item.disabled = Boolean(fixedAspect) && item.value !== fixedAspect; });
    if (fixedAspect) aspectControl.value = fixedAspect;
    if (duration) {
      duration.min = rk ? '5' : reelbox ? '2' : oldH3 || option?.dataset.provider === 'haomao' ? '4' : '1';
      duration.max = rk ? '20' : reelbox || oldH3 || option?.dataset.provider === 'haomao' ? '15' : '60';
      duration.step = '1';
    }
    const allowed = option && !option.disabled ? option.dataset.resolutions.split(',') : [];
    [...quality.options].forEach(item => { item.disabled = !allowed.includes(item.value); });
    if (!allowed.includes(quality.value)) quality.value = allowed.includes('768p') ? '768p' : allowed.includes('720p') ? '720p' : allowed[0] || '';
    const size = {preview:[360,640,480], '480p':[480,854,480], '720p':[720,1280,720], '768p':[768,1360,768], '1080p':[1080,1920,1080]}[quality.value];
    let description = '暂无可运行视频模型，请到模型设置保存并启用可运行配置。';
    if (size) {
      const aspect = aspectControl.value;
      const [short,long,square] = size;
      const [w,h] = aspect === '9:16' ? [short,long] : aspect === '16:9' ? [long,short] : [square,square];
      description = `本次输出 ${w} × ${h} 像素。仅显示所选模型声明支持的清晰度。好猫和 MiniMax 真实生成，Mock 为测试素材。`;
    }
    if (quality.value === '768p') description = 'MiniMax H3 原生 768P，短边 768 像素，长边按所选画幅由模型输出；下载后验证实际尺寸。';
    if (rk) {
      const rates = {'480p':'0.02','768p':'0.04','1080p':'0.06'};
      description = `RK MiniMax H3：固定 9:16 竖屏，5–20 整秒，必须有 1–5 张商品参考图。原生 ${quality.value.toUpperCase()}，下载后校验实际短边与画幅。你提供的参考单价为 ￥${rates[quality.value]}/秒；以当前账户报价和账单为准，请填写费用预留。`;
    }
    if (reelbox) description = `ReelBox 15秒档：2–15 整秒，固定${fixedAspect === '9:16' ? '竖屏 768 × 1344' : '横屏 1344 × 768'}，最多5张商品参考图，直接上传至供应商。按卡密次数扣减；请填写本地费用预留并核对平台记录。原生口播及成片尚需实测和人工审核。`;
    byId('resolution-help').firstChild.textContent = description + ' ';
    byId('selected-text-model').textContent = form.dataset?.promptDraft ? '已审核提示词定稿' : selectedText(text);
    byId('selected-video-model').textContent = selectedText(video);
    byId('selected-resolution').textContent = selectedText(quality);
  }
  if (video && quality) {
    [video,text,quality,aspectControl].forEach(control => control?.addEventListener('change', update));
    update();
  }
  const kind = byId('profile-kind'), options = byId('video-profile-options');
  if (kind && options) {
    const toggle = () => {
      options.hidden = kind.value !== 'video';
      options.querySelectorAll('input').forEach(input => { input.disabled = options.hidden; });
    };
    kind.addEventListener('change', toggle); toggle();
  }
})();
