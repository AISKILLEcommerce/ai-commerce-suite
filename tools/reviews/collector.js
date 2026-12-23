(() => {
  'use strict';
  if (globalThis.__TK_COMMENT_COLLECTOR_V1__) return;
  globalThis.__TK_COMMENT_COLLECTOR_V1__ = true;
  const MARK = '[data-e2e="comment-level-1"],[data-e2e="comment-level-2"]';
  const LIST = '[data-e2e="comment-list"],[data-e2e="search-comment-container"],[class*="DivCommentListContainer"],[class*="DivCommentList"]';
  const ITEM = '[class*="DivCommentItemContainer"],[class*="DivCommentItemWrapper"],[class*="DivReplyItem"],[data-comment-id]';
  const KEY = 'tkc_last_v1';
  const sleep = ms => new Promise(r=>setTimeout(r,ms));
  const clean = s => String(s||'').replace(/\u200b/g,'').replace(/\s+/g,' ').trim();
  const visible = e => !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden' && !e.closest('[hidden],[aria-hidden="true"]');
  const q = (e,s) => e?.querySelector(s);
  const txt = e => clean(e?.innerText || e?.textContent);
  function video() {
    const m = location.pathname.match(/^\/@([^/]+)\/(?:video|photo)\/(\d+)/);
    return m ? {id:m[2], author:m[1], url:location.origin+location.pathname.replace(/\/$/,'')} : null;
  }
  function count(s) {
    s=clean(s).toUpperCase();
    const m=s.match(/^(\d[\d.,\s]*)([KMB万萬千])?$/); if(!m) return null;
    let n=m[1].replace(/\s/g,''); const unit=m[2];
    if(unit) n=n.replace(',','.'); else n=n.replace(/[,.]/g,'');
    const v=Number(n)*({K:1000,M:1000000,B:1000000000,'万':10000,'萬':10000,'千':1000}[unit]||1);
    return Number.isFinite(v)?Math.round(v):null;
  }
  function hash(s) { let a=2166136261,b=5381; for(let i=0;i<s.length;i++){a=Math.imul(a^s.charCodeAt(i),16777619);b=Math.imul(b,33)^s.charCodeAt(i);} return (a>>>0).toString(36)+'-'+(b>>>0).toString(36); }
  function marks(root) { return [...root.querySelectorAll(MARK)].filter(e=>visible(e)&&!e.parentElement?.closest(MARK)); }
  function getRoot() {
    const all=[...document.querySelectorAll(LIST)].filter(visible);
    return all.find(e=>e.matches('[data-e2e="comment-list"]')&&q(e,MARK)) || all.find(e=>e.matches('[class*="DivCommentListContainer"],[class*="DivCommentList"]')&&q(e,MARK)) || all.find(e=>q(e,MARK)) || all[0] || (()=>{const m=[...document.querySelectorAll(MARK)].find(visible); if(!m)return null; let p=m.parentElement;for(let i=0;p&&i<9;i++,p=p.parentElement){if(p.querySelectorAll('[data-e2e="comment-level-1"]').length>1)return p;}return null;})();
  }
  function scopeFor(m,root) {
    let p=m, best=m;
    while(p && p!==root && p!==document.body) {
      if(marks(p).filter(x=>x!==m).length) break;
      best=p;
      if(p.matches(ITEM)) return p;
      p=p.parentElement;
    }
    return best;
  }
  function commentText(m) {
    const p=m.matches('p,span')?m:q(m,'[class*="PCommentText"],p');
    const node=p||m; const clone=node.cloneNode(true);
    clone.querySelectorAll('button,[role="button"],script,style,[data-e2e*="username"]').forEach(e=>e.remove());
    return clean(clone.textContent);
  }
  function nativeId(m,scope) {
    const nearest=m.closest('[data-comment-id],[data-cid]');
    for(const el of [m,scope,nearest&&scope.contains(nearest)?nearest:null]) {
      const id=el?.getAttribute('data-comment-id')||el?.getAttribute('data-cid'); if(id&&/^\d{5,}$/.test(id))return id;
    }
    return '';
  }
  const EXPAND = /(?:view|show|see|load)\s*(?:\d[\d., ]*\s*)?(?:(?:more|all)\s*)?(?:repl(?:y|ies)|responses)|(?:view|show|see|load)\s+(?:\d+\s+)?more|(?:\d+\s+)?(?:weitere\s+)?antwort(?:en)?\s*(?:anzeigen|ansehen|einblenden|laden)|(?:mehr|weitere|alle)\s+antworten|(?:anzeigen|ansehen)\s+\d*\s*antworten|(?:查看|展开|顯示|显示|檢視|加载|載入)(?:\s*\d+\s*)?(?:条|條|則|更多)?\s*(?:回[复覆]|回复|回覆)|(?:ver|mostrar)\s*(?:\d+\s*)?(?:m[aá]s\s*)?(?:respuestas|respostas)|(?:voir|afficher)\s*(?:\d+\s*)?(?:plus de\s*)?r[ée]ponses/i;
  const HIDE = /hide|collapse|ausblenden|verbergen|收起|隱藏|隐藏|ocultar|masquer/i;
  function expandLabel(e){return clean(e.getAttribute('aria-label')||txt(e));}
  function expandButtons(root) {
    const arr=[...root.querySelectorAll('button,[role="button"],[class*="DivViewRepliesContainer"],[data-e2e*="view-repl"],[class*="PReplyAction"],p,span')].filter(e=>{if(!visible(e)||e.closest(MARK))return false;const s=expandLabel(e);return s.length<100&&EXPAND.test(s)&&!HIDE.test(s);});
    return arr.filter(e=>!arr.some(other=>other!==e&&e.contains(other)&&other.matches('button,[role="button"]'))).filter(e=>!arr.some(other=>other!==e&&other.contains(e)&&other.matches('button,[role="button"],[class*="DivViewRepliesContainer"], [data-e2e*="view-repl"]'))).filter((e,i,a)=>!a.slice(0,i).some(x=>x.contains(e)||e.contains(x)));
  }
  function getScroll(root){let p=marks(root)[0]?.parentElement||root;while(p&&p!==document.body){const s=getComputedStyle(p);if(/auto|scroll|overlay/.test(s.overflowY)&&p.clientHeight>50)return p;p=p.parentElement;}return document.scrollingElement;}
  function guard(){for(const d of document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="Captcha"],[id*="captcha"]')){if(!visible(d))continue; if(/captcha|verify (?:to continue|you are|your identity)|security verification|sicherheitsüberprüfung|验证码|安全验证|滑块验证|log in to (?:continue|view)|anmelden, um|登录后查看/i.test(txt(d)+' '+d.id+' '+String(d.className)))return true;}return false;}
  let state={status:'idle',reason:'',video:null,rows:[],expected:null,round:0,options:null,startedAt:null,finishedAt:null};
  let map=new Map(), token=0, attempts=new WeakMap(), stop=false;
  function snapshot(){return {...state,rows:[...map.values()]};}
  function save(){try{chrome.storage.local.set({[KEY]:snapshot()}).catch(()=>{});}catch{}}
  function readExpected(){for(const e of document.querySelectorAll('[data-e2e="browse-comment-count"],[data-e2e="comment-count"],[data-e2e="comment-count-title"]')){if(visible(e)){const n=count(txt(e));if(n!==null)return n;}}return null;}
  function scan(root){
    const nodes=marks(root);let parent=null;
    for(const m of nodes){
      if(map.size>=state.options.limit)break;
      const level=m.getAttribute('data-e2e')==='comment-level-1'?1:2;
      if(level===2&&!state.options.replies)continue;
      const scope=scopeFor(m,root);
      const text=commentText(m);
      const body=m.matches('p,span')?m:(q(m,'[class*="PCommentText"],p')||m);
      let media=body.querySelectorAll('img:not([class*="Avatar"])').length;
      if(!media){const mediaNodes=scope.querySelectorAll('[data-e2e*="comment-image"],[class*="CommentImage"],[class*="CommentPhoto"]');media=[...mediaNodes].filter(e=>e.matches('img')||q(e,'img')).length;}
      if(!text&&!media)continue;
      const authorEl=q(scope,'[data-e2e="comment-username"],[data-e2e="comment-user-name"],a[href^="/@"],[class*="CommentUserName"],[class*="CommentUsername"]');
      const author=txt(authorEl);const href=authorEl?.closest('a')?.getAttribute('href')||q(authorEl,'a')?.getAttribute('href')||'';
      const dateEl=q(scope,'time,[data-e2e="comment-time"],[data-e2e="comment-date"],[class*="CommentTime"],[class*="CommentSubContent"] span:first-child,[class*="CommentSubContent"] span');
      let date=txt(dateEl);if(/^(reply|antworten|回复|回覆)$/i.test(date))date='';
      const likeEl=q(scope,'[data-e2e="comment-like-count"],[data-e2e="comment-digg-count"],[class*="DivLikeContainer"] span,[class*="SpanLikeCount"]');
      const likeText=txt(likeEl);const likeCount=count(likeText);
      const id=nativeId(m,scope);
      const parentKey=level===2?parent:null;
      const localKey=id?'c_'+id:'local_'+hash([state.video.id,level,parentKey||'',href||author,text,media,date].join('\u001f'));
      if(level===1)parent=localKey;
      const old=map.get(localKey);
      let replyCount=old?.reply_count??null;
      if(level===1){const group=m.closest('[class*="DivCommentItemWrapper"]')||scope.parentElement||scope; const controls=expandButtons(group).filter(e=>{const preceding=marks(group).filter(x=>x.getAttribute('data-e2e')==='comment-level-1'&&(x.compareDocumentPosition(e)&Node.DOCUMENT_POSITION_FOLLOWING));return preceding.at(-1)===m;}); const val=expandLabel(controls[0]||document.createElement('span')).match(/\d[\d.,]*/);if(val&&replyCount===null)replyCount=count(val[0]);}
      map.set(localKey,{video_id:state.video.id,video_url:state.video.url,record_id:localKey,platform_comment_id:id||null,parent_record_id:parentKey,level,comment_text:text,likes:likeCount??old?.likes??null,likes_display:likeText||old?.likes_display||'',reply_count:replyCount,posted_display:date,has_image:media>0,author_display:state.options.authors?author:'',captured_at:old?.captured_at||new Date().toISOString()});
    }
  }
  async function run(my){
    let stagnant=0, empty=0;const maxRounds=240;let root=null;
    try{
      for(let round=1;round<=maxRounds;round++){
        if(my!==token)return;if(stop){finish('stopped','已手动停止；保留已采集数据');return;}
        if(video()?.id!==state.video.id){finish('stopped','视频已切换；为防止混入其他视频已停止');return;}
        if(guard()){finish('blocked','出现登录或安全验证提示；请手动处理后再启动');return;}
        root=getRoot();state.round=round;state.expected=readExpected()??state.expected;
        if(!root||!marks(root).length){empty++;if(empty>=5){finish('partial','没有识别到评论；请打开评论区，或检查是否为空/受限/页面改版');return;}await sleep(state.options.delay);continue;}
        empty=0;const before=map.size;scan(root);let clicked=0;
        if(state.options.replies&&map.size<state.options.limit){
          const btns=expandButtons(root);
          for(const b of btns.slice(0,60)){
            if(stop||my!==token||video()?.id!==state.video.id||guard()||map.size>=state.options.limit)break;
            if(!b.isConnected||!visible(b))continue;const signature=expandLabel(b);const prev=attempts.get(b);if(prev?.label===signature&&prev.n>=2)continue;
            attempts.set(b,{label:signature,n:prev?.label===signature?prev.n+1:1});b.click();clicked++;await sleep(state.options.delay);const nowRoot=getRoot();if(nowRoot&&video()?.id===state.video.id&&!guard()&&!stop){root=nowRoot;scan(root);save();}if(clicked>=5)break;
          }
        }
        if(my!==token)return;if(stop){finish('stopped','已手动停止；保留已采集数据');return;}
        if(video()?.id!==state.video.id||guard())continue;
        if(map.size>=state.options.limit){finish('limit','达到设置的条数上限；不代表全部评论');return;}
        const sc=getScroll(root);const oldTop=sc.scrollTop;const max=Math.max(0,sc.scrollHeight-sc.clientHeight);
        sc.scrollTop=Math.min(max,oldTop+Math.max(180,Math.floor(sc.clientHeight*.8)));
        const moved=Math.abs(sc.scrollTop-oldTop)>2;
        stagnant=map.size===before&&!moved&&!clicked?stagnant+1:0;save();
        if(stagnant>=5){finish('done','连续 5 轮没有新评论或可展开回复；仅代表当前页面可取得的结果');return;}
        await sleep(state.options.delay);
      }
      finish('partial','已达到安全轮次上限；可导出已采集数据');
    }catch(e){finish('partial','采集异常：'+String(e.message||e));}
  }
  function finish(status,reason){state.status=status;state.reason=reason;state.finishedAt=new Date().toISOString();save();}
  function start(options){
    if(state.status==='running')return {ok:false,error:'当前任务仍在采集'};
    const v=video();if(!v)return {ok:false,error:'请打开 TikTok 单条视频详情页'};
    const limit=Math.min(3000,Math.max(1,Math.floor(Number(options?.limit)||500)));
    state={status:'running',reason:'',video:v,rows:[],expected:readExpected(),round:0,options:{limit,delay:Math.min(5000,Math.max(1200,Number(options?.delay)||1600)),replies:options?.replies!==false,authors:options?.authors===true},startedAt:new Date().toISOString(),finishedAt:null};
    map=new Map();attempts=new WeakMap();stop=false;save();run(++token);return {ok:true};
  }
  chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
    if(!msg||msg.namespace!=='tkc-v1')return;
    if(msg.action==='start')reply(start(msg.options));
    else if(msg.action==='stop'){stop=true;reply({ok:true});}
    else if(msg.action==='status')reply({ok:true,state:snapshot(),currentVideo:video()});
  });
})();
