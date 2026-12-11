'use strict';

// Launch destinations are separate from response-patch adapters. Only Flow has
// a validated adapter; opening another app must never imply its responses change.
// Names stay in English in both languages; descriptions live in I18n as
// `site_<id>` (and `siteNote_<id>` where a site needs a caveat).
const Sites = Object.freeze([
  { id: 'flow', name: 'Google Flow', mark: 'F', hue: '#3fd0c9', url: 'https://flow.google.com/', match: 'https://flow.google.com/*', adapter: 'flow' },
  { id: 'gemini', name: 'Gemini', mark: 'G', hue: '#7b8cff', url: 'https://gemini.google.com/app' },
  { id: 'notebook', name: 'Notebook', mark: 'N', hue: '#b48cff', url: 'https://notebook.google.com/' },
  { id: 'music', name: 'Flow Music', mark: 'M', hue: '#ff8fb1', url: 'https://www.flowmusic.app/', note: true },
  { id: 'studio', name: 'AI Studio', mark: 'A', hue: '#5fb4ff', url: 'https://aistudio.google.com/' },
  { id: 'stitch', name: 'Stitch', mark: 'S', hue: '#ffb45f', url: 'https://stitch.withgoogle.com/' },
  { id: 'pomelli', name: 'Pomelli', mark: 'P', hue: '#8fe08a', url: 'https://labs.google.com/pomelli/' },
]);
