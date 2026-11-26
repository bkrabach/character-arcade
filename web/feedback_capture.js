'use strict';
(() => {
  const dialog = document.getElementById('feedbackCapture');
  const captureButton = document.getElementById('feedbackCaptureAllow');
  const cancelButton = document.getElementById('feedbackCaptureCancel');
  const notice = document.getElementById('notice');
  const media = navigator.mediaDevices;
  const origin = location.origin;
  const pngPrefix = 'data:image/png;base64,';
  const maxBase64 = 1_000_000;
  const staleRequest = Symbol('stale screenshot request');
  let handle, pending = null;

  // A fresh, origin-scoped handle identifies this exact top-level document, not
  // just another tab opened at the same cabinet address.
  try {
    if (window.isSecureContext && window.top === window && /^https?:\/\//.test(origin) &&
        typeof media?.getDisplayMedia === 'function' && typeof media.setCaptureHandleConfig === 'function' &&
        typeof window.RestrictionTarget?.fromElement === 'function' && typeof window.ImageCapture === 'function') {
      const candidate = 'arcade-feedback-' + window.crypto.randomUUID();
      media.setCaptureHandleConfig({handle: candidate, exposeOrigin: true, permittedOrigins: [origin]});
      handle = candidate;
    }
  } catch { /* Unsupported or blocked: no capture fallback. */ }

  // The caller owns the lifetime of the original player request. Only an
  // explicit synchronous true authorizes the next capture step.
  function current(isCurrent) {
    try { return isCurrent() === true; }
    catch { return false; }
  }

  function requireCurrent(job) {
    if (pending !== job || !current(job.isCurrent)) throw staleRequest;
  }

  function request(fields, isCurrent) {
    const {id, call_id, seq, request_id} = fields || {};
    const token = value => typeof value === 'string' && /^[\w.:-]{1,128}$/.test(value);
    if (!token(id) || !token(call_id) || !Number.isSafeInteger(seq) || seq < 1 || !token(request_id) ||
        typeof isCurrent !== 'function')
      return {ok: false, status: 'invalid_request'};
    if (!handle || typeof dialog?.showModal !== 'function')
      return {ok: false, status: 'unavailable'};
    if (pending) return {ok: false, status: 'busy'};
    if (!current(isCurrent)) return {ok: false, status: 'stale_request'};
    pending = {fields: {id, call_id, seq, request_id}, isCurrent, stage: 'prompt'};
    try {
      dialog.showModal();
      return {ok: true, status: 'awaiting_user'};
    } catch {
      pending = null;
      return {ok: false, status: 'unavailable'};
    }
  }

  function finish(job, message) {
    if (pending !== job) return;
    pending = null;
    notice.textContent = message;
  }

  function cancelPrompt() {
    if (dialog.open) dialog.close();
  }

  function verified(track) {
    const identity = track.getCaptureHandle?.();
    return track.readyState === 'live' && track.getSettings?.()?.displaySurface === 'browser' &&
      identity?.origin === origin && identity?.handle === handle;
  }

  function stopAll(stream) {
    for (const track of stream.getTracks()) track.stop();
  }

  async function oneFrame(stream, job) {
    let timer, track, invalidate;
    let active = true;
    try {
      // The native picker can outlive the voice request. This check is inside
      // stream cleanup so even a stale picker result releases all tracks.
      requireCurrent(job);
      const tracks = stream.getTracks();
      track = tracks[0];
      if (tracks.length !== 1 || track.kind !== 'video' || !verified(track) || typeof track.restrictTo !== 'function')
        throw Error('unverified surface');
      // Identity can change mid-share. Restrict at the browser compositor before
      // reading pixels; if the source switches away, this document's target cannot
      // supply frames. Do not rely only on a before/after identity check.
      const invalidated = new Promise((_, reject) => {
        invalidate = () => reject(Error('capture source changed'));
        track.addEventListener('capturehandlechange', invalidate);
        track.addEventListener('ended', invalidate);
        timer = setTimeout(invalidate, 4000);
      });
      const restrictedFrame = (async () => {
        const target = await window.RestrictionTarget.fromElement(document.body);
        if (!active || !verified(track)) throw Error('unverified surface');
        requireCurrent(job);
        await track.restrictTo(target);
        if (!active || !verified(track)) throw Error('unverified surface');
        requireCurrent(job);
        const frame = await new window.ImageCapture(track).grabFrame();
        try {
          if (!active || !verified(track)) throw Error('unverified surface');
          requireCurrent(job);
          return frame;
        } catch (error) {
          frame.close();
          throw error;
        }
      })();
      return await Promise.race([invalidated, restrictedFrame]);
    } finally {
      // Release the stream before encoding the one frame or making any request.
      active = false;
      stopAll(stream);
      clearTimeout(timer);
      if (invalidate) {
        track.removeEventListener('capturehandlechange', invalidate);
        track.removeEventListener('ended', invalidate);
      }
    }
  }

  function encode(frame, job) {
    try {
      requireCurrent(job);
      const canvas = document.createElement('canvas');
      const scale = Math.min(1, 1280 / Math.max(frame.width, frame.height));
      for (let factor = scale; factor >= scale / 3; factor *= 0.75) {
        canvas.width = Math.max(1, Math.floor(frame.width * factor));
        canvas.height = Math.max(1, Math.floor(frame.height * factor));
        canvas.getContext('2d').drawImage(frame, 0, 0, canvas.width, canvas.height);
        const data = canvas.toDataURL('image/png');
        if (data.startsWith(pngPrefix) && data.length > pngPrefix.length && data.length <= maxBase64 + pngPrefix.length)
          return data.slice(pngPrefix.length);
      }
      throw Error('screenshot too large');
    } finally { frame.close(); }
  }

  async function capture(event) {
    const job = pending;
    if (!job || job.stage !== 'prompt' || !dialog.open || !event.isTrusted || navigator.userActivation?.isActive !== true)
      return;
    job.stage = 'capture';
    dialog.close();
    let png;
    try {
      requireCurrent(job);
      // Call in the trusted click, before any await (transient user activation).
      const stream = await media.getDisplayMedia({video: {displaySurface: 'browser'}, audio: false,
        preferCurrentTab: true, selfBrowserSurface: 'include', monitorTypeSurfaces: 'exclude', surfaceSwitching: 'exclude'});
      png = encode(await oneFrame(stream, job), job);
      requireCurrent(job);
    } catch (error) {
      finish(job, error === staleRequest ? 'Screenshot request expired. Ask again to attach a screenshot.' :
        error?.name === 'NotAllowedError' ? 'Screenshot was not shared.' :
        'Screenshot not taken. Choose this Character Arcade tab in the browser picker.');
      return;
    }
    try {
      const result = await CabinetKit.api('feedback', {...job.fields, op: 'attach', png});
      if (result?.id !== job.fields.id || result.op !== 'attach' || !result.image_id ||
          result.source?.call_id !== job.fields.call_id || result.source?.seq !== job.fields.seq)
        throw Error('attachment unconfirmed');
      finish(job, 'Screenshot attached to feedback.');
    } catch {
      finish(job, 'Screenshot attachment was not confirmed. Check the feedback item before trying again.');
    }
  }

  captureButton?.addEventListener('click', capture);
  cancelButton?.addEventListener('click', cancelPrompt);
  // Keep trusted native keyboard activation for these two buttons. The ordinary
  // panel input layer otherwise converts Enter/Space to a synthetic .click().
  window.addEventListener('keydown', event => {
    if (dialog?.open && event.isTrusted && (event.target === captureButton || event.target === cancelButton) &&
        (event.code === 'Enter' || event.code === 'Space')) event.stopImmediatePropagation();
  }, true);
  dialog?.addEventListener('close', () => {
    if (!dialog.open && pending?.stage === 'prompt') finish(pending, 'Screenshot cancelled.');
  });
  window.ArcadeFeedbackCapture = Object.freeze({request});
})();
