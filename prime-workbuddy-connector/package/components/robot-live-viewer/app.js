'use strict';
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="viewer-token"]').content;
let paused = false, closed = false, pollTimer, lastFrame = 0, lastProgress = Date.now();
const stateNames = { connecting: '正在连接', streaming: '实时连接', reconnecting: '连接中断，正在重连', stopped: '已暂停', error: '连接失败' };

function stream() {
  $('video').src = '/stream.mjpg?t=' + Date.now();
}
function cover(title, detail) {
  $('overlay').hidden = false;
  $('overlayTitle').textContent = title;
  $('overlayDetail').textContent = detail;
  $('video').style.display = 'none';
  $('liveTag').style.display = 'none';
}
async function command(action) {
  const response = await fetch('/api/' + action, {method: 'POST', headers: {'X-Viewer-Token': token}, cache: 'no-store'});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '本地预览操作失败');
}
async function update() {
  if (closed) return;
  try {
    const response = await fetch('/api/status', {cache: 'no-store'});
    if (!response.ok) throw new Error('本地预览服务未响应');
    const data = await response.json();
    if (data.frames !== lastFrame) { lastFrame = data.frames; lastProgress = Date.now(); }
    const fresh = data.online && Date.now() - lastProgress < 3500;
    $('host').textContent = data.host;
    $('status').textContent = fresh ? '实时连接' : (stateNames[data.state] || '等待画面');
    $('badge').className = 'badge' + (fresh ? ' live' : data.state === 'error' || data.state === 'reconnecting' ? ' error' : '');
    $('toggle').textContent = paused ? '继续预览' : '暂停预览';
    $('resolution').textContent = data.width ? `${data.width} × ${data.height}` : '—';
    $('fps').textContent = fresh ? data.fps + ' fps' : '—';
    $('age').textContent = fresh ? data.frame_age_seconds.toFixed(1) + ' 秒前' : '—';
    if (fresh && !paused) {
      $('overlay').hidden = true;
      $('video').style.display = 'block';
      $('liveTag').style.display = 'block';
      if (!$('video').getAttribute('src')) stream();
    } else if (paused) {
      cover('预览已暂停', '点击“继续预览”恢复本窗口画面。');
    } else {
      cover(data.state === 'error' ? '摄像头连接失败' : data.state === 'reconnecting' ? '视频连接中断' : '正在等待实时画面', data.error || '请保持电脑与机器人局域网互通。');
    }
  } catch (error) {
    $('status').textContent = '本地服务未连接';
    $('badge').className = 'badge error';
    cover('本地预览服务未连接', '在 WorkBuddy 中运行“开启机器人视频”。');
  }
  pollTimer = setTimeout(update, 750);
}
$('toggle').onclick = async () => {
  $('toggle').disabled = true;
  $('notice').textContent = '';
  try {
    if (paused) { paused = false; lastProgress = Date.now(); stream(); }
    else { paused = true; $('video').removeAttribute('src'); cover('预览已暂停', '点击“继续预览”恢复本窗口画面。'); }
    clearTimeout(pollTimer); update();
  } catch (error) { $('notice').textContent = error.message; }
  finally { $('toggle').disabled = false; }
};
$('rotate').onclick = () => { const rotated = $('video').classList.toggle('rotated'); $('rotate').textContent = rotated ? '恢复方向' : '旋转 180°'; };
$('fullscreen').onclick = async () => {
  try { if (document.fullscreenElement) await document.exitFullscreen(); else await $('viewer').requestFullscreen(); }
  catch (error) { $('notice').textContent = '当前浏览器无法进入全屏。'; }
};
$('quit').onclick = async () => {
  try {
    closed = true; clearTimeout(pollTimer);
    $('video').removeAttribute('src'); cover('本窗口预览已关闭', '再次观看时在 WorkBuddy 中运行“开启机器人视频”。');
    $('status').textContent = '已关闭'; $('badge').className = 'badge';
    $('toggle').disabled = true; $('quit').disabled = true;
  } catch (error) { $('notice').textContent = error.message; }
};
$('video').onerror = () => { if (!paused && !closed) setTimeout(stream, 2000); };
stream(); update();
