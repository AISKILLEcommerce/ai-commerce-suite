const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../app/static/studio.js'), 'utf8');

// Exercise the actual shared submit handler without a browser or new dependencies.
function harness(respond, prompt=false) {
  const events = {}, windowEvents = {}, calls = [];
  function node() { return {dataset:{},attrs:{},hidden:false,textContent:'',value:'',disabled:false,
    childNodes:[],setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];},
    addEventListener(){},focus(){this.focused=true;},remove(){},replaceChildren(...v){this.childNodes=v;}}; }
  class Form { constructor(){
    Object.assign(this,node(),{id:'create-batch',method:'post',action:'http://127.0.0.1:8000/batches',
      values:{product_id:'1',script_formula:'de_scenario_v1',speech:'Mein Text.'},
      elements:{count:{value:'3'},unit_cost:{value:'1'},budget:{value:'10'}}});
    this.reportValidity=()=>true;
    this.querySelector=()=>this.feedback || null;
    this.querySelectorAll=()=>[preview,create];
    this.append=x=>{this.feedback=x;};
    this.hasAttribute=()=>false;
  }}
  const preview=Object.assign(node(),{name:'preview',value:'1',formAction:'http://127.0.0.1:8000/api/script-preview'});
  const create=Object.assign(node(),{name:'',value:''});
  const form=new Form();
  if (prompt) { form.id='prompt-editor';form.elements.revision={value:'2'};form.values.revision='2'; }
  const controls=Object.fromEntries(['formula-preview','formula-copy','formula-preview-status',
    'estimate-count','estimate-cost','estimate-budget','budget-hint'].map(k=>['#'+k,node()]));
  controls['#formula-preview'].hidden=true;
  controls['#create-batch']=form;
  controls['meta[name="csrf-token"]']={content:'test-csrf'};
  const document={hidden:false,querySelector:s=>controls[s]||null,querySelectorAll:()=>[],
    addEventListener:(k,fn)=>events[k]=fn,createElement:()=>node()};
  class FormData {
    constructor(f){this.values={...f.values};}
    set(k,v){this.values[k]=v;} append(k,v){this.values[k]=v;} get(k){return this.values[k];}
  }
  const location={search:'',href:'http://127.0.0.1:8000/batches/new'};
  vm.runInNewContext(source,{document,window:{addEventListener:(k,fn)=>windowEvents[k]=fn},
    HTMLFormElement:Form,FormData,File:class{},URLSearchParams,URL,
    location,history:{replaceState(){}},sessionStorage:{getItem:()=>null,setItem(){}},
    setTimeout:()=>0,clearTimeout(){},fetch:async(url,config)=>{
      calls.push({url,config});return respond(url,config);
    }});
  const input=()=>events.input({target:{closest:()=>form}});
  const submit=(button=preview)=>events.submit({target:form,submitter:button,preventDefault(){}});
  return {form,preview,create,controls,calls,input,submit,location,windowEvents};
}
const ok=()=>({ok:true,json:async()=>({script:{copy_text:'四部分脚本草稿'}})});

test('two-input generation locks name and image until response then restores controls',async()=>{
  let finish;const h=harness(()=>new Promise(resolve=>{finish=resolve;}));
  h.form.id='prompt-quick';const name={disabled:false},image={disabled:false};
  h.form.querySelectorAll=selector=>selector.startsWith('input:')?[name,image]:[h.preview,h.create];
  const pending=h.submit(h.create);await Promise.resolve();
  assert.equal(name.disabled,true);assert.equal(image.disabled,true);
  assert.match(h.create.textContent,/看图生成/);
  await h.submit(h.create);assert.equal(h.calls.length,1);
  finish({ok:true,headers:{get:()=>null},url:'http://127.0.0.1:8000/prompts/result'});await pending;
  assert.equal(name.disabled,false);assert.equal(image.disabled,false);
  assert.equal(h.location.href,'http://127.0.0.1:8000/prompts/result');
});

