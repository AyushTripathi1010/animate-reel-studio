"""Sound recorder for My sounds (docs/SOUND_LIBRARY_SPEC.md 7.3): a Streamlit components v2 widget that records
from any microphone with the browser's voice processing OFF (echo cancellation, noise suppression and auto gain
mangle sound effects), at 48 kHz, with a device picker, a level meter with a clip light, a 3-2-1 countdown, a timer
with auto stop, playback, Record again and "Use this take". The take comes back as a 16-bit 48 kHz mono WAV (base64) in a
trigger value. Fallback (older Streamlit or REEL_SOUND_RECORDER=basic): st.audio_input (the browser may process it).
"""
from __future__ import annotations

import base64
import os

import streamlit as st

MAX_S = 30

HTML = """
<div class="rec">
  <div class="rec-row">
    <select class="rec-dev" title="Microphone"><option value="">Default microphone</option></select>
    <select class="rec-cd" title="Countdown"><option value="3">3 s countdown</option><option value="0">No countdown</option>
      <option value="5">5 s countdown</option></select>
  </div>
  <div class="rec-meter"><div class="rec-bar"></div><span class="rec-clip">CLIP</span></div>
  <div class="rec-status">Press Start recording, then play the sound near the microphone.</div>
  <div class="rec-row">
    <button class="rec-go rec-primary">&#9679; Start recording</button>
    <button class="rec-stop" disabled>&#9632; Stop recording</button>
    <span class="rec-time">0.0 s</span>
  </div>
  <audio class="rec-play" controls style="display:none"></audio>
  <div class="rec-row rec-after" style="display:none">
    <button class="rec-retake">Record again</button>
    <button class="rec-use rec-primary">Use this take</button>
  </div>
  <div class="rec-settings"></div>
</div>
"""

CSS = """
.rec{font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#E9ECF2;background:#13161D;
  border:1px solid #262C37;border-radius:14px;padding:12px;display:flex;flex-direction:column;gap:9px}
.rec-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.rec select{background:#1A1E27;color:#E9ECF2;border:1px solid #30374A;border-radius:8px;padding:5px 8px;max-width:100%}
.rec button{background:#1A1E27;color:#E9ECF2;border:1px solid #30374A;border-radius:999px;padding:6px 14px;
  cursor:pointer;font-weight:600}
.rec button:disabled{opacity:.45;cursor:default}
.rec .rec-primary{background:linear-gradient(135deg,#FF4F87,#FF8A3D);border-color:transparent;color:#fff}
.rec-meter{position:relative;height:14px;background:#0D0F14;border-radius:7px;overflow:hidden;border:1px solid #262C37}
.rec-bar{height:100%;width:0;background:#34D399;transition:width .05s linear}
.rec-clip{position:absolute;right:6px;top:-1px;font-size:11px;font-weight:800;color:#5A6273}
.rec-clip.on{color:#F2555A}
.rec-status{color:#8A93A6;font-size:13px}
.rec-status.warn{color:#F5B841}
.rec-time{font-variant-numeric:tabular-nums;color:#C9CCD6;margin-left:auto}
.rec-settings{color:#5A6273;font-size:11px}
.rec audio{width:100%;height:34px}
"""

