/* Reveal only after the actual Aurora controllers have prepared the register. */
(()=>{'use strict';
 const main=document.getElementById('apexMainContent');if(main?.dataset.auroraRenderStage!=='preparing')return;
 function finish(){
  const placeholder=document.getElementById('apexRegisterPreparation');
  try{
   if(main.querySelector('[data-ar-config]')&&!main.querySelector('.ar-workspace[data-ready="true"]'))throw Error('The register could not be prepared.');
   if(document.getElementById('sideCardConfiguration')&&!window.ApexSideCards)throw Error('Card settings could not be prepared.');
   if(window.APEX_PAGE_INFO_CONFIG&&!window.ApexPageInfo)throw Error('Page Info controls could not be prepared.');
   if(document.getElementById('moduleSectionConfiguration')&&!window.ApexModuleSections)throw Error('Module controls could not be prepared.');
   if(document.getElementById('apexTableLayouts')&&!window.ApexTableLayouts)throw Error('Table settings could not be prepared.');
   window.ApexModuleSections?.scan();window.ApexPageInfo?.scan();window.ApexScrollLayout?.layout();
   main.dataset.auroraRenderStage='ready';main.removeAttribute('aria-busy');placeholder?.remove();
   document.dispatchEvent(new Event('apex:register-ready'));
  }catch(error){
   document.dispatchEvent(new CustomEvent('apex:register-failed',{detail:{message:error.message}}));
   if(!placeholder)return;placeholder.classList.add('is-error');
   document.getElementById('apexRegisterPreparationStatus').textContent='This register could not be prepared. Reload to try again.';
   if(!document.getElementById('apexRegisterPreparationRetry')){const retry=document.createElement('button');retry.id='apexRegisterPreparationRetry';retry.type='button';retry.className='btn btn-secondary';retry.textContent='Reload register';retry.onclick=()=>location.reload();placeholder.append(retry);}
  }
 }
 const ready=()=>requestAnimationFrame(finish);
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
})();
