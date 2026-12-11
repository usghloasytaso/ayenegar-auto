'use strict';

/**
 * Runs in Flow's MAIN world at document_start.
 *
 * Flow returns its country-availability setting inside a framed batchexecute
 * response. This script intercepts only that one same-origin XHR response and
 * changes the configured boolean to true. No request bodies, prompts, media,
 * credentials, or response contents are sent anywhere.
 */
(() => {
  const DIAGNOSTIC_ATTRIBUTE = 'data-flow-local-diagnostic';
  const SPEC_MESSAGE = 'cfc-flow-spec';
  const SPEC_REQUEST = 'cfc-flow-spec-request';
  const LOG_TAG = '[AI Flow Bypasser]';

  const FALLBACK_SPEC = Object.freeze({
    origin: 'https://flow.google.com',
    path: '/_/AiSandboxAngularFrontend/data/batchexecute',
    rpcids: 'cPZSdc',
    tag: 'wrb.fr',
    flagIndex: 30,
    minLength: 32,
  });

  if (typeof module === 'object' && module.exports) {
    module.exports = { patch: (body) => patchResponse(body, FALLBACK_SPEC) };
    return;
  }

  // A persisted content-script registration can race a worker wake. Install
  // the interceptor once even if Chrome evaluates this file twice.
  if (window.__flowLocalDiagnostic) return;

  const diagnostic = (window.__flowLocalDiagnostic = {
    version: '1.3.2',
    state: 'armed',
    applied: 0,
  });

  function report(state, before) {
    Object.assign(diagnostic, { state, before });
    console.info(LOG_TAG, JSON.stringify(diagnostic));

    const publish = () => {
      document.documentElement.setAttribute(
        DIAGNOSTIC_ATTRIBUTE,
        JSON.stringify(diagnostic)
      );
    };

    if (document.documentElement) publish();
    else document.addEventListener('DOMContentLoaded', publish, { once: true });
  }

  function isValidSpec(value) {
    return (
      value &&
      typeof value === 'object' &&
      typeof value.origin === 'string' &&
      value.origin === location.origin &&
      typeof value.path === 'string' &&
      value.path.startsWith('/') &&
      typeof value.rpcids === 'string' &&
      value.rpcids.length > 0 &&
      typeof value.tag === 'string' &&
      value.tag.length > 0 &&
      Number.isInteger(value.flagIndex) &&
      value.flagIndex >= 0 &&
      Number.isInteger(value.minLength) &&
      value.minLength > value.flagIndex
    );
  }

  /**
   * Patch one framed batchexecute response while keeping its byte-count line
   * correct. Flow has used both UTF-8 byte counts and JavaScript string
   * lengths, so the original frame's declared length selects the same metric
   * for the replacement.
   */
  function patchResponse(body, spec) {
    const lines = body.split('\n');
    let before;
    let matches = 0;

    for (let index = 0; index < lines.length; index++) {
      if (!lines[index].startsWith('[[')) continue;

      let frame;
      try {
        frame = JSON.parse(lines[index]);
      } catch {
        continue;
      }

      let changed = false;
      for (const entry of frame) {
        if (!Array.isArray(entry) || entry[0] !== spec.tag || entry[1] !== spec.rpcids) {
          continue;
        }

        const payload = JSON.parse(entry[2]);
        const current = payload?.[spec.flagIndex];
        if (
          !Array.isArray(payload) ||
          payload.length < spec.minLength ||
          (current !== null && typeof current !== 'boolean')
        ) {
          throw new Error(`schema mismatch at ${spec.flagIndex} — unchanged`);
        }

        before = current;
        payload[spec.flagIndex] = true;
        entry[2] = JSON.stringify(payload);
        matches++;
        changed = true;
      }

      if (!changed) continue;

      const oldFrame = lines[index].replace(/\r$/, '');
      const declaredLength = Number(lines[index - 1]);
      const byteLength = (value) => new TextEncoder().encode(value).length;
      const metrics = [byteLength, (value) => value.length];
      const metric = metrics.find((measure) =>
        [0, 1, 2].includes(declaredLength - measure(oldFrame))
      );

      if (!metric) throw new Error('Unexpected frame length');

      const newFrame = JSON.stringify(frame);
      lines[index - 1] = String(declaredLength + metric(newFrame) - metric(oldFrame));
      lines[index] = newFrame;
    }

    if (matches !== 1) throw new Error('Expected one config response');
    return { body: lines.join('\n'), before };
  }

  // Flow also uses fetch for this RPC. Keep the same endpoint/schema guard,
  // and leave the original response readable if parsing or validation fails.
  function targetsConfig(url) {
    return url.origin === location.origin && url.origin === spec.origin &&
      url.pathname === spec.path &&
      url.searchParams.get('rpcids')?.split(',').includes(spec.rpcids);
  }

  if (typeof window.fetch === 'function') {
    const originalFetch = window.fetch;
    window.fetch = async function (input, ...rest) {
      const response = await Reflect.apply(originalFetch, this, [input, ...rest]);
      try {
        const url = new URL(typeof input === 'string' ? input : input.url || String(input), location.href);
        if (!targetsConfig(url) || !response.ok || response.type === 'opaque') return response;
        const patched = patchResponse(await response.clone().text(), spec);
        const headers = new Headers(response.headers);
        // These describe the original wire bytes, not the rewritten body.
        headers.delete('content-length');
        headers.delete('content-encoding');
        const rewritten = new Response(patched.body, {
          status: response.status, statusText: response.statusText, headers,
        });
        function preserveMetadata(target) {
          for (const key of ['url', 'redirected', 'type']) {
            Object.defineProperty(target, key, { value: response[key], configurable: true });
          }
          const clone = target.clone.bind(target);
          Object.defineProperty(target, 'clone', { value: () => preserveMetadata(clone()) });
          return target;
        }
        preserveMetadata(rewritten);
        diagnostic.applied++;
        report('applied', patched.before);
        return rewritten;
      } catch (error) {
        report(error.message || 'schema mismatch — unchanged');
        return response;
      }
    };
  }

  // Arm synchronously: Flow may read its config before the worker responds.
  let spec = FALLBACK_SPEC;
  let specResolved = false;
  const targetedRequests = new WeakMap();
  const patchedResponses = new WeakMap();

  const xhrPrototype = XMLHttpRequest.prototype;
  const originalOpen = xhrPrototype.open;

  xhrPrototype.open = function (method, url, ...rest) {
    let parsed = null;
    try {
      parsed = new URL(url, location.href);
    } catch {
      // A malformed URL is unrelated to the response we patch.
    }

    targetedRequests.set(this, parsed);
    patchedResponses.delete(this);
    return Reflect.apply(originalOpen, this, [method, url, ...rest]);
  };

  for (const property of ['responseText', 'response']) {
    const descriptor = Object.getOwnPropertyDescriptor(xhrPrototype, property);
    if (!descriptor?.get || !descriptor.configurable) continue;

    Object.defineProperty(xhrPrototype, property, {
      ...descriptor,
      get() {
        const original = Reflect.apply(descriptor.get, this, []);
        const request = targetedRequests.get(this);
        if (!request || typeof original !== 'string' ||
            request.origin !== location.origin || request.origin !== spec.origin ||
            request.pathname !== spec.path ||
            !request.searchParams.get('rpcids')?.split(',').includes(spec.rpcids)) return original;

        if (this.readyState === 3) {
          diagnostic.heldPartial = true;
          return '';
        }
        if (this.readyState !== 4) return original;

        if (!patchedResponses.has(this)) {
          try {
            const patched = patchResponse(original, spec);
            patchedResponses.set(this, patched.body);
            diagnostic.applied++;
            report('applied', patched.before);
          } catch (error) {
            patchedResponses.set(this, original);
            report(error.message || 'schema mismatch — unchanged');
          }
        }
        return patchedResponses.get(this);
      },
    });
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window) return;
    const message = event.data;
    if (event.origin !== location.origin || !message || message.type !== SPEC_MESSAGE || specResolved) return;

    if (!isValidSpec(message.spec)) {
      specResolved = true;
      report('armed'); // Keep the bundled descriptor on a bridge failure.
      return;
    }

    spec = message.spec;
    specResolved = true;
    report('armed');
  });

  let attempts = 0;
  const requestSpec = () => {
    if (specResolved || attempts >= 4) {
      return;
    }
    attempts++;
    window.postMessage({ type: SPEC_REQUEST }, location.origin);
    setTimeout(requestSpec, 500);
  };

  requestSpec();
  report('armed');
})();
