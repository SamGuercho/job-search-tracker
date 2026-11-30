// Runs on job application sites you turned on in Ezri's panel ("Mark applications as sent"): when the page says
// your application was sent, it tells Ezri, which marks that application Applied. Reads nothing else.
(() => {
  const SENT = /thank(s| you) for (applying|your application)|application (was |has been )?(successfully )?(submitted|received|sent)|we('ve| have) received your application|your application (is|has been) (in|sent|submitted)|candidature (a bien été )?(envoyée|reçue)|merci (pour|de) votre candidature/i;
  let told = false;
  const check = () => {
    if (told) return;
    const text = (document.body?.innerText || "").slice(0, 20000);
    if (!SENT.test(text)) return;
    told = true;
    chrome.runtime.sendMessage({ type: "applied", url: location.href, title: document.title }).catch(() => {});
  };
  check();
  // Single-page forms show their "thank you" without a new page: look again for a while after a submit
  let until = 0;
  const watch = () => {
    until = Date.now() + 120_000;
    const tick = setInterval(() => { check(); if (told || Date.now() > until) clearInterval(tick); }, 1500);
  };
  document.addEventListener("submit", watch, true);
  document.addEventListener("click", (e) => {
    const b = e.target.closest?.("button, input[type=submit], a[role=button]");
    if (b && /submit|apply|send|envoyer|postuler/i.test(b.innerText || b.value || "")) watch();
  }, true);
})();
