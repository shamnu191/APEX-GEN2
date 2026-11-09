/* Phase 5B · lightweight browser preview for Item Master image upload. */
(() => {
  'use strict';
  const form = document.querySelector('[data-item-image-form]');
  if (!form) return;
  const input = form.querySelector('[data-item-image-input="add"]');
  const preview = form.querySelector('[data-item-image-preview]');
  const image = preview?.querySelector('img');
  const placeholder = preview?.querySelector('.item-image-placeholder');
  if (!input || !preview || !image || !placeholder) return;
  let objectUrl = null;
  const reset = () => {
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
    image.removeAttribute('src');
    image.hidden = true;
    placeholder.hidden = false;
    placeholder.textContent = 'No Product Image selected';
  };
  input.addEventListener('change', () => {
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
    const file = input.files?.[0];
    if (!file) return reset();
    if (!/^image\/(jpeg|png|webp)$/i.test(file.type || '')) {
      reset();
      placeholder.textContent = 'Choose a JPG, JPEG, PNG or WEBP image.';
      return;
    }
    objectUrl = URL.createObjectURL(file);
    image.src = objectUrl;
    image.hidden = false;
    placeholder.hidden = true;
  });
  window.addEventListener('pagehide', () => { if (objectUrl) URL.revokeObjectURL(objectUrl); }, {once:true});
})();
