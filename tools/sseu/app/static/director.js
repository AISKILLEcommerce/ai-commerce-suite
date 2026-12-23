(() => {
  const form = document.querySelector('#director-edit');
  if (!form) return;
  if (!form.elements.video) {
    form.querySelectorAll('input,textarea').forEach(el => el.readOnly = true);
    return;
  }
  const video = form.elements.video, attach = form.elements.attach;
  function sync() {
    for (const opt of video.options) opt.disabled = attach.checked && opt.dataset.provider === 'haomao';
    if (video.selectedOptions[0]?.disabled) video.selectedIndex = -1;
  }
  attach.addEventListener('change', sync);
  sync();
  form.addEventListener('submit', event => {
    const act = event.submitter?.value, e = form.elements;
    let msg = '';
    if (act === 'video' && (!e.review.checked || !video.value || !e.unit.value)) msg='请确认审核，选择渠道并填写预留费用。';
    if (act === 'draw' && (!e.model.value.trim() || !e.paid.checked)) msg='请填写图片编辑模型 ID 并确认生图费用。';
    if (act === 'upload' && !e.board.files.length) msg='请先选择图片。';
    if (msg) { event.preventDefault(); event.stopPropagation(); window.alert(msg); }
  });
})();
