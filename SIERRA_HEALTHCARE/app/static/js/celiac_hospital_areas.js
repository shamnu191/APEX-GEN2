/* Filter only the authorized assignment options supplied by this form. */
(() => {
  const search = document.getElementById('celiacMasterAreaSearch');
  const select = document.getElementById('celiacMasterArea');
  if (!search || !select) return;
  const choices = Array.from(select.options).filter(option => option.value && option.value !== 'keep');
  const placeholder = select.options[0];
  const prompt = placeholder.text;
  function filter() {
    const query = search.value.trim().toLocaleLowerCase();
    let count = 0;
    for (const option of choices) {
      option.hidden = !option.text.toLocaleLowerCase().includes(query);
      if (!option.hidden) count++;
    }
    placeholder.text = count ? prompt : 'No matching eligible area';
    search.setCustomValidity(select.selectedOptions[0]?.hidden ? 'Choose a matching area or clear the area search.' : '');
  }
  ApexEnter.bind(search,()=>{filter();select.focus();});
  search.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      select.focus();
    }
  });
  select.addEventListener('change', () => {
    search.value = '';
    filter();
  });
  filter();
})();
