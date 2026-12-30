(() => {
  const mode = document.getElementById('asnDirectMode');
  const end = document.getElementById('asnDirectEnd');
  const change = () => {
    const range = mode.value === 'RANGE';
    document.getElementById('asnDirectEndWrap').hidden = !range;
    end.disabled = !range;
    end.required = range;
  };
  mode.addEventListener('change', change);
  change();
})();
