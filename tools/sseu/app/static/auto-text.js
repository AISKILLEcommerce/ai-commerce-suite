(() => {
  const form=document.getElementById('create-batch'),model=document.getElementById('text-model-choice');
  if(!form || !model)return;
  function update(){
    const real=model.selectedOptions[0]?.dataset.provider==='flu';
    const help=document.getElementById('auto-text-help');if(help)help.hidden=!real;
    const consent=form.elements.auto_text_confirmed;
    if(consent){consent.required=real;consent.disabled=!real;}
    for(const id of ['legacy-script-options','legacy-expression-options']){const node=document.getElementById(id);if(node)node.hidden=real;}
    if(real){form.elements.duration.value=15;form.elements.aspect.value='9:16';form.elements.country.value='DE';form.elements.language.value='de';}
    for(const name of ['duration','country','language'])form.elements[name].readOnly=real;
    form.elements.aspect.dispatchEvent(new Event('change',{bubbles:true}));
  }
  model.addEventListener('change',update);update();
})();
