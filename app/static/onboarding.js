// Progressive enhancement only. Native links, details and selectable text work
// without JavaScript; no credentials, telemetry or network requests are used.
(() => {
  const feedback = document.querySelector('[data-copy-feedback]');
  for (const button of document.querySelectorAll('[data-copy-target]')) {
    const input = document.getElementById(button.dataset.copyTarget);
    if (!(input instanceof HTMLTextAreaElement)) continue;
    button.hidden = false;
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(input.value);
        if (feedback) feedback.textContent = 'Copied. Paste it into your terminal or AI conversation as instructed above.';
      } catch {
        input.focus(); input.select();
        if (feedback) feedback.textContent = 'Text selected. Use your keyboard or browser menu to copy it.';
      }
    });
  }
})();
