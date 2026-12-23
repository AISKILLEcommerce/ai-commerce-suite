const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../app/static/models-ui.js'),'utf8');

function control(value) {
  return {value,handlers:{},textContent:'',addEventListener(k,fn){this.handlers[k]=fn;}};
}
function select(options,value) {
  const node=Object.assign(control(value),{options});
  Object.defineProperty(node,'selectedOptions',{get(){return options.filter(x=>x.value===node.value);}});
  return node;
}
function taskHarness() {
  const item=(value,resolutions)=>({value,textContent:value,disabled:false,dataset:{resolutions}});
  const video=select([item('model-a','480p'),item('model-b','720p,1080p')],'model-a');
  const quality=select(['preview','480p','720p','1080p'].map(x=>item(x,'')),'720p');
  const text=select([item('text-a','')],'text-a');
  const aspect=select(['9:16','16:9','1:1'].map(x=>item(x,'')),'9:16'),duration=control('15');
  const nodes={'video-model-choice':video,'text-model-choice':text,'resolution-choice':quality,
    'create-batch':{elements:{aspect,duration}},'resolution-help':{firstChild:{textContent:''}},
    'selected-text-model':control(''),'selected-video-model':control(''),'selected-resolution':control('')};
  vm.runInNewContext(source,{document:{getElementById:id=>nodes[id]||null}});
  return {nodes,video,text,quality,aspect,duration};
}

test('model selection limits supported qualities and updates the actual output dimensions',()=>{
  const h=taskHarness();
  assert.equal(h.quality.value,'480p');
  assert.equal(h.quality.options.find(x=>x.value==='1080p').disabled,true);
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/480 × 854/);
  h.video.value='model-b';h.video.handlers.change();
  assert.equal(h.quality.value,'720p');
  assert.equal(h.quality.options.find(x=>x.value==='480p').disabled,true);
  h.quality.value='1080p';h.aspect.value='16:9';h.aspect.handlers.change();
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/1920 × 1080/);
  assert.equal(h.nodes['selected-video-model'].textContent,'model-b');
  assert.equal(h.nodes['selected-text-model'].textContent,'text-a');
  assert.equal(h.nodes['selected-resolution'].textContent,'1080p');
});

test('a missing runnable model gives an empty required quality instead of keeping a stale choice',()=>{
  const h=taskHarness();h.video.value='missing';h.video.handlers.change();
  assert.equal(h.quality.value,'');
  assert.equal(h.quality.options.every(x=>x.disabled),true);
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/暂无可运行视频模型/);
});

test('H3 selects native 768P and describes the real short edge without inventing a long edge',()=>{
  const h=taskHarness();
  h.video.options.push({value:'h3',textContent:'MiniMax H3',disabled:false,dataset:{resolutions:'768p'}});
  h.quality.options.push({value:'768p',textContent:'768P',disabled:false,dataset:{resolutions:''}});
  h.video.value='h3';h.video.handlers.change();
  assert.equal(h.quality.value,'768p');
  assert.equal(h.quality.options.filter(x=>!x.disabled).length,1);
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/短边 768/);
  assert.doesNotMatch(h.nodes['resolution-help'].firstChild.textContent,/1360/);
});

test('text profiles hide and disable video-only controls without changing stored checkbox choices',()=>{
  const kind=control('text'), inputs=[{disabled:false,checked:true},{disabled:false,checked:false}];
  const group={hidden:false,querySelectorAll:()=>inputs};
  vm.runInNewContext(source,{document:{getElementById:id=>({'profile-kind':kind,'video-profile-options':group}[id]||null)}});
  assert.equal(group.hidden,true);assert.equal(inputs.every(x=>x.disabled),true);
  kind.value='video';kind.handlers.change();
  assert.equal(group.hidden,false);assert.equal(inputs.every(x=>!x.disabled),true);
  assert.deepEqual(inputs.map(x=>x.checked),[true,false]);
});

test('RK uses its actual qualities, fixes portrait and restores other models when switched',()=>{
  const h=taskHarness();
  h.video.options.push({value:'rk',textContent:'RK H3',disabled:false,dataset:{resolutions:'480p,768p,1080p',model:'rk-re-minimax-h3',provider:'mili'}});
  h.quality.options.push({value:'768p',textContent:'768P',disabled:false,dataset:{}});
  h.quality.value='720p';h.aspect.value='16:9';h.video.value='rk';h.video.handlers.change();
  assert.equal(h.quality.value,'768p');assert.equal(h.aspect.value,'9:16');
  assert.deepEqual(h.aspect.options.filter(x=>!x.disabled).map(x=>x.value),['9:16']);
  assert.equal(h.duration.min,'5');assert.equal(h.duration.max,'20');assert.equal(h.duration.step,'1');
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/1–5 张/);
  h.quality.value='1080p';h.quality.handlers.change();
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/0.06/);
  h.video.value='model-b';h.video.handlers.change();
  assert.equal(h.aspect.options.every(x=>!x.disabled),true);
  assert.equal(h.duration.min,'1');assert.equal(h.duration.max,'60');
});

test('ReelBox uses the live catalog model, fixed native canvas and its own accounting help',()=>{
  const h=taskHarness();
  h.video.options.push({value:'rb',textContent:'ReelBox 15秒竖屏',disabled:false,dataset:{resolutions:'768p',model:'standard_portrait',provider:'reelbox'}});
  h.quality.options.push({value:'768p',textContent:'768P',disabled:false,dataset:{}});
  h.video.value='rb';h.aspect.value='16:9';h.video.handlers.change();
  assert.equal(h.quality.value,'768p');assert.equal(h.aspect.value,'9:16');
  assert.equal(h.duration.min,'2');assert.equal(h.duration.max,'15');
  assert.deepEqual(h.aspect.options.filter(x=>!x.disabled).map(x=>x.value),['9:16']);
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/768 × 1344/);
  assert.match(h.nodes['resolution-help'].firstChild.textContent,/卡密次数/);
  assert.doesNotMatch(h.nodes['resolution-help'].firstChild.textContent,/0.04|1360/);
});
