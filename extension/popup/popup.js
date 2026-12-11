'use strict';

const FLOW_URL = 'https://flow.google.com/';
const SUPPORT_URL = 'https://t.me/buildwithmahdi';

/** Detail lines, keyed by what the popup actually knows. `fix` names a one-tap remedy. */
const DETAIL = {
  off: { tone: 'closed', key: 'off' },
  idle: { tone: 'open', key: 'idle' },
  applied: { tone: 'open', key: 'applied' },
  armed: { tone: 'wait', key: 'armed' },
  preparing: { tone: 'wait', key: 'preparing' },
  builtin: { tone: 'wait', key: 'builtin' },
  outdated: { tone: 'warn', key: 'outdated', fix: 'outdated' },
  reload: { tone: 'wait', key: 'reload', fix: 'reload' },
  reloaded: { tone: 'open', key: 'reloaded' },
  unregistered: { tone: 'warn', key: 'unregistered', fix: 'unregistered' },
  blocked: { tone: 'warn', key: 'blocked', fix: 'blocked' },
  unusualActivity: { tone: 'warn', key: 'unusualActivity' },
  specUpdated: { tone: 'open', key: 'specUpdated' },
  specFailed: { tone: 'warn', key: 'specFailed' },
};
const FIX_LABEL = { outdated: 'fixOutdated', reload: 'fixReload', unregistered: 'fixUnregistered', blocked: 'fixBlocked' };

let lastRender = [true, 'preparing'];
let lastReport = null;
let flowTab = null;

const els = {
  body: document.body,
  gate: document.querySelector('.gate'),
  headline: document.getElementById('headline'),
  detail: document.getElementById('detail'),
  switch: document.getElementById('switch'),
  fix: document.getElementById('fix'),
  error: document.getElementById('error'),
  unusual: document.getElementById('unusual'),
  services: document.getElementById('services'),
  openFlow: document.getElementById('open-flow'),
  report: document.getElementById('report'),
  whatsNew: document.getElementById('whats-new'),
  dismissNew: document.getElementById('dismiss-new'),
};

// ---------------------------------------------------------- services

/** Flow has its own primary button; the list holds the launch-only services. */
function renderServices() {
  els.services.replaceChildren(...Sites.filter((site) => !site.adapter).map((site) => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'service';
    button.dataset.site = site.id;
    button.style.setProperty('--hue', site.hue);

    const mark = document.createElement('span');
    mark.className = 'service-mark';
    mark.setAttribute('aria-hidden', 'true');
    mark.textContent = site.mark;

    const text = document.createElement('span');
    text.className = 'service-text';
    const name = document.createElement('span');
    name.className = 'service-name';
    name.textContent = site.name;
    const desc = document.createElement('span');
    desc.className = 'service-desc';
    // The popup is height-limited: short copy here, full copy on the welcome page.
    desc.textContent = I18n.t(`siteShort_${site.id}`);
    text.append(name, desc);
    if (site.note) {
      const note = document.createElement('span');
      note.className = 'service-note';
      note.textContent = I18n.t(`siteNoteShort_${site.id}`);
      note.title = I18n.t(`siteNote_${site.id}`);
      text.append(note);
    }

    button.append(mark, text);
    button.addEventListener('click', () => openSite(site));
    item.append(button);
    return item;
  }));
}

els.openFlow.addEventListener('click', () => openSite(Sites.find((site) => site.adapter)));
// Opening the list may push it below Chrome's 600px popup height; bring it into view.
document.getElementById('more').addEventListener('toggle', (event) => {
  if (event.target.open) event.target.scrollIntoView({ block: 'start', behavior: 'smooth' });
});

async function openSite(site) {
  showError('');
  try {
    // Flow's existing host permission lets us reuse its tab. Launching other
    // products needs no new host access or access to the user's tab history.
    const [existing] = site.match ? await chrome.tabs.query({ url: site.match }) : [];
    if (existing) {
      await chrome.tabs.update(existing.id, { active: true });
      await chrome.windows.update(existing.windowId, { focused: true });
    } else {
      await chrome.tabs.create({ url: site.url });
    }
    window.close();
  } catch (error) {
    showError(error.message);
  }
}

// ------------------------------------------------------------ status

function render(enabled, key) {
  lastRender = [enabled, key];
  const detail = DETAIL[key] || DETAIL.idle;
  els.headline.textContent = I18n.t(enabled ? 'enabled' : 'disabled');
  els.detail.textContent = I18n.t(detail.key);
  els.body.dataset.tone = detail.tone;
  els.switch.setAttribute('aria-checked', String(enabled));
  els.unusual.hidden = key !== 'unusualActivity';
  els.fix.hidden = !detail.fix;
  els.fix.dataset.fix = detail.fix || '';
  if (detail.fix) els.fix.textContent = I18n.t(FIX_LABEL[detail.fix]);
}

/** One ring flare on the panel, so a toggle is felt as well as read. */
function flare() {
  els.gate.classList.remove('is-flipping');
  void els.gate.offsetWidth; // restart the animation
  els.gate.classList.add('is-flipping');
}

function showError(message) {
  els.error.classList.remove('is-info');
  els.error.textContent = message;
  els.error.hidden = !message;
}

/** Translate the page patch's own diagnostic into a detail key. */
function keyFromDiagnostic(report) {
  if (!report) return 'reload';
  if (report.generationIssue === 'unusual-activity') return 'unusualActivity';
  if (report.blocked) return 'blocked';
  if (report.applied) return 'applied';

  const state = report.state || '';
  if (state === 'armed') return 'armed';
  if (state === 'awaiting-spec') return 'preparing';
  if (state.startsWith('spec unavailable') || state.startsWith('spec invalid')) return 'builtin';
  if (state.startsWith('schema mismatch') || state === 'Expected one config response' || state === 'Unexpected frame length') return 'outdated';
  return 'reload';
}

