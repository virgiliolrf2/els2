import{j as r}from"./index-C6yUCf2C.js";function l({tabs:t,activeTab:a,onChange:s,className:i=""}){return r.jsx("div",{className:`border-b border-gray-200 ${i}`,children:r.jsx("nav",{className:"-mb-px flex gap-6","aria-label":"Tabs",children:t.map(e=>{const n=e.key===a;return r.jsxs("button",{type:"button",role:"tab","aria-selected":n,onClick:()=>s(e.key),className:`
                inline-flex items-center gap-2 border-b-2 px-1 py-3 text-sm font-medium
                transition-colors duration-200 whitespace-nowrap
                ${n?"border-brand-500 text-brand-600":"border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300"}
              `,children:[e.icon&&r.jsx("span",{className:`flex-shrink-0 ${n?"text-brand-500":"text-gray-400"}`,children:e.icon}),e.label,e.count!==void 0&&r.jsx("span",{className:`
                    inline-flex items-center justify-center min-w-[20px] h-5 px-1.5 rounded-full text-xs font-medium
                    ${n?"bg-brand-50 text-brand-700":"bg-gray-100 text-gray-600"}
                  `,children:e.count})]},e.key)})})})}export{l as T};
