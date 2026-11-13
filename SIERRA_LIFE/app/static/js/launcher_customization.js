/* 0167 My Profile preview: never binds another launcher click handler. */
(() => {
  'use strict';
  const form = document.getElementById('launcherCustomizationForm');
  const preview = document.getElementById('apexLauncherPreview');
  if (!form || !preview) return;
  const caption = document.getElementById('apexLauncherPreviewCaption');
  const update = () => {
    const position = form.querySelector('input[name="launcher_position"]:checked')?.value || 'CENTER';
    const design = form.querySelector('input[name="launcher_design"]:checked')?.value || 'MODERN';
    preview.dataset.position = position.toLowerCase();
    preview.dataset.design = design.toLowerCase();
    if (caption) caption.textContent = `${position[0]}${position.slice(1).toLowerCase()} · ${design === 'CLASSIC' ? 'Classic Line' : 'Modern Modules Button'}`;
  };
  form.addEventListener('change', update);
  form.addEventListener('reset', () => queueMicrotask(update));
  update();
})();
