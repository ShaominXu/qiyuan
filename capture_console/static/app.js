'use strict';

const $ = (id) => document.getElementById(id);
let token = '';
let snapshot = null;
let toastTimer = null;
let lastCaptureStatus = '';

const photoCache = new Map();

function toast(text, isError = false) {
  $('toast').textContent = text;
  $('toast').classList.toggle('error', isError);
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4500);
}

async function api(path, data) {
  const response = await fetch('/api/' + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Console-Token': token },
    body: JSON.stringify(data || {}),
    cache: 'no-store',
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || '请求失败');
  return value;
}

function fmtSize(bytes) {
  if (bytes == null) return '';
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return (bytes / 1024).toFixed(0) + ' KB';
  return (bytes / 1048576).toFixed(1) + ' MB';
}

function syncVoiceMode() {
  const voice = $('voice').checked;
  $('count').disabled = voice;
  $('interval').disabled = voice;
  $('voiceTimeout').disabled = !voice;
  $('captureButton').textContent = voice ? '开始语音拍照' : '拍照';
}

function fmtSession(name) {
  const m = name.match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:_(.*))?$/);
  if (!m) return name;
  const stamp = `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}:${m[6]}`;
  return m[7] ? `${stamp} · ${m[7]}` : stamp;
}

async function blobPhoto(session, file) {
  const key = session + '/' + file;
  if (photoCache.has(key)) return photoCache.get(key);
  const response = await fetch(
    `/api/photo?session=${encodeURIComponent(session)}&file=${encodeURIComponent(file)}`,
    { headers: { 'X-Console-Token': token }, cache: 'no-store' },
  );
  if (!response.ok) {
    let msg = '加载失败';
    try { msg = (await response.json()).error || msg; } catch { /* ignore */ }
    throw new Error(msg);
  }
  const url = URL.createObjectURL(await response.blob());
  photoCache.set(key, url);
  return url;
}

function render() {
  const s = snapshot;
  if (!s) return;
  const live = s.connected;
  $('connectionStatus').textContent = s.connecting ? '连接中…' : (live ? '已连接' : '未连接');
  $('statusDot').classList.toggle('online', live);
  $('connectionDetail').textContent = live
    ? `${s.host} · ${s.username} · SSH 已建立`
    : (s.error || '等待连接');
  $('connectButton').disabled = s.connecting;

  if (s.error && !s.connected && !s.connecting) {
    $('notice').textContent = '连接异常：' + s.error;
    $('notice').hidden = false;
  } else {
    $('notice').hidden = true;
  }

  // 相机连接开关：断连时自动关掉
  $('cameraEnable').disabled = !live;
  if (!live && $('cameraEnable').checked) {
    $('cameraEnable').checked = false;
    cameraGeneration++;
    setCameraControls();
    clearAllCameras('相机连接未开启');
  }

  const cap = s.capture;
  if (cap) {
    $('captureStatus').textContent =
      cap.status === 'running' ? '拍摄中' :
      cap.status === 'done' ? '完成' :
      cap.status === 'failed' ? '失败' : '空闲';
    $('captureStatus').classList.toggle('running', cap.status === 'running');
    $('captureButton').disabled = cap.status === 'running' || !live;
    $('stopButton').disabled = cap.status !== 'running';
    $('captureMessage').textContent = cap.message || '';
    const key = cap.status + (cap.result_session || '');
    if (key !== lastCaptureStatus) {
      lastCaptureStatus = key;
      if (cap.status === 'done') toast(cap.message, false);
      else if (cap.status === 'failed') toast(cap.message, true);
    }
    const log = cap.log || [];
    if (log.length && $('captureLog').dataset.n !== String(log.length)) {
      $('captureLog').dataset.n = String(log.length);
      $('captureLog').textContent = log.join('\n');
      $('captureLog').scrollTop = $('captureLog').scrollHeight;
    }
  } else {
    $('captureButton').disabled = !live;
    $('stopButton').disabled = true;
  }

  renderSessions(s.sessions || []);
}

function renderSessions(sessions) {
  const host = $('sessions');
  if (sessions.length === 0) {
    host.innerHTML = '<div class="empty">还没有照片，点「拍照」开始。</div>';
    return;
  }
  const current = Array.from(host.querySelectorAll('[data-session]'))
    .map((el) => el.dataset.session);
  const incoming = sessions.map((s) => s.name);
  if (current.join('|') === incoming.join('|') && host.children.length === sessions.length) {
    return;
  }
  host.innerHTML = '';
  for (const session of sessions) {
    const card = document.createElement('div');
    card.className = 'session-card';
    card.dataset.session = session.name;

    const thumbWrap = document.createElement('div');
    thumbWrap.className = 'session-thumb';
    const count = session.photos.length;
    if (count > 0) {
      const img = document.createElement('img');
      img.alt = '';
      img.loading = 'lazy';
      img.dataset.lazy = session.name + '/' + session.photos[0].file;
      img.addEventListener('error', () => { img.remove(); });
      thumbWrap.appendChild(img);
    } else {
      thumbWrap.innerHTML = '<div class="thumb-empty">无照片</div>';
    }

    const meta = document.createElement('div');
    meta.className = 'session-meta';
    const title = document.createElement('div');
    title.className = 'session-title';
    title.textContent = fmtSession(session.name);
    const info = document.createElement('div');
    info.className = 'session-info';
    const parts = [`${count} 张`];
    if (session.summary && session.summary.frames_ok != null) {
      parts.push(`成功 ${session.summary.frames_ok}`);
    }
    const first = session.photos[0];
    if (first) parts.push(fmtSize(first.size));
    info.textContent = parts.join(' · ');
    meta.append(title, info);
    card.append(thumbWrap, meta);

    card.addEventListener('click', () => expandSession(card, session));
    host.appendChild(card);
  }
  observeLazy();
}

