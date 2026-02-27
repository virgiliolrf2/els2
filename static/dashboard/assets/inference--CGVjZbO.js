import{e as p,$ as o}from"./index-C6yUCf2C.js";/**
 * @license lucide-react v0.468.0 - ISC
 *
 * This source code is licensed under the ISC license.
 * See the LICENSE file in the root directory of this source tree.
 */const s=p("MessageSquare",[["path",{d:"M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",key:"1lielz"}]]);/**
 * @license lucide-react v0.468.0 - ISC
 *
 * This source code is licensed under the ISC license.
 * See the LICENSE file in the root directory of this source tree.
 */const d=p("Settings2",[["path",{d:"M20 7h-9",key:"3s1dr2"}],["path",{d:"M14 17H5",key:"gfn3mx"}],["circle",{cx:"17",cy:"17",r:"3",key:"18b49y"}],["circle",{cx:"7",cy:"7",r:"3",key:"dfmy0x"}]]);async function u(n,t){return o.post("/inference",n,t)}async function f(n,t){return o.post("/inference/classify",n,t)}async function m(n,t,i,e={},a){const r=new FormData;return r.append("model",n),r.append("image",t),r.append("prompt",i),e.temperature!==void 0&&r.append("temperature",String(e.temperature)),e.top_p!==void 0&&r.append("top_p",String(e.top_p)),e.max_tokens!==void 0&&r.append("max_tokens",String(e.max_tokens)),o.upload("/inference/vision",r,a)}async function y(n,t,i={},e){const a=new FormData;return a.append("model",n),a.append("audio",t),i.temperature!==void 0&&a.append("temperature",String(i.temperature)),o.upload("/inference/audio",a,e)}export{s as M,d as S,m as a,y as b,f as c,u as r};