JS = """
const WORKLET = `class Tap extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0] && inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true; }
}
registerProcessor('rs-tap', Tap);`;

function wav16(chunks, sr) {
  let n = 0; for (const c of chunks) n += c.length;
  const buf = new ArrayBuffer(44 + n * 2); const v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, sr, true);
  v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, 'data');
  v.setUint32(40, n * 2, true);
  let o = 44;
  for (const c of chunks) for (let i = 0; i < c.length; i++) {
    const s = Math.max(-1, Math.min(1, c[i])); v.setInt16(o, s < 0 ? s * 0x8000 : s * 0x7FFF, true); o += 2; }
  return new Uint8Array(buf);
}

function b64(u8) {
  let s = ''; const k = 0x8000;
  for (let i = 0; i < u8.length; i += k) s += String.fromCharCode.apply(null, u8.subarray(i, i + k));
  return btoa(s);
}

export default function (component) {
  const { parentElement, data, setTriggerValue } = component;
  const root = parentElement;
  const $ = (s) => root.querySelector(s);
  const maxS = Math.max(1, Math.min(120, (data && data.max_s) || 30));
  const st = { stream: null, ctx: null, node: null, an: null, chunks: [], rec: false, t0: 0, raf: 0, clipT: 0,
               quietT: 0, peak: 0, clipped: false, timer: 0, blobUrl: null, sr: 48000 };
  const status = (t, warn) => { const e = $('.rec-status'); e.textContent = t; e.classList.toggle('warn', !!warn); };

  async function listDevices() {
    try {
      const devs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput');
      const sel = $('.rec-dev'); const cur = sel.value;
      sel.innerHTML = '<option value="">Default microphone</option>' +
        devs.map(d => `<option value="${d.deviceId}">${(d.label || 'Microphone').replace(/</g, '')}</option>`).join('');
      sel.value = cur;
    } catch (e) {}
  }

  async function open() {
    const dev = $('.rec-dev').value;
    const c = { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1,
                sampleRate: 48000 };
    if (dev) c.deviceId = { exact: dev };
    st.stream = await navigator.mediaDevices.getUserMedia({ audio: c, video: false });
    st.ctx = new AudioContext({ sampleRate: 48000 });
    st.sr = st.ctx.sampleRate;
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
    await st.ctx.audioWorklet.addModule(url);
    const src = st.ctx.createMediaStreamSource(st.stream);
    st.an = st.ctx.createAnalyser(); st.an.fftSize = 2048;
    st.node = new AudioWorkletNode(st.ctx, 'rs-tap');
    st.node.port.onmessage = (ev) => { if (st.rec) st.chunks.push(ev.data); };
    const mute = st.ctx.createGain(); mute.gain.value = 0;
    src.connect(st.an); src.connect(st.node); st.node.connect(mute); mute.connect(st.ctx.destination);
    const s = st.stream.getAudioTracks()[0].getSettings();
    $('.rec-settings').textContent = `Mic: ${s.sampleRate || st.sr} Hz · echo cancellation ${s.echoCancellation ? 'ON' : 'off'}` +
      ` · noise suppression ${s.noiseSuppression ? 'ON' : 'off'} · auto gain ${s.autoGainControl ? 'ON' : 'off'}`;
    root.querySelector('.rec').dataset.settings = JSON.stringify(s);
    if (s.echoCancellation || s.noiseSuppression || s.autoGainControl)
      status('Your browser kept its voice processing on: sounds may be changed.', true);
    listDevices();
    meter();
  }

  function meter() {
    const buf = new Float32Array(st.an.fftSize);
    const tick = () => {
      st.an.getFloatTimeDomainData(buf);
      let p = 0; for (let i = 0; i < buf.length; i++) p = Math.max(p, Math.abs(buf[i]));
      const db = 20 * Math.log10(p + 1e-9);
      const pct = Math.max(0, Math.min(100, (db + 60) / 60 * 100));
      const bar = $('.rec-bar'); bar.style.width = pct + '%';
      bar.style.background = db > -3 ? '#F2555A' : db > -12 ? '#F5B841' : '#34D399';
      const now = performance.now();
      if (p >= 0.99) { st.clipT = now; if (st.rec) st.clipped = true; }
      $('.rec-clip').classList.toggle('on', now - st.clipT < 1000);
      if (st.rec) {
        st.peak = Math.max(st.peak, p);
        if (db < -40) { if (!st.quietT) st.quietT = now; if (now - st.quietT > 2000) status('Too quiet: bring the phone closer or turn it up.', true); }
        else { st.quietT = 0; status('Recording…'); }
        const secs = (now - st.t0) / 1000; $('.rec-time').textContent = secs.toFixed(1) + ' s';
        if (secs >= maxS) stop();
      }
      st.raf = requestAnimationFrame(tick);
    };
    cancelAnimationFrame(st.raf); tick();
  }

  async function record() {
    $('.rec-go').disabled = true; $('.rec-after').style.display = 'none'; $('.rec-play').style.display = 'none';
    try { if (!st.stream) await open(); }
    catch (e) { status('Allow the microphone for 127.0.0.1 in Chrome\\'s address bar, then try again. (' + e.name + ')', true);
                $('.rec-go').disabled = false; return; }
    if (st.ctx.state === 'suspended') await st.ctx.resume();
    let n = parseInt($('.rec-cd').value || '0', 10);
    while (n > 0) { status(`Starting in ${n}…`); await new Promise(r => setTimeout(r, 1000)); n -= 1; }
    st.chunks = []; st.peak = 0; st.clipped = false; st.quietT = 0; st.t0 = performance.now(); st.rec = true;
    root.querySelector('.rec').dataset.state = 'recording';
    status('Recording…'); $('.rec-stop').disabled = false;
  }

  function stop() {
    if (!st.rec) return;
    st.rec = false; $('.rec-stop').disabled = true; $('.rec-go').disabled = false;
    root.querySelector('.rec').dataset.state = 'stopped';
    const wav = wav16(st.chunks, st.sr);
    st.wav = wav;
    if (st.blobUrl) URL.revokeObjectURL(st.blobUrl);
    st.blobUrl = URL.createObjectURL(new Blob([wav], { type: 'audio/wav' }));
    const a = $('.rec-play'); a.src = st.blobUrl; a.style.display = '';
    $('.rec-after').style.display = '';
    const secs = (wav.length - 44) / 2 / st.sr;
    status(`Take: ${secs.toFixed(1)} s · peak ${(20 * Math.log10(st.peak + 1e-9)).toFixed(1)} dBFS` +
           (st.clipped ? ' · CLIPPED: turn it down and retake' : ''), st.clipped);
  }

  $('.rec-go').onclick = record;
  $('.rec-stop').onclick = stop;
  $('.rec-retake').onclick = () => { st.wav = null; $('.rec-after').style.display = 'none';
    $('.rec-play').style.display = 'none'; $('.rec-time').textContent = '0.0 s'; status('Press Start recording to try again.'); };
  $('.rec-use').onclick = () => {
    if (!st.wav) return;
    $('.rec-use').disabled = true;
    setTriggerValue('take', { wav_b64: b64(st.wav), sr: st.sr, seconds: (st.wav.length - 44) / 2 / st.sr,
                              peak_db: 20 * Math.log10(st.peak + 1e-9), clipped: st.clipped,
                              nonce: Date.now() + '-' + Math.random().toString(36).slice(2) });
    status('Sending the take…');
    setTimeout(() => { $('.rec-use').disabled = false; }, 1500);
  };
  $('.rec-dev').onchange = async () => {
    if (st.stream) { st.stream.getTracks().forEach(t => t.stop()); st.stream = null; if (st.ctx) st.ctx.close(); st.ctx = null; }
    try { await open(); } catch (e) { status('That microphone could not be opened (' + e.name + ').', true); }
  };
  if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) listDevices();
  else status('This browser cannot record here. Use Chrome on http://127.0.0.1.', true);
  return () => { cancelAnimationFrame(st.raf); if (st.stream) st.stream.getTracks().forEach(t => t.stop());
                 if (st.ctx) st.ctx.close(); };
}
"""

