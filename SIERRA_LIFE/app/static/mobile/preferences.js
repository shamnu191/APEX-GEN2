/* No form inputs, no business writes, no account-wide preference mutation. */
(()=>{
 const api=window.ApexDisplay;
 const pwa=(()=>{try{return top.ApexWeb}catch{return null}})();
 const apple=/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
 api.bind=container=>{
   if(container.apexPaint){container.apexPaint();return}
   const ui=container.attachShadow({mode:'open'});
   ui.innerHTML=`<style>
   :host{display:block;text-align:start;color:var(--apex-text,#17334b);font:14px/1.4 Inter,system-ui,sans-serif}
   :host-context(html[data-theme=dark]){color:#f0f6ff}
   h3{font:inherit;font-weight:700;margin:0 0 8px}
   section{display:flex;gap:2px;padding:4px;border-radius:14px;background:color-mix(in srgb,currentColor 7%,transparent)}
   button{font:600 13px/1.3 system-ui;background:none;color:inherit;flex:1 1 auto;min-height:44px;border:0;cursor:pointer;padding:6px 4px;border-radius:10px}
   [aria-pressed=true],#install{background:#007865;color:white}
   #install{padding-inline:16px;margin-top:12px}
   p{font-size:13px;max-width:62ch;overflow-wrap:anywhere;margin:8px 0 0}
   button:focus-visible{outline:3px solid #6c85db;outline-offset:1px}
   </style><h3>Display Mode</h3><section role="group" aria-label="Display Mode"><button type="button" data-choice="automatic">Automatic</button><button type="button" data-choice="mobile">Mobile</button><button type="button" data-choice="desktop">Desktop</button></section>
   <p id="info" aria-live="polite"></p><button type="button" id="install">Install APEX</button><p id="help" role="status"></p>`;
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
