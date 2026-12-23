(() => {
  'use strict';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const hero = document.querySelector('.hero');
  const tools = document.querySelector('.tool-downloads');
  const cta = document.querySelector('.experience-cta');
  const docs = document.querySelector('.api-doc-link');
  let scheduled = false;
  function update() {
    scheduled = false;
    const height = innerHeight || 1;
    const scroll = scrollY / height;
    const exit = Math.min(1, Math.max(0, (scroll - .22) / .55));
    tools.style.setProperty('--tools-exit-opacity', String(1-exit));
    tools.style.setProperty('--tools-exit-y', `${exit*60}px`);
    tools.inert = exit >= .98;
    const compact = scroll > .7;
    document.body.classList.toggle('landing-scrolled', compact);
    if (compact) {
      cta.classList.add('sseu-cta-compact');docs.classList.add('sseu-doc-compact');
    } else {
      cta.classList.remove('sseu-cta-compact');docs.classList.remove('sseu-doc-compact');
    }
  }
  const schedule = () => {if(!scheduled){scheduled=true;requestAnimationFrame(update);}};
  addEventListener('scroll',schedule,{passive:true});addEventListener('resize',schedule);
  reduced.addEventListener('change',schedule);update();
  document.getElementById('scene-motion').addEventListener('click',()=>window.SSEUScene?.toggle());
  const dialog = document.getElementById('landing-preview');
  let trigger;
  document.querySelectorAll('[data-full-src]').forEach(button => button.addEventListener('click',()=>{
    trigger=button;
    const image=dialog.querySelector('img');image.src=button.dataset.fullSrc;
    image.alt=button.querySelector('img').alt;
    dialog.showModal();
  }));
  dialog.addEventListener('close',()=>trigger?.focus());
})();
