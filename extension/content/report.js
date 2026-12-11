'use strict';

/**
 * Reads the diagnostic the page-side patch writes onto <html>, answers the
 * popup's status query, and keeps the toolbar badge current. Read-only; it
 * never touches the page itself.
 *
 * The attribute name is written by the page patch — do not rename it.
 */
const DIAGNOSTIC_ATTRIBUTE = 'data-flow-local-diagnostic';
const MAX_STATE_LENGTH = 80;
const UNSUPPORTED_SUFFIX = '/unsupported-country';

function currentReport() {
  let diagnostic = null;
  try {
    diagnostic = JSON.parse(document.documentElement.getAttribute(DIAGNOSTIC_ATTRIBUTE) || 'null');
  } catch {
    /* absent or malformed — reported as not-loaded below */
  }

  // textContent needs no layout; innerText then confirms the text is visible.
  const UNUSUAL = /we noticed some unusual activity/i;
  const unusual = UNUSUAL.test(document.body?.textContent || '') &&
    UNUSUAL.test(document.body?.innerText || '');

  return {
    generationIssue: unusual ? 'unusual-activity' : null,
    blocked: location.pathname.endsWith(UNSUPPORTED_SUFFIX),
    state:
      typeof diagnostic?.state === 'string'
        ? diagnostic.state.slice(0, MAX_STATE_LENGTH)
        : 'not-loaded',
    applied: diagnostic?.applied > 0,
  };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id || message?.type !== 'status') return undefined;
  sendResponse(currentReport());
  return undefined;
});

// ---- badge updates: only the state summary above is sent, never page content.

let lastSent = '';
function publish() {
  const report = currentReport();
  const key = JSON.stringify(report);
  if (key === lastSent) return;
  lastSent = key;
  chrome.runtime.sendMessage({ type: 'diagnostic', report }).catch(() => {
    /* extension reloaded or worker asleep; the next change retries */
  });
}

new MutationObserver(publish).observe(document.documentElement, {
  attributes: true,
  attributeFilter: [DIAGNOSTIC_ATTRIBUTE],
});
// Flow is a single-page app; in-app navigation does not reload this script.
window.navigation?.addEventListener('currententrychange', () => setTimeout(publish, 300));
// The unusual-activity message appears inside the app after a failed generation.
setInterval(publish, 5000);
publish();
