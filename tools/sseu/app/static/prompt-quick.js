(() => {
  'use strict';
  const input = document.getElementById('quick-image');
  const preview = document.getElementById('quick-image-preview');
  if (!input || !preview) return;
  let version = 0;
  const form=input.form;
  if(form)form.addEventListener('submit',()=>{
    const id=form.elements.request_id.value;
    let status=document.getElementById('quick-retry-status');
    if(!status){status=document.createElement('p');status.id='quick-retry-status';status.setAttribute('role','status');form.append(status);}
    const poll=async()=>{
      if(form.getAttribute('aria-busy')!=='true')return;
      try{
        const response=await fetch('/prompts/'+id+'/status',{cache:'no-store'});
        if(response.ok){const value=await response.json();const run=value.retry;
          if(run)status.textContent=`已尝试 ${run.attempts}/3 次（首次＋最多2次重试） · ${run.state==='waiting'?'等待自动重试':run.state==='paused'?'已暂停':run.state==='completed'?'已完成':'正在创作'} · 已接收 ${value.diagnostics?.content_chars || 0} 字符`;
        }
      }catch{}
      setTimeout(poll,2000);
    };setTimeout(poll,1500);
  });
  input.addEventListener('change', () => {
    const current = ++version;
    const files=[...input.files];preview.replaceChildren();preview.hidden=true;
    const error=files.length>5?'最多上传5张参考图':files.some(f=>f.size>5*1024*1024)?'每张参考图最大5MB':files.some(f=>!/^image\/(jpeg|png|webp)$/.test(f.type))?'请选择JPEG、PNG或WebP图片':'';
    input.setCustomValidity(error);if(error){input.reportValidity();return;}
    for(const [i,file] of files.entries()){
      const img=document.createElement('img');img.alt=`${i===0?'主图':'参考图'+(i+1)}：${file.name}`;preview.append(img);
      const reader=new FileReader();reader.addEventListener('load',()=>{if(version===current){img.src=reader.result;preview.hidden=false;}});reader.readAsDataURL(file);
    }
  });
})();