_COMPONENT = None


def basic_mode() -> bool:
    return os.environ.get("REEL_SOUND_RECORDER", "").lower() == "basic"


def _component():
    global _COMPONENT
    if _COMPONENT is None:
        _COMPONENT = st.components.v2.component("rs_sound_recorder", html=HTML, css=CSS, js=JS)
    return _COMPONENT


def recorder(key: str = "snd_rec", max_s: int = MAX_S) -> tuple[bytes, str] | None:
    """Show the recorder. -> (wav bytes, nonce) once per new take, else None."""
    if not basic_mode():
        try:
            comp = _component()
        except Exception:  # noqa: BLE001  (no components v2: the basic recorder)
            comp = None
        if comp is not None:
            res = comp(key=key, data={"max_s": int(max_s)}, on_take_change=lambda: None)
            take = getattr(res, "take", None)
            if isinstance(take, dict) and take.get("wav_b64") and take.get("nonce"):
                try:
                    return base64.b64decode(take["wav_b64"]), str(take["nonce"])
                except (ValueError, TypeError):
                    return None
            return None
    st.caption("Basic recorder: the browser may change the sound (noise suppression on).")
    f = st.audio_input("Record", sample_rate=48000, key=f"{key}_basic")
    if f is None:
        return None
    blob = f.getvalue()
    import hashlib
    return blob, hashlib.sha1(blob).hexdigest()