function expandSession(card, session) {
  if (card.dataset.open === '1') {
    card.dataset.open = '';
    const strip = card.querySelector('.photo-strip');
    if (strip) strip.remove();
    return;
  }
  card.dataset.open = '1';
  let strip = card.querySelector('.photo-strip');
  if (!strip) {
    strip = document.createElement('div');
    strip.className = 'photo-strip';
    card.appendChild(strip);
  }
  strip.innerHTML = '';
  for (const photo of session.photos) {
    const item = document.createElement('div');
    item.className = 'photo-item';
    const img = document.createElement('img');
    img.alt = photo.file;
    img.dataset.lazy = session.name + '/' + photo.file;
    img.addEventListener('error', () => { img.remove(); });
    const label = document.createElement('div');
    label.className = 'photo-label';
    label.textContent = fmtSize(photo.size);
    item.append(img, label);
    item.addEventListener('click', (e) => {
      e.stopPropagation();
      openLightbox(session.name, photo.file);
    });
    strip.appendChild(item);
  }
  observeLazy();
}

function openLightbox(session, file) {
  $('lightbox').hidden = false;
  $('lightboxTitle').textContent = file;
  $('lightboxImage').removeAttribute('src');
  $('lightboxImage').alt = file;
  blobPhoto(session, file)
    .then((url) => { $('lightboxImage').src = url; })
    .catch((e) => toast(e.message, true));
}

let lazyObserver = null;
function observeLazy() {
  if (!('IntersectionObserver' in window)) {
    document.querySelectorAll('img[data-lazy]').forEach(loadLazy);
    return;
  }
  if (!lazyObserver) {
    lazyObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) loadLazy(entry.target);
      });
    }, { rootMargin: '200px' });
  }
  document.querySelectorAll('img[data-lazy]').forEach((img) => lazyObserver.observe(img));
}

function loadLazy(img) {
  const key = img.dataset.lazy;
  if (!key) return;
  const [session, file] = key.split('/');
  if (!file) return;
  delete img.dataset.lazy;
  if (lazyObserver) lazyObserver.unobserve(img);
  blobPhoto(session, file)
    .then((url) => { img.src = url; })
    .catch(() => { img.remove(); });
}

async function poll() {
  try {
    const response = await fetch('/api/state', { cache: 'no-store' });
    if (!response.ok) throw new Error('状态查询失败');
    snapshot = await response.json();
    render();
  } catch {
    $('connectionStatus').textContent = '服务离线';
    $('statusDot').classList.remove('online');
  } finally {
    setTimeout(poll, 500);
  }
}

// ---- 实时画面（相机连接使能开关，左目 + 右目） ----
const CAMERA_IDS = ['head_stereo_left', 'head_stereo_right'];
const cameraUrls = { head_stereo_left: null, head_stereo_right: null };
let cameraPaused = false;
let cameraGeneration = 0;
let cameraStarted = 0;
let cameraFrameAt = 0;

function camEl(camera, cls) {
  return document.querySelector(`.${cls}[data-camera="${camera}"]`);
}

function setCameraControls() {
  const on = $('cameraEnable').checked;
  $('cameraSwitchLabel').textContent = on ? '相机连接：开' : '相机连接：关';
  $('cameraPause').disabled = !on;
  $('cameraPause').textContent = cameraPaused ? '继续' : '暂停';
  document.querySelectorAll('.rotate-btn').forEach((b) => { b.disabled = !on; });
}

function setCameraMessage(camera, message) {
  const img = camEl(camera, 'camera-img');
  img.hidden = true;
  img.removeAttribute('src');
  camEl(camera, 'camera-overlay').hidden = false;
  camEl(camera, 'camera-message').textContent = message;
  if (cameraUrls[camera]) {
    URL.revokeObjectURL(cameraUrls[camera]);
    cameraUrls[camera] = null;
  }
}

function clearAllCameras(message) {
  CAMERA_IDS.forEach((c) => setCameraMessage(c, message));
  $('cameraTime').textContent = '';
}

