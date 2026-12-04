'use strict';
const picture = document.getElementById('camera');
const offline = document.getElementById('offline');
let sequence = -1, displayedAt = 0, displayedFrames = 0;
let currentUrl, timer, running = false;

function hide() {
  picture.style.display = 'none';
  offline.hidden = false;
  offline.querySelector('strong').textContent = '机器人画面暂时中断';
  offline.querySelector('p').textContent = '正在重新连接，请稍候';
}

async function refresh() {
  if (running) return;
  running = true;
  const started = performance.now();
  let nextUrl;
  let retry = 100;
  try {
    // One request and one decoded frame at a time: no growing playback queue.
    // Refresh each JPEG independently so a broken MJPEG connection cannot freeze
    // this window while the RTSP reader continues receiving frames.
    const response = await fetch('/frame.jpg?t=' + Date.now(), {
      cache: 'no-store', signal: AbortSignal.timeout(1500)
    });
    if (!response.ok) throw new Error('No fresh camera frame');
    const nextSequence = Number(response.headers.get('X-Frame-Sequence'));
    if (!Number.isSafeInteger(nextSequence) || nextSequence < 1) {
      throw new Error('Missing frame sequence');
    }
    if (nextSequence !== sequence) {
      nextUrl = URL.createObjectURL(await response.blob());
      const decoded = new Image();
      decoded.src = nextUrl;
      await decoded.decode();
      picture.src = nextUrl;
      if (currentUrl) URL.revokeObjectURL(currentUrl);
      currentUrl = nextUrl;
      nextUrl = undefined;
      sequence = nextSequence;
      displayedAt = performance.now();
      displayedFrames += 1;
      // Local inspection can distinguish delivered images from backend frames.
      document.documentElement.dataset.displayedFrames = String(displayedFrames);
      document.documentElement.dataset.frameSequence = String(sequence);
      picture.style.display = 'block';
      offline.hidden = true;
    } else {
      await response.body.cancel();
    }
  } catch {
    retry = 250;
  } finally {
    if (nextUrl) URL.revokeObjectURL(nextUrl);
    if (performance.now() - displayedAt >= 3000) hide();
    running = false;
    timer = setTimeout(refresh, Math.max(0, retry - (performance.now() - started)));
  }
}

function resume() {
  clearTimeout(timer);
  if (!running) refresh();
}
window.addEventListener('online', resume);
window.addEventListener('pageshow', resume);
document.addEventListener('visibilitychange', resume);
refresh();
