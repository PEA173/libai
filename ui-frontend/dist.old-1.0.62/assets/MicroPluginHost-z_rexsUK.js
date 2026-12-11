import{ea as F,cr as B,aB as W,dY as J}from"./main-v_w75e4V.js";import{d as m}from"./vendor-react-5GkquJaK.js";import{a as L}from"./vendor-antd-8GhIlOu3.js";const U="allow-scripts",x=20,X=3,G=`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:;" />`;function K(c,S){let g=c;for(const[u,p]of Object.entries(S)){if(u==="index.html"||u==="manifest.json")continue;const d=u.replace(/[.*+?^${}()|[\]\\]/g,"\\$&");if(u.endsWith(".css")){const r=new RegExp(`<link\\b[^>]*href=["'](?:\\.\\/)?${d}["'][^>]*>`,"gi");g=g.replace(r,()=>`<style>
${p}
</style>`)}else if(u.endsWith(".js")){const r=new RegExp(`<script\\b[^>]*src=["'](?:\\.\\/)?${d}["'][^>]*>\\s*<\/script>`,"gi");g=g.replace(r,()=>`<script>
${p}
<\/script>`)}}return g}function V(c,S,g,u){const p=K(c,S),d=JSON.stringify(u||null).replace(/</g,"\\u003c").replace(/>/g,"\\u003e").replace(/\u2028/g,"\\u2028").replace(/\u2029/g,"\\u2029"),r=JSON.stringify(g),w=`${G}<script>
(function(){
  try { Object.defineProperty(window, '__LIBAI_CONTEXT__', { value: Object.freeze(${d}), writable: false, configurable: false }); } catch (e) { console.warn('[sandbox] ctx failed', e); }
  var NONCE = ${r};
  var _pending = {};
  var _seq = 0;
  var origErr = console.error;
  function postRuntime(level, msg) {
    try { parent.postMessage({ __libaiPluginRuntime: true, nonce: NONCE, level: level, message: String(msg || '') }, '*'); } catch (err) { if (origErr) origErr.call(console, err); }
  }
  console.error = function () {
    try { postRuntime('error', Array.prototype.slice.call(arguments).join(' ')); } catch (err) { if (origErr) origErr.call(console, err); }
    return origErr.apply(console, arguments);
  };
  window.addEventListener('error', function (ev) {
    postRuntime('error', (ev && ev.message ? ev.message : 'Script error') + (ev && ev.lineno ? ' (line ' + ev.lineno + ')' : ''));
  });
  window.addEventListener('unhandledrejection', function (ev) {
    var reason = ev && ev.reason;
    postRuntime('error', 'Promise rejected: ' + (reason && reason.message ? reason.message : String(reason || 'unknown')));
  });
  function rpc(method, args) {
    return new Promise(function (resolve, reject) {
      var reqId = 'r_' + (++_seq) + '_' + Date.now();
      _pending[reqId] = { resolve: resolve, reject: reject };
      try {
        parent.postMessage({ __libaiPluginRpc: true, nonce: NONCE, reqId: reqId, method: method, args: args || {} }, '*');
      } catch (err) {
        delete _pending[reqId];
        reject(err);
      }
    });
  }
  window.addEventListener('message', function (ev) {
    var d = ev && ev.data;
    if (!d || d.__libaiPluginRpcReply !== true || d.nonce !== NONCE) return;
    var p = _pending[d.reqId];
    if (!p) return;
    delete _pending[d.reqId];
    if (d.error) p.reject(new Error(d.error));
    else p.resolve(d.result);
  });
  try {
    Object.defineProperty(window, 'libai', {
      value: Object.freeze({
        novels: Object.freeze({ list: function () { return rpc('novels.list', {}); } }),
        storage: Object.freeze({
          get: function (key) { return rpc('storage.get', { key: String(key || '') }); },
          set: function (key, value) { return rpc('storage.set', { key: String(key || ''), value: value }); },
          remove: function (key) { return rpc('storage.remove', { key: String(key || '') }); }
        }),
        ai: Object.freeze({
          chat: function (opts) { return rpc('ai.chat', opts || {}); }
        }),
        ui: Object.freeze({
          toast: function (message) { return rpc('ui.toast', { message: String(message || '') }); },
          theme: function () { return rpc('ui.theme', {}); }
        }),
        clipboard: Object.freeze({
          write: function (text) { return rpc('clipboard.write', { text: String(text || '') }); }
        }),
        context: Object.freeze({
          book: Object.freeze({ read: function () { return rpc('context.book.read', {}); } }),
          chapter: Object.freeze({
            read: function (opts) { return rpc('context.chapter.read', opts || {}); },
            write: function (proposal) { return rpc('context.chapter.write', proposal || {}); }
          }),
          selection: Object.freeze({ read: function () { return rpc('context.selection.read', {}); } })
        })
      }),
      writable: false,
      configurable: false
    });
  } catch (e) { console.warn('[sandbox] libai bridge failed', e); }
})();
<\/script>`;return/<head[^>]*>/i.test(p)?p.replace(/<head[^>]*>/i,k=>`${k}
${w}`):`${w}
${p}`}const H=({pluginId:c,title:S,html:g,fileContents:u={},permissions:p=[],novelContext:d=null,contextHandlers:r,mode:w="installed",nonce:k,paused:b=!1,style:T,onRuntimeLog:j})=>{const{message:M}=L.useApp(),{novels:C}=F(),R=m.useRef(null),h=m.useRef(null),O=m.useRef({inFlight:!1,calls:0,failures:0}),v=m.useMemo(()=>k||`${c}_${Date.now()}_${Math.random().toString(36).slice(2,8)}`,[k,c]),N=m.useMemo(()=>`${w}_${c}_${Date.now()}_${Math.random().toString(36).slice(2,8)}`,[w,c]);m.useEffect(()=>(O.current={inFlight:!1,calls:0,failures:0},()=>{var o;(o=h.current)==null||o.abort(),h.current=null}),[N]),m.useEffect(()=>{var o;b&&((o=h.current)==null||o.abort(),h.current=null,O.current.inFlight=!1)},[b]),m.useEffect(()=>{const o=(y,l)=>{const _=new Date().toLocaleTimeString("zh-CN",{hour12:!1});j==null||j({level:y,message:l,time:_})},t=(y,l,_)=>{var $,E;try{(E=($=R.current)==null?void 0:$.contentWindow)==null||E.postMessage({__libaiPluginRpcReply:!0,nonce:v,reqId:y,result:l,error:_},"*")}catch(s){console.warn("[MicroPluginHost] RPC 回包失败:",s)}},A=w==="preview"?`libai_plugin_preview:${c}:`:`libai_plugin_data:${c}:`,I=async y=>{var _,$,E;if(!R.current||y.source!==R.current.contentWindow)return;const l=y.data;if(!(!l||l.nonce!==v)){if(l.__libaiPluginRuntime===!0){o(l.level==="warn"?"warn":"error",String(l.message||""));return}if(l.__libaiPluginRpc===!0){const s=String(l.method||""),i=l.args||{},n=String(l.reqId||"");if(b){t(n,null,"插件当前处于后台暂停状态，已中止请求");return}const z=new Set(p),f=e=>{if(z.has(e))return!0;const a=`插件未在 manifest.json 声明 ${e} 权限，已拒绝调用 ${s}`;return o("warn",a),t(n,null,a),!1};try{if(s==="novels.list"){if(!f("fs.read"))return;const e=(C||[]).map(a=>({id:a.id,title:a.title,description:a.description||""}));o("info",`window.libai.novels.list() -> ${e.length} 部作品`),t(n,{novels:e})}else if(s==="storage.get"){if(!f("storage"))return;const e=localStorage.getItem(`${A}${String(i.key||"")}`);t(n,e?JSON.parse(e):null)}else if(s==="storage.set"){if(!f("storage"))return;localStorage.setItem(`${A}${String(i.key||"")}`,JSON.stringify(i.value??null)),o("info",`storage.set(${String(i.key||"")})`),t(n,{ok:!0})}else if(s==="storage.remove"){if(!f("storage"))return;localStorage.removeItem(`${A}${String(i.key||"")}`),t(n,{ok:!0})}else if(s==="ui.toast"){if(!f("ui.toast"))return;M.info(String(i.message||"").slice(0,120)),t(n,{ok:!0})}else if(s==="ui.theme"){const e=document.documentElement.getAttribute("data-theme")==="dark";t(n,{dark:e})}else if(s==="clipboard.write"){if(!f("clipboard.write"))return;await navigator.clipboard.writeText(String(i.text||"")),t(n,{ok:!0})}else if(s==="context.book.read"){if(!f("context.book.read"))return;const e=r!=null&&r.getBook?await r.getBook():d;o("info","window.libai.context.book.read()"),t(n,e??null)}else if(s==="context.chapter.read"){if(!f("context.chapter.read"))return;if(!(r!=null&&r.getChapter)){t(n,null,"当前宿主槽位未提供章节上下文");return}const e=await r.getChapter({offset:typeof i.offset=="number"?i.offset:void 0,limit:typeof i.limit=="number"?i.limit:void 0});o("info","window.libai.context.chapter.read()"),t(n,e??null)}else if(s==="context.selection.read"){if(!f("context.selection.read"))return;if(!(r!=null&&r.getSelection)){t(n,null,"当前宿主槽位未提供划词上下文");return}const e=await r.getSelection();o("info","window.libai.context.selection.read()"),t(n,e??{text:""})}else if(s==="context.chapter.write"){if(!f("context.chapter.write"))return;if(!(r!=null&&r.proposeChapterWrite)){t(n,null,"当前宿主槽位不支持章节写回");return}const e=String(i.replacementText??i.text??"");if(!e.trim()){t(n,null,"提议写入的文本不能为空");return}const a=await r.proposeChapterWrite({mode:i.mode,targetText:typeof i.targetText=="string"?i.targetText:void 0,replacementText:e,reason:typeof i.reason=="string"?i.reason:void 0});o("info",`window.libai.context.chapter.write() -> ${a.applied?"已确认写回":"已取消"}`),t(n,a)}else if(s==="ai.chat"){if(!f("ai.chat"))return;const e=O.current;if(e.inFlight){t(n,null,"当前插件已有 AI 请求正在运行，请等待完成");return}if(e.failures>=X){t(n,null,"AI 调用连续失败 3 次已自动熔断，请检查模型配置后重试");return}if(e.calls>=x){t(n,null,`已达到单次挂载 AI 调用预算上限（${x} 次）`);return}e.inFlight=!0,e.calls+=1;const a=new AbortController;h.current=a;try{const P=await W.post(`/plugins/workbench/${encodeURIComponent(c)}/bridge/ai`,{prompt:String(i.prompt||""),temperature:typeof i.temperature=="number"?i.temperature:.7,sessionKey:N},{signal:a.signal,timeout:95e3});e.failures=0;const D=((_=J(P))==null?void 0:_.text)??"";o("info",`window.libai.ai.chat() -> ${D.length} 字符（${e.calls}/${x}）`),t(n,{text:D})}catch(P){throw e.failures+=1,P}finally{e.inFlight=!1,h.current===a&&(h.current=null)}}else t(n,null,`未知宿主能力：${s}`)}catch(e){const a=(e==null?void 0:e.code)==="ERR_CANCELED"?"插件 AI 请求已取消":((E=($=e==null?void 0:e.response)==null?void 0:$.data)==null?void 0:E.detail)||(e==null?void 0:e.message)||"宿主能力调用失败";o("error",`${s} 失败: ${a}`),t(n,null,a)}}}};return window.addEventListener("message",I),()=>window.removeEventListener("message",I)},[M,r,v,w,d,C,j,b,p,c,N]);const q=m.useMemo(()=>{if(b)return"";const o=u["index.html"]||g||"";return o?V(o,u,v,d):""},[u,v,g,d,b]);return B.jsx("iframe",{ref:R,title:S,srcDoc:q,sandbox:U,referrerPolicy:"no-referrer",style:{width:"100%",height:"100%",border:"none",background:"var(--ds-surface)",...T}},`${c}-${v}-${b?"paused":"live"}`)};export{H as M,K as i};
