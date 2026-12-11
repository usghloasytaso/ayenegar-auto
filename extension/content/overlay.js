'use strict';

/**
 * Small, dismissible UI on Flow's own page:
 *   - a top bar linking to the Telegram channel; it stays until the user
 *     closes it, and a close lasts until the next extension update,
 *   - tips when Flow reports "unusual activity",
 *   - a rescue card on the unsupported-country page.
 *
 * Everything lives in a closed shadow root so Flow's styles cannot reach it
 * and it cannot restyle Flow. It never touches Flow's own controls.
 * Shares currentReport() with report.js (same isolated world, loaded first).
 */
(() => {
  const SUPPORT_URL = 'https://t.me/buildwithmahdi';
  const GUIDE_URL = 'https://support.google.com/flow/answer/16353333?co=GENIE.Platform%3DDesktop';
  const PROMO_CLOSED = 'promoClosed'; // storage.local: the version it was closed on
  const FONT = 'AFB Vazirmatn';
  const BAR_PX = 36;

  const TEXT = {
    en: {
      promo: 'AI news and tutorials', close: 'Close',
      unusualTitle: 'Flow says “unusual activity”',
      unusual1: 'Wait two or three minutes before trying again. Rapid retries make it worse.',
      unusual2: 'If you use a VPN or proxy, try without it. This extension does not need one.',
      unusual3: 'Still failing? Send Google feedback from Flow, or report it to us.',
      guide: 'Google’s guide', report: 'Report a problem', copied: 'Report copied. Paste it in our Telegram chat.',
      offTitle: 'AI Flow Bypasser is off', offBody: 'Turn it on to open Google Flow.', turnOn: 'Turn on',
      missTitle: 'Flow did not unlock on this load', missBody: 'Reloading usually fixes it.', reload: 'Reload Flow',
    },
    fa: {
      promo: 'اخبار و آموزش هوش مصنوعی', close: 'بستن',
      unusualTitle: 'Flow پیام «فعالیت غیرعادی» داده است',
      unusual1: 'دو سه دقیقه صبر کنید و بعد دوباره امتحان کنید. تلاش پشت‌سرهم وضع را بدتر می‌کند.',
      unusual2: 'اگر VPN یا پروکسی روشن است، بدون آن امتحان کنید. این افزونه به VPN نیاز ندارد.',
      unusual3: 'باز هم خطا می‌دهد؟ از داخل Flow به گوگل بازخورد بدهید یا به ما گزارش دهید.',
      guide: 'راهنمای گوگل', report: 'گزارش مشکل', copied: 'گزارش کپی شد. آن را در گفتگوی تلگرام ما بچسبانید.',
      offTitle: 'AI Flow Bypasser خاموش است', offBody: 'برای باز شدن Google Flow آن را روشن کنید.', turnOn: 'روشن کن',
      missTitle: 'Flow در این بارگذاری باز نشد', missBody: 'معمولاً با بارگذاری دوباره درست می‌شود.', reload: 'بارگذاری دوبارهٔ Flow',
    },
  };

  const CSS = `
    :host { all: initial; }
    * { box-sizing: border-box; }
    .root { font: 13px/1.6 "${FONT}", Tahoma, "Segoe UI", sans-serif; color: #eef1ff; }
    button, a { font: inherit; }

    .bar {
      position: fixed; inset: 0 0 auto 0; z-index: 2147483647;
      display: flex; align-items: center; justify-content: center; gap: 10px;
      height: ${BAR_PX}px; padding: 0 44px;
      background: #2b1470;
      box-shadow: 0 2px 12px rgba(0, 0, 0, .35);
    }
    .root[dir="rtl"] .by { left: auto; right: 14px; }
    .by { position: absolute; left: 14px; color: rgba(230, 225, 255, .55); font-size: 11px; font-weight: 600; direction: ltr; }
    @media (max-width: 640px) { .by { display: none; } }
    .promo { display: inline-flex; align-items: center; gap: 8px; color: #fff; text-decoration: none; font-weight: 600; }
    .promo .spark { color: #b9a8ff; font-size: 11px; }
    .promo .chev { color: #b9a8ff; font-size: 15px; transition: translate 200ms ease; }
    .promo:hover .msg { text-decoration: underline; }
    .promo:hover .chev { translate: 3px 0; }
    .root[dir="rtl"] .promo:hover .chev { translate: -3px 0; }
    .close {
      position: absolute; inset-inline-end: 10px; top: 50%; translate: 0 -50%;
      width: 24px; height: 24px; border: 0; border-radius: 6px; background: transparent;
      color: #cfd5ff; font-size: 18px; line-height: 1; cursor: pointer;
    }
    .close:hover { background: rgba(255, 255, 255, .12); color: #fff; }

    .card {
      position: fixed; z-index: 2147483647; width: min(340px, calc(100vw - 32px));
      padding: 14px 16px 14px; border-radius: 14px;
      background: rgba(12, 17, 38, .96); border: 1px solid rgba(236, 240, 255, .16);
      box-shadow: 0 18px 50px rgba(0, 0, 0, .5);
      animation: rise 420ms cubic-bezier(.22, 1, .36, 1);
    }
    .card .close { top: 12px; translate: none; }
    .card h2 { margin: 0 26px 6px 0; font-size: 14px; font-weight: 700; }
    .root[dir="rtl"] .card h2 { margin: 0 0 6px 26px; }
    .card p { margin: 0; color: #aab3db; }
    .card ol { margin: 0; padding-inline-start: 18px; color: #aab3db; font-size: 12.5px; }
    .card li + li { margin-top: 3px; }
    .warn { inset: auto 16px 16px auto; border-color: rgba(232, 181, 81, .45); }
    .root[dir="rtl"] .warn { inset: auto auto 16px 16px; }
    .warn h2 { color: #f0c062; }
    .rescue { inset: 84px auto auto 50%; translate: -50% 0; text-align: center; border-color: rgba(63, 208, 201, .45); }
    .rescue h2 { margin: 0 0 4px; }
    .actions { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
    .rescue .actions { justify-content: center; }
    .btn {
      padding: 7px 14px; border-radius: 9px; border: 1px solid rgba(63, 208, 201, .6);
      background: rgba(63, 208, 201, .16); color: #eef1ff; font-weight: 600; cursor: pointer; text-decoration: none;
    }
    .btn:hover { background: rgba(63, 208, 201, .28); }
    .btn.ghost { border-color: rgba(236, 240, 255, .2); background: transparent; }
    .btn:disabled { opacity: .6; cursor: progress; }
    .note { margin-top: 8px !important; color: #5ff0e6 !important; font-size: 12px; }
    :focus-visible { outline: 2px solid #3fd0c9; outline-offset: 2px; }
    @keyframes rise { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
    @media (prefers-reduced-motion: reduce) { .bar, .card { transition: none; animation: none; } }
  `;

  let lang = chrome.i18n.getUILanguage().toLowerCase().startsWith('fa') ? 'fa' : 'en';
  const t = (key) => TEXT[lang][key] || TEXT.en[key];

  const host = document.createElement('afb-overlay');
  const shadow = host.attachShadow({ mode: 'closed' });
  const style = document.createElement('style');
  style.textContent = CSS;
  const root = document.createElement('div');
  root.className = 'root';
  shadow.append(style, root);

  function mount() {
    // Flow re-renders <body>; the host lives on <html> so it survives.
    if (!host.isConnected) document.documentElement.append(host);
  }

  function el(tag, props = {}, children = []) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }

  function closeButton(onClose) {
    const button = el('button', { className: 'close', type: 'button', textContent: '×' });
    button.setAttribute('aria-label', t('close'));
    button.addEventListener('click', onClose);
    return button;
  }

  // ---------------------------------------------------------- top bar

  // The bundled Vazirmatn, loaded from bytes so Flow's font policy cannot block it.
  Promise.resolve()
    .then(() => fetch(chrome.runtime.getURL('fonts/Vazirmatn.woff2')))
    .then((response) => response.arrayBuffer())
    .then((data) => new FontFace(FONT, data, { weight: '100 900' }).load())
    .then((face) => document.fonts.add(face))
    .catch(() => { /* Tahoma fallback */ });

  let bar = null;
  let promoClosed = true; // until storage says otherwise
  function showBar() {
    if (promoClosed) return;
    // The whole bar is one link to the channel.
    const link = el('a', { className: 'promo', href: SUPPORT_URL, target: '_blank', rel: 'noopener noreferrer' }, [
      el('span', { className: 'spark', textContent: '✦' }),
      el('span', { className: 'msg', textContent: t('promo') }),
      el('span', { className: 'chev', textContent: lang === 'fa' ? '‹' : '›' }),
    ]);
    // Store policy: promotion on another site must say which extension added it.
    bar = el('div', { className: 'bar' }, [el('span', { className: 'by', textContent: 'AI Flow Bypasser' }), link]);
    bar.append(closeButton(() => {
      promoClosed = true;
      chrome.storage.local.set({ [PROMO_CLOSED]: chrome.runtime.getManifest().version }).catch(() => {});
      hideBar();
    }));
    root.append(bar);
    shiftPage(true);
  }
  /**
   * Make room for the bar instead of covering Flow. Flow's page is exactly one
   * viewport tall and scrolls inside <main>, so moving <body> down and making
   * it shorter by the same amount shifts everything, sticky header included.
   * Only Flow's own layout rules are overridden, and only while the bar shows.
   */
  const shift = document.createElement('style');
  shift.textContent = `html[data-afb-bar] body { margin-top: ${BAR_PX}px !important; height: calc(100vh - ${BAR_PX}px) !important; }`;
  function shiftPage(on) {
    if (on && !shift.isConnected) document.documentElement.append(shift);
    document.documentElement.toggleAttribute("data-afb-bar", on);
  }

  function hideBar() {
    if (!bar) return;
    const old = bar;
    bar = null;
    shiftPage(false);
    old.remove();
  }

  // ------------------------------------------------- unusual activity

  let unusualCard = null;
  let unusualDismissed = false;
  function buildReport(report) {
    return [
      'AI Flow Bypasser — problem report (from the Flow page)',
      `Version: ${chrome.runtime.getManifest().version}`,
      `Browser: ${navigator.userAgent.match(/Chrome\/[\d.]+/)?.[0] || 'unknown'}`,
      `Flow tab: state=${report.state}, applied=${report.applied ? 'yes' : 'no'}, blocked page=${report.blocked ? 'yes' : 'no'}, unusual activity=${report.generationIssue ? 'yes' : 'no'}`,
      '', 'What happened:', '',
    ].join('\n');
  }
  function showUnusual(report) {
    if (unusualCard || unusualDismissed) return;
    const note = el('p', { className: 'note', hidden: true, textContent: t('copied') });
    const reportButton = el('button', { className: 'btn', type: 'button', textContent: t('report') });
    reportButton.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(buildReport(currentReport()));
        note.hidden = false;
      } catch { /* clipboard refused: still open the chat */ }
      setTimeout(() => window.open(SUPPORT_URL, '_blank', 'noopener'), 900);
    });
    unusualCard = el('section', { className: 'card warn', role: 'alert' }, [
      el('h2', { textContent: t('unusualTitle') }),
      el('ol', {}, ['unusual1', 'unusual2', 'unusual3'].map((key) => el('li', { textContent: t(key) }))),
      el('div', { className: 'actions' }, [
        el('a', { className: 'btn ghost', href: GUIDE_URL, target: '_blank', rel: 'noopener noreferrer', textContent: t('guide') }),
        reportButton,
      ]),
      note,
    ]);
    unusualCard.append(closeButton(() => { unusualDismissed = true; unusualCard?.remove(); unusualCard = null; }));
    root.append(unusualCard);
  }
  function hideUnusual() {
    unusualCard?.remove();
    unusualCard = null;
    unusualDismissed = false; // a later, new occurrence shows the card again
  }

  // ------------------------------------------------ unsupported page

  let rescueCard = null;
  function showRescue(enabled) {
    const kind = enabled ? 'miss' : 'off';
    if (rescueCard?.dataset.kind === kind) return;
    rescueCard?.remove();
    const action = el('button', { className: 'btn', type: 'button', textContent: t(enabled ? 'reload' : 'turnOn') });
    action.addEventListener('click', async () => {
      action.disabled = true;
      try {
        await chrome.runtime.sendMessage({ type: enabled ? 'reloadFlow' : 'enableFromPage' });
      } catch {
        action.disabled = false;
      }
    });
    rescueCard = el('section', { className: 'card rescue', role: 'status' }, [
      el('h2', { textContent: t(enabled ? 'missTitle' : 'offTitle') }),
      el('p', { textContent: t(enabled ? 'missBody' : 'offBody') }),
      el('div', { className: 'actions' }, [action]),
    ]);
    rescueCard.dataset.kind = kind;
    root.append(rescueCard);
  }

  // ------------------------------------------------------------ loop

  let enabled = true;
  let started = Date.now();
  function update() {
    mount();
    root.lang = lang;
    root.dir = lang === 'fa' ? 'rtl' : 'ltr';
    const report = currentReport();

    if (report.generationIssue) showUnusual(report); else hideUnusual();

    // Give Flow a moment to redirect before offering a rescue.
    if (report.blocked && Date.now() - started > 1200) showRescue(enabled);
    else if (!report.blocked) { rescueCard?.remove(); rescueCard = null; }

    if (enabled && report.applied && !report.blocked) { if (!bar) showBar(); }
    else hideBar();
  }

  function rerender() {
    // Rebuild visible pieces in the new language.
    for (const node of [...root.children]) node.remove();
    if (bar) shiftPage(false);
    bar = null; unusualCard = null; rescueCard = null;
    update();
  }

  chrome.storage.local.get(['enabled', 'language', PROMO_CLOSED]).then((stored) => {
    enabled = stored.enabled !== false;
    promoClosed = stored[PROMO_CLOSED] === chrome.runtime.getManifest().version;
    if (TEXT[stored.language]) lang = stored.language;
    update();
  }).catch(update);

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local') return;
    if (changes.enabled) enabled = changes.enabled.newValue !== false;
    if (TEXT[changes.language?.newValue] && changes.language.newValue !== lang) {
      lang = changes.language.newValue;
      rerender();
      return;
    }
    update();
  });

  new MutationObserver(update).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-flow-local-diagnostic'],
  });
  window.navigation?.addEventListener('currententrychange', () => { started = Date.now(); setTimeout(update, 1500); });
  setInterval(update, 3000);
})();
