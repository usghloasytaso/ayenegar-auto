'use strict';

const FLOW_URL = 'https://flow.google.com/';

function showError(message) {
  const error = document.getElementById('error');
  error.textContent = message;
  error.hidden = !message;
}

async function openSite(site) {
  showError('');
  try {
    // Reuse an already-open Flow tab rather than stacking duplicates.
    const [existing] = site.match ? await chrome.tabs.query({ url: site.match }) : [];
    if (existing) {
      await chrome.tabs.update(existing.id, { active: true });
      await chrome.windows.update(existing.windowId, { focused: true });
    } else {
      await chrome.tabs.create({ url: site.url });
    }
  } catch (error) {
    showError(error.message);
  }
}

/** Full-width rows: the welcome page has room for each service's description. */
function renderServices() {
  document.getElementById('services').replaceChildren(...Sites.map((site) => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'service glass' + (site.adapter ? ' service-featured' : '');
    button.style.setProperty('--hue', site.hue);
    button.innerHTML = '<span class="service-mark" aria-hidden="true"></span><span class="service-text"><span class="service-name"></span><span class="service-desc"></span></span><span class="chip"></span>';
    button.querySelector('.service-mark').textContent = site.mark;
    button.querySelector('.service-name').textContent = site.name;
    const desc = I18n.t(`site_${site.id}`) + (site.note ? ' ' + I18n.t(`siteNote_${site.id}`) : '');
    button.querySelector('.service-desc').textContent = desc;
    const chip = button.querySelector('.chip');
    chip.textContent = I18n.t(site.adapter ? 'chipUnlocked' : 'chipDirect');
    chip.classList.toggle('chip-on', !!site.adapter);
    button.addEventListener('click', () => openSite(site));
    item.append(button);
    return item;
  }));
}

document.getElementById('open').addEventListener('click', () => openSite(Sites[0]));
renderServices();
document.addEventListener('languagechange', renderServices);