async function activeFlowTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab?.url?.startsWith(FLOW_URL) ? tab : null;
}

/**
 * `override` skips the per-tab probe. Used straight after a toggle, when the
 * tabs are mid-reload and would otherwise report themselves as stale.
 */
async function refresh(override) {
  const state = await chrome.runtime.sendMessage({ type: 'getState' });
  if (!state?.ok) throw new Error(state?.error || I18n.t('stateError'));
  lastReport = { enabled: state.enabled, registered: state.registered, spec: state.spec };

  const { enabled, registered } = state;
  if (!enabled) return render(false, 'off');
  if (!registered) return render(true, 'unregistered');
  if (override) return render(true, override);

  flowTab = await activeFlowTab();
  if (!flowTab) return render(true, 'idle');

  try {
    const report = await chrome.tabs.sendMessage(flowTab.id, { type: 'status' });
    lastReport.tab = report;
    render(true, keyFromDiagnostic(report));
  } catch {
    // No receiver: the tab loaded before the extension did.
    lastReport.tab = 'no-receiver';
    render(true, 'reload');
  }
}

async function setEnabled(next) {
  const result = await chrome.runtime.sendMessage({ type: 'setEnabled', enabled: next });
  if (!result?.ok) throw new Error(result?.error || I18n.t('saveError'));
  return result;
}

els.switch.addEventListener('click', async () => {
  const next = els.switch.getAttribute('aria-checked') !== 'true';
  els.switch.disabled = true;
  showError('');

  // Optimistic, so the switch never feels laggy; refresh() corrects it.
  render(next, next ? 'idle' : 'off');
  flare();

  try {
    const result = await setEnabled(next);
    await refresh(next && result.reloaded > 0 ? 'reloaded' : undefined);
  } catch (err) {
    render(!next, !next ? 'idle' : 'off');
    showError(err.message);
  } finally {
    els.switch.disabled = false;
  }
});

els.fix.addEventListener('click', async () => {
  const fix = els.fix.dataset.fix;
  els.fix.disabled = true;
  showError('');
  try {
    if (fix === 'outdated') {
      const result = await chrome.runtime.sendMessage({ type: 'refreshSpec' });
      await refresh(result?.ok ? 'specUpdated' : 'specFailed');
    } else if (fix === 'unregistered') {
      const result = await setEnabled(true);
      await refresh(result.reloaded > 0 ? 'reloaded' : undefined);
    } else if (flowTab) {
      // 'reload' and 'blocked': the worker's reload also leaves the
      // unsupported-country page for the Flow home page.
      await chrome.runtime.sendMessage({ type: 'reloadFlow' });
      await refresh('reloaded');
    }
  } catch (err) {
    showError(err.message);
  } finally {
    els.fix.disabled = false;
  }
});

// ------------------------------------------------------------ report

/** Plain-text report with no URLs, prompts, account details or cookies. */
function buildReport() {
  const tab = lastReport?.tab;
  const lines = [
    'AI Flow Bypasser — problem report',
    `Version: ${chrome.runtime.getManifest().version}`,
    `Browser: ${navigator.userAgent.match(/Chrome\/[\d.]+/)?.[0] || 'unknown'}`,
    `Interface: ${I18n.language}`,
    `Helper: ${lastReport?.enabled ? 'on' : 'off'}, registered: ${lastReport?.registered ? 'yes' : 'no'}`,
    `Status shown: ${lastRender[1]}`,
  ];
  if (tab && typeof tab === 'object') {
    lines.push(`Flow tab: state=${tab.state}, applied=${tab.applied ? 'yes' : 'no'}, blocked page=${tab.blocked ? 'yes' : 'no'}, unusual activity=${tab.generationIssue ? 'yes' : 'no'}`);
  } else {
    lines.push(`Flow tab: ${tab || 'not active'}`);
  }
  const fetchedAt = lastReport?.spec?.fetchedAt;
  lines.push(`Settings: ${fetchedAt ? `server, fetched ${new Date(fetchedAt).toISOString()}` : 'bundled'}`);
  lines.push('', 'What happened:', '');
  return lines.join('\n');
}

els.report.addEventListener('click', async () => {
  let copied = false;
  try {
    await navigator.clipboard.writeText(buildReport());
    copied = true;
  } catch { /* fall through: still open Telegram */ }
  showError(I18n.t(copied ? 'reportCopied' : 'reportFailed'));
  els.error.classList.toggle('is-info', copied);
  // Give the confirmation a moment before Telegram takes focus and closes us.
  setTimeout(() => chrome.tabs.create({ url: SUPPORT_URL }), 1400);
});

// --------------------------------------------------------- what's new

async function showWhatsNew() {
  try {
    const { whatsNew } = await chrome.storage.local.get('whatsNew');
    els.whatsNew.hidden = whatsNew !== chrome.runtime.getManifest().version;
  } catch { /* optional */ }
}

els.dismissNew.addEventListener('click', async () => {
  els.whatsNew.hidden = true;
  try { await chrome.storage.local.remove('whatsNew'); } catch { /* optional */ }
});

// ------------------------------------------------------------- start

// I18n may have applied the saved language before this script ran, so its
// languagechange event can already be gone: render once now as well.
renderServices();
document.addEventListener('languagechange', () => {
  render(...lastRender);
  renderServices();
});
showWhatsNew();
I18n.ready.then(() => refresh())
  .catch((err) => showError(err.message))
  .finally(() => {
    els.switch.disabled = false;
  });