test('prompt editing during AI request keeps input and adopts the saved server revision',async()=>{
  let finish;
  const h=harness(()=>new Promise(resolve=>{finish=resolve;}),true);
  h.input();const pending=h.submit(h.create);await Promise.resolve();
  h.form.values.speech='Unsaved new sentence.';h.input();
  finish({ok:true,headers:{get:k=>k==='X-Prompt-Revision'?'4':null},url:'http://127.0.0.1:8000/prompts/one'});
  await pending;
  assert.equal(h.form.elements.revision.value,'4');
  assert.equal(h.form.values.speech,'Unsaved new sentence.');
  assert.match(h.form.feedback.textContent,/输入有修改/);
  assert.equal(h.location.href,'http://127.0.0.1:8000/batches/new');
  assert.equal(h.calls.length,1);
});

test('AI error after saving preserves text and updates the revision for the next manual save',async()=>{
  const h=harness(async()=>({ok:false,headers:{get:k=>k==='X-Prompt-Revision'?'3':'application/json'},
    json:async()=>({detail:'AI未得到可用结果，已有草稿已保存。'})}),true);
  await h.submit(h.create);
  assert.equal(h.form.elements.revision.value,'3');
  assert.equal(h.form.values.speech,'Mein Text.');
  assert.match(h.form.feedback.textContent,/已有草稿已保存/);
  assert.equal(h.create.disabled,false);
});

test('preview uses its own endpoint, keeps the draft dirty and restores buttons',async()=>{
  const h=harness(ok);h.input();await h.submit();
  assert.equal(h.calls.length,1);
  assert.equal(h.calls[0].url,'http://127.0.0.1:8000/api/script-preview');
  assert.equal(h.calls[0].config.body.values.speech,'Mein Text.');
  assert.equal(h.calls[0].config.headers['X-CSRF-Token'],'test-csrf');
  assert.equal(h.controls['#formula-copy'].value,'四部分脚本草稿');
  assert.equal(h.controls['#formula-preview'].hidden,false);
  assert.equal(h.location.href,'http://127.0.0.1:8000/batches/new');
  assert.equal(h.preview.disabled,false);
  assert.equal(h.form.dataset.pending,undefined);
  const unload={preventDefault(){this.prevented=true;}};
  h.windowEvents.beforeunload(unload);assert.equal(unload.prevented,true);
  h.input();assert.equal(h.controls['#formula-preview'].hidden,true);
});

test('a second click does not duplicate a pending request and edited inputs reject stale preview',async()=>{
  let finish;
  const h=harness(()=>new Promise(resolve=>{finish=resolve;}));h.input();
  const pending=h.submit();await Promise.resolve();
  assert.equal(h.preview.disabled,true);await h.submit();assert.equal(h.calls.length,1);
  h.form.values.speech='Neuer Text.';h.input();finish(ok());await pending;
  assert.equal(h.controls['#formula-preview'].hidden,true);
  assert.match(h.form.feedback.textContent,/输入已改变/);
  assert.equal(h.form.values.speech,'Neuer Text.');
});

test('validation errors retain inputs and expose a focusable message',async()=>{
  const h=harness(()=>({ok:false,headers:{get:()=> 'application/json'},json:async()=>({detail:'请缩短口播'})}));
  await h.submit();assert.equal(h.form.values.speech,'Mein Text.');
  assert.equal(h.form.feedback.textContent,'请缩短口播');
  assert.equal(h.form.feedback.attrs.role,'alert');assert.equal(h.form.feedback.focused,true);
  assert.equal(h.preview.disabled,false);
});

test('creating a task still uses the original task endpoint and navigates to its result',async()=>{
  const h=harness(()=>({ok:true,url:'http://127.0.0.1:8000/batches/99'}));
  h.input();await h.submit(h.create);
  assert.equal(h.calls[0].url,'http://127.0.0.1:8000/batches');
  assert.equal(h.location.href,'http://127.0.0.1:8000/batches/99');
});
