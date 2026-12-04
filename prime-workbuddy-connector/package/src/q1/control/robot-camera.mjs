import http from 'node:http';
import {sessionOperation} from '../../session/client.mjs';
import { host,expectedSerial,robotModel } from '../robot-rpc.mjs';

const camera=robotModel==='T1'?'head_stereo_left':'head_monocular_centra';

async function readLocal(path, signal) {
  const port = process.env.PRIME_SESSION_MODE==='legacy' ? Number(process.env.QIYUAN_CAMERA_LOCAL_PORT || 8765) : (await sessionOperation('video_endpoint',{},signal)).port;
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('本机视频端口无效。');
  return new Promise((resolve, reject) => {
    const request = http.get({ host: '127.0.0.1', port, path,
      signal, headers: { 'Cache-Control': 'no-cache' } }, response => {
      const chunks = [];
      let size = 0;
      response.on('data', chunk => {
        size += chunk.length;
        if (size > 2 * 1024 * 1024) request.destroy(new Error('本地摄像头回执过大。'));
        else chunks.push(chunk);
      });
      response.on('error', reject);
      response.on('end', () => {
        if (response.statusCode !== 200) return reject(new Error(`本地摄像头服务返回 ${response.statusCode}；请打开本地预览并确认未暂停。`));
        resolve({ body: Buffer.concat(chunks), type: String(response.headers['content-type'] || '').split(';')[0] });
      });
    });
    const timer = setTimeout(() => request.destroy(new Error('本地摄像头服务超时。')), 5000);
    request.on('close', () => clearTimeout(timer));
    request.on('error', error => reject(new Error(error.code === 'ECONNREFUSED'
      ? '本地视频服务未启动，请先调用对应型号的 video_start。'
      : error.message)));
  });
}

async function status(signal, read = readLocal) {
  const response = await read('/api/status', signal);
  if (response.type !== 'application/json') throw new Error('本地端口不是预期的摄像头服务。');
  const value = JSON.parse(response.body.toString('utf8'));
  if (value.app_id !== 'qiyuan-'+robotModel.toLowerCase()+'-local-video' || value.host !== host || value.serial !== expectedSerial || value.camera !== camera) {
    throw new Error('本地摄像头服务或机器人身份不匹配。');
  }
  if (value.online !== true || value.state !== 'streaming' || !Number.isFinite(value.frame_age_seconds) || value.frame_age_seconds > 1.5) {
    throw new Error(`尚无新鲜摄像头画面（${value.state || 'unknown'}）；请在本地预览中继续播放。`);
  }
  return value;
}

function wait(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new Error('摄像头采样已取消。'));
    const cancel = () => { clearTimeout(timer); reject(new Error('摄像头采样已取消。')); };
    const timer = setTimeout(() => { signal?.removeEventListener('abort', cancel); resolve(); }, milliseconds);
    signal?.addEventListener('abort', cancel, { once: true });
  });
}

export async function getCameraFrames({ sample_count = 1, interval_seconds = 1 } = {}, signal, read = readLocal) {
  if (!Number.isInteger(sample_count) || sample_count < 1 || sample_count > 3 || !Number.isFinite(interval_seconds) || interval_seconds < 0.5 || interval_seconds > 3) {
    throw new Error('摄像头取样参数无效。');
  }
  const frames = [];
  let previousSequence = -1;
  for (let index = 0; index < sample_count; index++) {
    if (index > 0) await wait(interval_seconds * 1000, signal);
    const before = await status(signal, read);
    if (index > 0 && before.frames <= previousSequence) throw new Error('没有收到更新的视频帧；已停止采样。');
    const image = await read('/frame.jpg', signal);
    if (image.type !== 'image/jpeg' || image.body.length < 4 || image.body[0] !== 0xff || image.body[1] !== 0xd8 || image.body.at(-2) !== 0xff || image.body.at(-1) !== 0xd9) {
      throw new Error('摄像头未返回有效的 JPEG 图片。');
    }
    const after = await status(signal, read);
    if (after.frames < before.frames) throw new Error('视频服务已重启，请重新获取画面。');
    previousSequence = after.frames;
    const metadata = {
      sample: index + 1, samples_requested: sample_count,
      host, serial: expectedSerial, camera: before.camera,
      width: before.width, height: before.height,
      stream_fps: before.fps, sequence_before_read: before.frames, sequence_after_read: after.frames,
      read_at: new Date().toISOString(), orientation: (before.image_rotation_degrees || 0) === 180 ? 'local_rotated_180' : 'camera_original',
      image_rotation_degrees: before.image_rotation_degrees || 0,
      note: '此图片是当前视频流的抽样帧；read_at 为本机读取时间，不能据此声称零延迟或持续观察。'
    };
    frames.push({ metadata, mimeType: 'image/jpeg', data: image.body.toString('base64') });
  }
  return { frames };
}
