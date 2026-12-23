const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../app/static/ios-appearance.js'), 'utf8');

function harness(saved = '{}', denied = false) {
  const element = () => ({dataset:{},attrs:{},handlers:{},value:'',textContent:'',
    setAttribute(key,value){this.attrs[key]=value;},
    addEventListener(name,fn){this.handlers[name]=fn;},
    focus(){this.focused=true;},showModal(){this.open=true;}});
  const root = element();
  const controls = Object.fromEntries(['appearance-dialog','appearance-open','material-strength','material-value'].map(id=>[id,element()]));
  const themes = ['light','dark','system'].map(theme=>Object.assign(element(),{dataset:{appearanceTheme:theme}}));
  const media = {matches:false,addEventListener(name,fn){this.changed=fn;}};
  let ready, stored;
  const document = {documentElement:root,querySelectorAll(){return themes;},getElementById(id){return controls[id];},addEventListener(name,fn){ready=fn;}};
  vm.runInNewContext(source,{window:{matchMedia:()=>media},document,localStorage:{
    getItem(){if(denied)throw new Error('denied');return saved;},
    setItem(key,value){if(denied)throw new Error('denied');stored={key,value};}
  }});
  ready();
  return {root,controls,themes,media,stored:()=>stored};
}

test('valid saved preferences are applied before interaction and reflected in controls',()=>{
  const h=harness('{"theme":"dark","material":"solid"}');
  assert.equal(h.root.dataset.resolvedTheme,'dark');
  assert.equal(h.root.dataset.material,'solid');
  assert.equal(h.themes[1].attrs['aria-pressed'],'true');
  assert.equal(h.controls['material-strength'].value,'2');
  assert.equal(h.controls['material-strength'].attrs['aria-valuetext'],'清晰');
});

test('invalid storage content and blocked storage preserve a usable default interface',()=>{
  for (const value of ['broken json','null','{"theme":"unknown","material":"other"}']) {
    const h=harness(value);
    assert.equal(h.root.dataset.theme,'dark');
    assert.equal(h.root.dataset.material,'balanced');
  }
  const h=harness('{}',true);
  assert.doesNotThrow(()=>h.themes[1].handlers.click());
  assert.equal(h.root.dataset.resolvedTheme,'dark');
});

test('system appearance follows changes while an explicit theme stays selected',()=>{
  const h=harness('{"theme":"system"}');
  h.media.matches=true;h.media.changed();
  assert.equal(h.root.dataset.resolvedTheme,'dark');
  h.themes[0].handlers.click();
  assert.equal(h.root.dataset.resolvedTheme,'light');
  h.media.changed();
  assert.equal(h.root.dataset.resolvedTheme,'light');
  assert.equal(JSON.parse(h.stored().value).theme,'light');
});

test('keyboard range events persist material choice and keep its accessible value current',()=>{
  const h=harness();
  h.controls['material-strength'].value='0';
  h.controls['material-strength'].handlers.input();
  assert.equal(h.root.dataset.material,'clear');
  assert.equal(h.controls['material-value'].textContent,'清透');
  assert.equal(JSON.parse(h.stored().value).material,'clear');
  assert.equal(h.stored().key,'studio-appearance');
});

test('appearance dialog opens and restores the trigger focus on close',()=>{
  const h=harness();
  h.controls['appearance-open'].handlers.click();
  assert.equal(h.controls['appearance-dialog'].open,true);
  h.controls['appearance-dialog'].handlers.close();
  assert.equal(h.controls['appearance-open'].focused,true);
});
