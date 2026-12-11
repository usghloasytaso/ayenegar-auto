'use strict';

// Packaged translations only. No network requests and no page injection.
// Domain names inside Persian text are wrapped in Unicode isolates
// (U+2066 … U+2069) so they keep left-to-right order without extra markup.
const I18n = (() => {
  const messages = {
    en: {
      subtitle: 'Google Flow access helper', checking: 'Checking…', reading: 'Reading extension status…',
      toggle: 'Enable Flow helper', open: 'Open Flow', telegram: 'Telegram channel', linkedin: 'My LinkedIn', instagram: 'Instagram',
      footnote: 'Changing this switch reloads your open Flow tabs.', language: 'Language',
      enabled: 'Helper is on', disabled: 'Helper is off',
      off: 'While off, Flow may show an unsupported-country page.', idle: 'Open a Flow tab to use the helper.',
      applied: 'Availability setting patched on this tab.', armed: 'Ready; waiting for Flow’s response.',
      preparing: 'Getting ready…', builtin: 'Settings unavailable; using the bundled settings.',
      outdated: 'Flow’s response has changed. The extension needs an update.', reload: 'Reload this tab.',
      reloaded: 'Your open Flow tabs were reloaded.', unregistered: 'The helper could not start. Turn it off and on again.',
      blocked: 'This tab is showing Flow’s unsupported-country page.',
      specUpdated: 'Latest settings downloaded. Flow tabs were reloaded.',
      specFailed: 'The settings server could not be reached. Try again later or contact us on Telegram.',
      stateError: 'Could not read extension status.', saveError: 'Could not save the change.',
      unusualActivity: 'Flow reported unusual activity. See the tips below.',
      help: 'Open Google’s troubleshooting guide',
      fixOutdated: 'Get latest settings', fixUnregistered: 'Repair', fixReload: 'Reload this tab', fixBlocked: 'Reload Flow',
      unusualTitle: 'If Flow says “unusual activity”',
      unusual1: 'Wait two or three minutes before trying again. Rapid retries make it worse.',
      unusual2: 'If you use a VPN or proxy, try without it. This extension does not need one.',
      unusual3: 'Still failing? Send Google feedback from Flow, or report it to us below.',
      openFlow: 'Open Google Flow', moreServices: 'Other Google AI services',
      services: 'Services', servicesHint: 'Google Flow is unlocked by this extension. The others open directly.',
      chipUnlocked: 'Unlocked here', chipDirect: 'Opens directly',
      site_flow: 'AI studio for videos and images.',
      site_gemini: 'Google’s AI assistant for chat, writing and research.',
      site_notebook: 'Research notebooks built from your own sources.',
      site_music: 'Create songs and music with AI.',
      siteNote_music: 'Some networks are blocked by its host. That block is outside the extension’s reach.',
      siteNoteShort_music: 'Blocked on some networks.',
      site_studio: 'Try Gemini models and build with the API.',
      site_stitch: 'Design app and web interfaces from a prompt.',
      site_pomelli: 'On-brand marketing content for your business.',
      siteShort_gemini: 'Google’s AI assistant.', siteShort_notebook: 'Notebooks from your sources.',
      siteShort_music: 'Make music with AI.', siteShort_studio: 'Gemini models and the API.',
      siteShort_stitch: 'Design UIs from a prompt.', siteShort_pomelli: 'Marketing for your brand.',
      report: 'Report a problem', reportCopied: 'Report copied. Paste it in our Telegram chat.',
      reportFailed: 'Could not copy the report. Opening Telegram instead.',
      whatsNewTitle: 'New in this version', dismiss: 'Got it',
      whatsNew1: 'Status dot on the toolbar icon: green when Flow is unlocked.',
      whatsNew2: 'All supported Google AI services, with short descriptions.',
      whatsNew3: 'One-tap fixes and a “Report a problem” button.',
      installed: 'Installed', welcomeTitle: 'AI Flow Bypasser — Installed',
      welcomeSub: 'AI Flow Bypasser is installed. Check its switch to see whether it is on.',
      pinTitle: 'Pin the extension', pinBody: 'Click the puzzle icon beside the address bar, then pin AI Flow Bypasser to keep it within reach.',
      flowTitle: 'Open Flow', flowBody: 'Go to flow.google.com. If it is already open, reload the tab.',
      statusTitle: 'Check the status', statusBody: 'A green dot on the extension icon means Flow is unlocked on that tab. Click the icon for details. This does not verify generation access.',
      welcomeNote: 'To turn it off, use the switch in the extension. Your Flow tabs will reload automatically.',
      one: '1', two: '2', three: '3',
    },
    fa: {
      subtitle: 'حل مشکل دسترسی گوگل فلو', checking: 'در حال بررسی', reading: 'وضعیت افزونه خوانده می‌شود…',
      toggle: 'فعال‌سازی افزونه', open: 'بازکردن Flow', telegram: 'کانال تلگرام', linkedin: 'لینکدین من', instagram: 'اینستاگرام',
      footnote: 'با هر بار تغییر این کلید، تب‌های باز Flow خودشان دوباره بارگذاری می‌شوند.', language: 'زبان',
      enabled: 'افزونه روشن است', disabled: 'افزونه خاموش است',
      off: 'تا وقتی خاموش است، Flow ممکن است صفحهٔ «کشور پشتیبانی نمی‌شود» را نشان دهد.',
      idle: 'یک تب Flow باز کنید تا اعمال شود.', applied: 'تنظیم دسترسی روی این تب اصلاح شد.',
      armed: 'آماده است؛ منتظر پاسخ Flow.', preparing: 'در حال آماده‌سازی…',
      builtin: 'سرور تنظیمات در دسترس نبود؛ نسخهٔ داخلی به کار رفت.', outdated: 'Flow تغییر کرده و افزونه به بروزرسانی نیاز دارد.',
      reload: 'این تب را دوباره بارگذاری کنید.', reloaded: 'تب‌های باز Flow دوباره بارگذاری شدند.',
      unregistered: 'کلید روشن است اما ثبت نشده. یک بار خاموش و دوباره روشن کنید.',
      blocked: 'این تب صفحهٔ «کشور پشتیبانی نمی‌شود» را نشان می‌دهد.',
      specUpdated: 'تازه‌ترین تنظیمات دریافت شد و تب‌های Flow دوباره بارگذاری شدند.',
      specFailed: 'سرور تنظیمات در دسترس نیست. بعداً دوباره امتحان کنید یا در تلگرام به ما خبر دهید.',
      stateError: 'وضعیت افزونه خوانده نشد.', saveError: 'تغییر وضعیت ذخیره نشد.',
      unusualActivity: 'Flow فعالیت غیرعادی گزارش کرده است. نکته‌های پایین را ببینید.',
      help: 'راهنمای عیب‌یابی گوگل',
      fixOutdated: 'دریافت تازه‌ترین تنظیمات', fixUnregistered: 'تعمیر', fixReload: 'بارگذاری دوبارهٔ این تب', fixBlocked: 'بارگذاری دوبارهٔ Flow',
      unusualTitle: 'اگر Flow پیام «فعالیت غیرعادی» داد',
      unusual1: 'دو سه دقیقه صبر کنید و بعد دوباره امتحان کنید. تلاش پشت‌سرهم وضع را بدتر می‌کند.',
      unusual2: 'اگر VPN یا پروکسی روشن است، بدون آن امتحان کنید. این افزونه به VPN نیاز ندارد.',
      unusual3: 'باز هم خطا می‌دهد؟ از داخل Flow به گوگل بازخورد بدهید یا از دکمهٔ پایین به ما گزارش دهید.',
      openFlow: 'بازکردن Google Flow', moreServices: 'سرویس‌های دیگر هوش مصنوعی گوگل',
      services: 'سرویس‌ها', servicesHint: 'دسترسی Google Flow را این افزونه باز می‌کند؛ بقیه مستقیم باز می‌شوند.',
      chipUnlocked: 'باز با افزونه', chipDirect: 'باز شدن مستقیم',
      site_flow: 'استودیوی هوش مصنوعی برای ساخت ویدئو و تصویر.',
      site_gemini: 'دستیار هوش مصنوعی گوگل برای گفتگو، نوشتن و پژوهش.',
      site_notebook: 'دفترچه‌های پژوهشی بر پایهٔ منابع خود شما.',
      site_music: 'ساخت آهنگ و موسیقی با هوش مصنوعی.',
      siteNote_music: 'میزبان این سایت بعضی شبکه‌ها را مسدود می‌کند؛ این محدودیت از دسترس افزونه بیرون است.',
      siteNoteShort_music: 'روی بعضی شبکه‌ها مسدود است.',
      site_studio: 'آزمایش مدل‌های Gemini و ساخت با API.',
      site_stitch: 'طراحی رابط اپ و وب فقط با یک توضیح متنی.',
      site_pomelli: 'ساخت محتوای بازاریابی هماهنگ با برند کسب‌وکار شما.',
      siteShort_gemini: 'دستیار هوش مصنوعی گوگل.', siteShort_notebook: 'دفترچهٔ پژوهشی از منابع شما.',
      siteShort_music: 'ساخت موسیقی با هوش مصنوعی.', siteShort_studio: 'مدل‌های Gemini و API.',
      siteShort_stitch: 'طراحی رابط با یک توضیح.', siteShort_pomelli: 'بازاریابی برای برند شما.',
      report: 'گزارش مشکل', reportCopied: 'گزارش کپی شد. آن را در گفتگوی تلگرام ما بچسبانید.',
      reportFailed: 'کپی گزارش انجام نشد؛ تلگرام باز می‌شود.',
      whatsNewTitle: 'تازه‌های این نسخه', dismiss: 'فهمیدم',
      whatsNew1: 'نقطهٔ وضعیت روی آیکون افزونه: سبز یعنی Flow باز است.',
      whatsNew2: 'فهرست سرویس‌های هوش مصنوعی گوگل همراه با توضیح کوتاه.',
      whatsNew3: 'رفع مشکل با یک کلیک و دکمهٔ «گزارش مشکل».',
      installed: 'نصب شد', welcomeTitle: 'AI Flow Bypasser — نصب شد',
      welcomeSub: 'AI Flow Bypasser نصب شده است. وضعیت روشن یا خاموش بودن را از کلید افزونه ببینید.',
      pinTitle: 'افزونه را سنجاق کنید', pinBody: 'روی آیکون پازل کنار نوار آدرس بزنید و سنجاق کنار AI Flow Bypasser را فعال کنید تا همیشه در دسترس باشد.',
      flowTitle: 'Flow را باز کنید', flowBody: 'وارد ⁦flow.google.com⁩ شوید. اگر از قبل باز بود، تب را دوباره بارگذاری کنید.',
      statusTitle: 'وضعیت را ببینید', statusBody: 'نقطهٔ سبز روی آیکون افزونه یعنی Flow روی آن تب باز شده است. برای جزئیات روی آیکون بزنید. این وضعیت، دسترسی به تولید محتوا را تأیید نمی‌کند.',
      welcomeNote: 'اگر خواستید خاموشش کنید، همان کلید داخل افزونه را بزنید؛ تب‌های Flow خودشان دوباره بارگذاری می‌شوند.',
      one: '۱', two: '۲', three: '۳',
    },
  };
  let language = chrome.i18n.getUILanguage().toLowerCase().startsWith('fa') ? 'fa' : 'en';
  const t = key => messages[language][key] ?? messages.en[key] ?? key;
  function apply() {
    document.documentElement.lang = language;
    document.documentElement.dir = language === 'fa' ? 'rtl' : 'ltr';
    document.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n); });
    document.querySelectorAll('[data-i18n-label]').forEach(el => { el.setAttribute('aria-label', t(el.dataset.i18nLabel)); });
    document.querySelectorAll('[data-lang]').forEach(el => { el.setAttribute('aria-pressed', String(el.dataset.lang === language)); });
    document.dispatchEvent(new Event('languagechange'));
  }
  async function choose(next) {
    const previous = language;
    language = next === 'fa' ? 'fa' : 'en';
    try {
      await chrome.storage.local.set({ language });
      apply();
    } catch {
      language = previous;
      apply();
      const error = document.getElementById('error');
      if (error) { error.textContent = t('saveError'); error.hidden = false; }
    }
  }
  const ready = (async () => {
    try {
      const stored = await chrome.storage.local.get('language');
      if (messages[stored.language]) language = stored.language;
    } catch { /* Browser language remains usable if storage fails. */ }
    apply();
    document.querySelectorAll('[data-lang]').forEach(button => {
      button.addEventListener('click', () => choose(button.dataset.lang));
    });
  })();
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === 'local' && messages[changes.language?.newValue] && changes.language.newValue !== language) {
      language = changes.language.newValue;
      apply();
    }
  });
  return { t, ready, get language() { return language; } };
})();
