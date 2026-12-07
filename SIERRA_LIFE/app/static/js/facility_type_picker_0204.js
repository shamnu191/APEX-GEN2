(() => {'use strict';
  // Existing native select remains the only submitted master ID. Searching never
  // changes the selected reference and is independent for each line editor.
  const bound=new WeakSet();
  const attach=root=>root.querySelectorAll('input[data-facility-search]').forEach(input=>{
    if(bound.has(input))return;const select=input.dataset.facilitySearch==='near'?input.closest('label')?.querySelector('select'):document.querySelector(input.dataset.facilitySearch);if(!select)return;
    bound.add(input);
    input.addEventListener('input',()=>{const q=input.value.trim().toLocaleLowerCase();[...select.options].forEach(option=>{option.hidden=Boolean(option.value&&option.value!==select.value&&q&&!option.textContent.toLocaleLowerCase().includes(q));});});
  });
  attach(document);window.ApexFacilityPicker={attach};
})();
