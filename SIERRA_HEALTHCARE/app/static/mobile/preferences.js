/* No form inputs, no business writes, no account-wide preference mutation. */
(()=>{
 const api=window.ApexDisplay;
 const pwa=(()=>{try{return top.ApexWeb}catch{return null}})();
 const apple=/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
 api.bind=container=>{
   if(container.apexPaint){container.apexPaint();return}
   const ui=container.attachShadow({mode:'open'});
   ui.innerHTML=`<style>
   :host{display:block;text-align:start;color:var(--am-fg,var(--apex-text,#17334b));font:14px/1.4 "Apex Inter",Inter,system-ui,sans-serif}
   :host-context(html[data-theme=dark]){color:#f0f6ff}
   h4{font:inherit;font-weight:600;margin:0 0 8px}
   section{display:flex;gap:2px;padding:4px;border-radius:14px;background:color-mix(in srgb,currentColor 7%,transparent)}
   button{font:600 13px/1.3 system-ui;background:none;color:inherit;flex:1 1 auto;min-height:44px;border:0;cursor:pointer;padding:6px 4px;border-radius:10px}
   [aria-pressed=true]{background:#007865;color:white;box-shadow:0 1px 4px #1c354223}
   #install{display:flex;gap:10px;align-items:center;width:100%;background:var(--am-tint,#e3f6f0);color:var(--am-accent,#036650);font-size:14px}
   #install[hidden]{display:none}
   #install svg+svg{margin-inline-start:auto}
   :host-context(html[data-theme=dark]) #install{background:#164039;color:#8defda}
   #install{padding-inline:16px;margin-top:12px}
   p{color:var(--am-dim,inherit);font-size:13px;max-width:62ch;overflow-wrap:anywhere;margin:8px 0 0}
   p:empty{display:none}
   @media(min-width:740px){
     :host{display:grid;column-gap:24px;grid-template-columns:minmax(290px,1.2fr) minmax(220px,1fr)}
     h4{grid-column:1/-1}
     section{grid-column:1;grid-row:2}
     #info{grid-column:1}
     #install{grid-column:2;grid-row:2;margin:4px 0}
     #help{grid-column:2}
   }
   button:focus-visible{outline:3px solid #6c85db;outline-offset:1px}
   </style><h4>Display Mode</h4><section role="group" aria-label="Display Mode"><button type="button" data-choice="automatic">Automatic</button><button type="button" data-choice="mobile">Mobile</button><button type="button" data-choice="desktop">Desktop</button></section>
   <p id="info" aria-live="polite"></p><button type="button" id="install"><svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m-5-5 5 5 5-5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/></svg>Install APEX<svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m8 5 7 7-7 7"/></svg></button><p id="help" role="status"></p>`;
   const buttons=[...ui.querySelectorAll('[data-choice]')],install=ui.querySelector('#install'),help=ui.querySelector('#help');
   const instructions=apple?'In Safari, tap Share → Add to Home Screen. Enable Open as Web App if shown, then tap Add.':'Use the browser menu to install APEX. In Android Chrome, tap ⋮ → Install and create shortcut → Install, or Add to Home screen. If unavailable, try an updated browser over HTTPS.';
   buttons.forEach(b=>b.onclick=()=>api.set(b.dataset.choice));
   container.apexPaint=()=>{
     buttons.forEach(b=>b.setAttribute('aria-pressed',b.dataset.choice===api.mode));
     ui.querySelector('#info').textContent=(api.mode==='automatic'?'Adapts to the width of this window.':api.mode==='mobile'?'Phone layout, including on larger screens.':'Full desktop layout. Pan on narrow screens.')+(api.limited?' Storage unavailable. Temporary setting only.':' For this workspace on this device.');
     install.hidden=!!(pwa?.running()||pwa?.installed);
     if(install.hidden)help.textContent='';
   };
   install.onclick=async()=>{
     const prompt=pwa?.prompt;
     if(!prompt){help.textContent=help.textContent?'':instructions;return}
     pwa.prompt=null;install.disabled=true;
     try{
       await prompt.prompt();
       const result=await prompt.userChoice;
       if(!install.hidden)help.textContent=result.outcome==='accepted'?'Check your device for APEX.':'Installation dismissed. '+instructions;
     }catch{help.textContent=instructions}finally{install.disabled=false;container.apexPaint()}
   };
   container.apexPaint();
 };
 document.querySelectorAll('[data-appearance-device]').forEach(api.bind);
})();
