(() => {
  const form=document.getElementById('create-batch'), panel=document.getElementById('type-distribution');
  if(!form || !panel)return;
  const count=form.elements.count, inputs=[...panel.querySelectorAll('[data-distribution-count]')];
  let updating=false;
  function update(){
    if(updating)return;updating=true;
    let sum=0;
    for(const input of inputs){
      const check=input.closest('label').querySelector('[data-type-select]');
      if(check){check.checked=Number(input.value)>0;input.min='0';}
      sum+=Number(input.value)||0;
    }
    if(form.dataset.promptDraft){count.value=sum;document.getElementById('distribution-total').value=sum;}
    const valid=sum===Number(count.value) && sum>=1 && sum<=100;
    count.setCustomValidity(valid?'':'类型分配合计必须等于视频总数（1至100条）');
    inputs[0]?.setCustomValidity(valid?'':'请核对视频类型数量分布');
    document.getElementById('distribution-feedback').textContent=`已分配 ${sum} / ${count.value} 条${valid?'，可以创建':'，请调整各类型数量'}`;
    count.dispatchEvent(new Event('input',{bubbles:true}));updating=false;
  }
  panel.addEventListener('input',update);
  panel.addEventListener('change',e=>{
    if(e.target.matches('[data-type-select]')){
      const input=e.target.closest('label').querySelector('[data-distribution-count]');
      input.value=e.target.checked?Math.max(1,Number(input.value)):0;
    }update();
  });
  count.addEventListener('input',update);update();
})();
