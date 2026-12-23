chrome.runtime.onMessage.addListener((m,s,reply)=>{if(m?.namespace==='amz-review-v1'&&m.action==='tabIdentity'&&s.tab?.id!=null)reply({id:s.tab.id});});