async function fetchOneCamera(camera, generation) {
  const response = await fetch(`/api/camera/frame?camera=${encodeURIComponent(camera)}`, {
    headers: { 'X-Console-Token': token },
    cache: 'no-store',
    signal: AbortSignal.timeout(2500),
  });
  if (!response.ok) {
    const value = await response.json().catch(() => ({}));
    if (response.status === 503 && /等待|未开启/.test(value.error || '')) return;
    throw new Error(value.error || '视频流暂不可用');
  }
  const blob = await response.blob();
  if (generation !== cameraGeneration || cameraPaused || document.hidden || !$('cameraEnable').checked) return;
  const previous = cameraUrls[camera];
  cameraUrls[camera] = URL.createObjectURL(blob);
  const img = camEl(camera, 'camera-img');
  img.src = cameraUrls[camera];
  img.hidden = false;
  camEl(camera, 'camera-overlay').hidden = true;
  cameraFrameAt = Date.now();
  $('cameraTime').textContent = '接收 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false });
  if (previous) URL.revokeObjectURL(previous);
}

async function cameraLoop() {
  const generation = cameraGeneration;
  try {
    if (!token || !snapshot?.connected) return;
    if (!$('cameraEnable').checked) return;
    if (cameraPaused || document.hidden) return;
    if (Date.now() - cameraStarted > 5000) {
      await api('camera/enable', { enabled: true });
      cameraStarted = Date.now();
    }
    await Promise.all(CAMERA_IDS.map(async (camera) => {
      try {
        await fetchOneCamera(camera, generation);
      } catch (error) {
        if (generation === cameraGeneration) {
          const message = String(error.message || '');
          const friendly = /400|Bad Request|单客户端|已有客户端|Invalid data|占用/.test(message)
            ? '正在等待画面…'
            : message;
          setCameraMessage(camera, friendly);
        }
      }
    }));
  } finally {
    setTimeout(cameraLoop, 300);
  }
}

// ---- 事件绑定 ----
$('connectButton').onclick = async () => {
  try { await api('connect'); toast('正在连接机器人…'); }
  catch (e) { toast(e.message, true); }
};

$('captureButton').onclick = async () => {
  const voice = $('voice').checked;
  const body = {
    count: parseInt($('count').value, 10) || 1,
    interval: parseFloat($('interval').value) || 10,
    voice_timeout: parseFloat($('voiceTimeout').value) || 30,
    camera: $('captureCamera').value,
    tag: $('tag').value.trim(),
    flash: $('flash').checked,
    emotion: $('emotion').checked,
    tts: $('tts').checked,
    voice: voice,
  };
  $('captureButton').disabled = true;
  $('captureLog').textContent = '';
  delete $('captureLog').dataset.n;
  try { await api('capture', body); toast('拍摄任务已提交'); }
  catch (e) { $('captureButton').disabled = false; toast(e.message, true); }
};

$('stopButton').onclick = async () => {
  try { await api('stop'); toast('已请求停止'); }
  catch (e) { toast(e.message, true); }
};

$('voice').onchange = syncVoiceMode;

$('cameraEnable').onchange = async () => {
  const on = $('cameraEnable').checked;
  cameraGeneration++;
  cameraStarted = 0;
  setCameraControls();
  if (on) {
    cameraPaused = false;
    clearAllCameras('正在连接视频流…');
    try {
      await api('camera/enable', { enabled: true });
      cameraStarted = Date.now();
    } catch (e) {
      $('cameraEnable').checked = false;
      setCameraControls();
      clearAllCameras('相机连接未开启');
      toast(e.message, true);
    }
  } else {
    clearAllCameras('相机连接未开启');
    api('camera/enable', { enabled: false }).catch(() => {});
  }
};

$('cameraPause').onclick = () => {
  cameraPaused = !cameraPaused;
  cameraGeneration++;
  cameraStarted = 0;
  setCameraControls();
  if (cameraPaused) {
    clearAllCameras('画面已暂停');
  } else {
    clearAllCameras('正在恢复画面…');
  }
};

document.querySelectorAll('.rotate-btn').forEach((btn) => {
  btn.onclick = () => {
    camEl(btn.dataset.camera, 'camera-img').classList.toggle('rotated');
  };
});

$('refreshButton').onclick = async () => {
  try { await api('refresh'); toast('已刷新照片列表'); }
  catch (e) { toast(e.message, true); }
};

$('lightboxClose').onclick = () => { $('lightbox').hidden = true; };
$('lightbox').addEventListener('click', (e) => {
  if (e.target === $('lightbox')) $('lightbox').hidden = true;
});

// ---- 启动 ----
fetch('/api/bootstrap', { cache: 'no-store' })
  .then((r) => { if (!r.ok) throw new Error('初始化失败'); return r.json(); })
  .then((data) => {
    token = data.token;
    $('connectionDetail').textContent = `${data.host} · ${data.username}`;
    syncVoiceMode();
    setCameraControls();
    poll();
    cameraLoop();
  })
  .catch((e) => toast(e.message, true));

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    cameraGeneration++;
    if ($('cameraEnable').checked) clearAllCameras('页面隐藏，预览已暂停');
  }
});
