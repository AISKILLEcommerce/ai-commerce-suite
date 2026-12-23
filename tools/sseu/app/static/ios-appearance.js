(() => {
  'use strict';
  const root = document.documentElement;
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  let theme = 'dark', material = 'balanced';
  try {
    const saved = JSON.parse(localStorage.getItem('studio-appearance') || '{}');
    if (['light', 'dark', 'system'].includes(saved.theme)) theme = saved.theme;
    if (['clear', 'balanced', 'solid'].includes(saved.material)) material = saved.material;
  } catch { /* Unavailable or invalid storage must not stop the application. */ }
  const apply = () => {
    root.dataset.theme = theme;
    root.dataset.resolvedTheme = theme === 'system' ? (media.matches ? 'dark' : 'light') : theme;
    root.dataset.material = material;
  };
  const save = () => { try { localStorage.setItem('studio-appearance', JSON.stringify({theme, material})); } catch {} };
  apply();
  media.addEventListener('change', apply);
  document.addEventListener('DOMContentLoaded', () => {
    const dialog = document.getElementById('appearance-dialog');
    const trigger = document.getElementById('appearance-open');
    const range = document.getElementById('material-strength');
    const names = {clear: '清透', balanced: '标准', solid: '清晰'};
    const refresh = () => {
      document.querySelectorAll('[data-appearance-theme]').forEach(button => {
        button.setAttribute('aria-pressed', String(button.dataset.appearanceTheme === theme));
      });
      range.value = String(['clear','balanced','solid'].indexOf(material));
      range.setAttribute('aria-valuetext', names[material]);
      document.getElementById('material-value').textContent = names[material];
    };
    refresh();
    trigger.addEventListener('click', () => { dialog.showModal(); });
    dialog.addEventListener('close', () => trigger.focus());
    document.querySelectorAll('[data-appearance-theme]').forEach(button => button.addEventListener('click', () => {
      theme = button.dataset.appearanceTheme; apply(); refresh(); save();
    }));
    range.addEventListener('input', () => { material = ['clear','balanced','solid'][Number(range.value)]; apply(); refresh(); save(); });
  });
})();
