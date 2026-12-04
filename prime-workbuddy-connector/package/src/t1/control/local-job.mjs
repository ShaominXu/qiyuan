import http from 'node:http';
import { randomUUID } from 'node:crypto';
import { readFile, writeFile, unlink,mkdir } from 'node:fs/promises';
import {join,dirname} from 'node:path';
import {stateDirectory,settings} from './config.mjs';

export const jobFile = join(stateDirectory,'motion-task.json');
export const appId = 'workbuddy-t1-motion-job';
const port = Number(settings.motion_task_port||0);
const kinds=['move','dance','raise_hand_dance','transform','posture','align_camera','native_action'];
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let activeTask;

export async function withLocalJob(kind, action, settings = {}) {
  if(!kinds.includes(kind))throw new Error('不支持的本机动作任务类型。');
  if(activeTask)throw new Error('另一个本机动作任务正在执行。');
  const file = settings.file || jobFile;
  let listenPort = settings.port ?? port;
  const token = randomUUID();
  const controller = new AbortController();
  const abort = () => controller.abort();
  const state = { app_id: appId, kind, pid: process.pid, state: 'running', stop_requested: false };
  // Reserve synchronously, before listening/writing metadata, so an immediate
  // separate stop call can cancel this job while it is still starting.
  activeTask={kind,controller,state};
  const server = http.createServer((req, res) => {
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    if (req.headers.host !== `127.0.0.1:${listenPort}` || req.headers['x-job-token'] !== token) { res.writeHead(403); res.end('{}'); return; }
    if (req.method === 'GET' && req.url === '/status') { res.end(JSON.stringify(state)); return; }
    if (req.method === 'POST' && req.url === '/stop' && req.headers['content-length'] === '0' && !req.headers['transfer-encoding']) {
      state.stop_requested = true;
      controller.abort();
      res.end(JSON.stringify({ app_id: appId, kind, stop_requested: true, completed: state.state === 'finished' }));
      return;
    }
    res.writeHead(404); res.end('{}');
  });
  let written = false;
  try {
    await new Promise((resolve, reject) => { server.once('error', reject); server.listen(listenPort, '127.0.0.1', resolve); });
    listenPort=server.address().port;
    await mkdir(dirname(file),{recursive:true});
    await writeFile(file, JSON.stringify({ app_id: appId, kind, pid: process.pid, port: listenPort, token }), { encoding: 'utf8', mode: 0o600 });
    written = true;
    process.once('SIGINT', abort); process.once('SIGTERM', abort);
    settings.signal?.addEventListener('abort',abort,{once:true});
    if(settings.signal?.aborted)abort();
    try { const result = await action(controller.signal); state.result = result; state.state = 'finished'; return result; }
    catch (error) { state.error = error.message; state.state = 'failed'; throw error; }
    finally { await delay(settings.graceMillis ?? 700); }
  } finally {
    process.removeListener('SIGINT', abort); process.removeListener('SIGTERM', abort);
    settings.signal?.removeEventListener('abort',abort);
    if(activeTask?.controller===controller)activeTask=undefined;
    server.closeIdleConnections();
    if(server.listening)await new Promise(resolve => server.close(resolve));
    if (written) await unlink(file);
  }
}
async function jobMetadata(file) {
  try {
    const data = JSON.parse(await readFile(file, 'utf8'));
    if (data.app_id !== appId || !kinds.includes(data.kind) || !Number.isInteger(data.port) || data.port < 1 || data.port > 65535 || typeof data.token !== 'string') throw new Error('本机任务文件格式异常。');
    return data;
  } catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
async function contact(meta, method, path) {
  const response = await fetch(`http://127.0.0.1:${meta.port}${path}`, { method, headers: { 'X-Job-Token': meta.token, ...(method === 'POST' ? { 'Content-Length': '0' } : {}) }, signal: AbortSignal.timeout(2000) });
  if (!response.ok) throw new Error(`本机任务接口返回 ${response.status}。`);
  const result = await response.json();
  if (result.app_id !== appId || result.kind !== meta.kind) throw new Error('本机任务接口身份不匹配。');
  return result;
}
export async function localStatus(file = jobFile) {
  const meta = await jobMetadata(file);
  if (!meta) return { app_id: appId, state: 'idle', stop_requested: false };
  try { return await contact(meta, 'GET', '/status'); }
  catch (error) { throw new Error(`本机任务未响应：${error.message} 请查询机器人状态；不能据此断定机器人已停止。`); }
}
export async function stopLocalJob(kind = 'any', file = jobFile) {
  if(activeTask&&(kind==='any'||activeTask.kind===kind)){
    activeTask.state.stop_requested=true;activeTask.controller.abort();
  }
  const meta = await jobMetadata(file);
  if (!meta || (kind !== 'any' && meta.kind !== kind)) return { app_id: appId, stop_requested: false, completed: false, message: '没有对应的本技能任务；未向机器人发送指令。' };
  const accepted = await contact(meta, 'POST', '/stop');
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const state = await contact(meta, 'GET', '/status');
    if (state.state === 'finished') return { ...accepted, completed: true, result: state.result };
    if (state.state === 'failed') return { ...accepted, completed: false, error: state.error, message: '停止请求已送达，任务失败；请查询机器人状态。' };
    await delay(100);
  }
  return { ...accepted, completed: false, message: '停止请求已送达，尚未收到任务完成回执。' };
}

export function requestLocalStop(){
  if(!activeTask)return {stop_requested:false,physical_stop_confirmed:false};
  activeTask.state.stop_requested=true;activeTask.controller.abort();
  return {stop_requested:true,kind:activeTask.kind,physical_stop_confirmed:false,
    message:'已请求取消本套件任务；等待任务清理回执，不等同于实体静止。'};
}
