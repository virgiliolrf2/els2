import{j as d,m as a}from"./index-R5cdnsfp.js";const b={none:"",sm:"p-4",md:"p-6",lg:"p-8"};function u({hover:s=!1,padding:i="md",children:t,className:n="",onClick:r}){const o=!!r;return d.jsx(a.div,{whileHover:s?{y:-2,boxShadow:"0 8px 24px -4px rgb(0 0 0 / 0.08), 0 0 0 1px rgb(16 185 129 / 0.1)"}:void 0,onClick:r,onKeyDown:o?e=>{(e.key==="Enter"||e.key===" ")&&(e.preventDefault(),r==null||r())}:void 0,role:o?"button":void 0,tabIndex:o?0:void 0,className:`
        bg-white rounded-2xl shadow-card border border-gray-100
        transition-colors duration-200
        ${s?"cursor-pointer hover:border-brand-200/50":""}
        ${o?"focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2":""}
        ${b[i]} ${n}
      `,children:t})}export{u as C};
