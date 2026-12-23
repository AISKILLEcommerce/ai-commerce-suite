// SSEU's self-hosted reference scene. No external requests, accounts or business API.
const root = document.documentElement;
root.classList.add('sseu-js');
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let app, paused = reduced.matches, initialized = false;
function sync() {
  if (app && initialized) {
    if (paused || document.hidden) app.core.ticker.pause();
    else app.core.ticker.play();
  }
  document.body.dataset.motion = paused ? 'paused' : 'playing';
  const button = document.getElementById('scene-motion');
  button.setAttribute('aria-pressed', String(paused));
  button.textContent = paused ? '播放背景动画' : '暂停背景动画';
}
window.SSEUScene = {toggle(){paused=!paused;sync();}, pause(){paused=true;sync();}};
reduced.addEventListener('change', event => {paused=event.matches;sync();});
document.addEventListener('visibilitychange', sync);
window.addEventListener('pagehide', () => { if (app && initialized) app.core.ticker.pause(); });
sync();
root.dataset.sceneStatus='loading';
try {
  const scene = await import('/static/sseu-scene/_astro/GlobalApp.single-page.js');
  app = scene.a;
  const layout = scene.G;
  layout.init();
  // Native scrolling keeps content available even when the visual ticker is paused.
  layout.scrollManager.lenis.options.smoothWheel=false;
  await app.init(document.getElementById('canvas-wrapper'), document.querySelector('#canvas-wrapper canvas'));
  app.state.emit(scene.E.ATTACH);
  app.state.emit(scene.E.RESIZE, app.tools.viewport.infos);
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  initialized=true;
  root.classList.add('scene-ready');root.dataset.sceneStatus='ready';
  sync();
} catch {
  root.dataset.sceneStatus='fallback';
  // Keep title, navigation and page content usable if WebGL or an asset is unavailable.
  if (app?.core?.ticker) app.core.ticker.pause();
  document.getElementById('canvas-wrapper').replaceChildren();
  paused=true;sync();
  document.getElementById('scene-motion').hidden=true;
}
