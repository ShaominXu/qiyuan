import fs from 'node:fs';
import path from 'node:path';
import {projectRoot as serviceDirectory} from '../../paths.mjs';
import {host,port,expectedSerial} from '../../q1/robot-rpc.mjs';

const file=process.env.QIYUAN_SUITE_SETTINGS;
export const settings=file?JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/u,'')):{};
if(settings.robot_host&&settings.robot_host!==host)throw new Error('CLI 地址与套件设置不一致，请重新配置。');
if(settings.expected_serial&&settings.expected_serial!==expectedSerial)throw new Error('CLI 序列号与套件设置不一致，请重新配置。');
if(settings.robot_rpc_port!==undefined&&Number(settings.robot_rpc_port)!==port)throw new Error('CLI RPC 端口与套件设置不一致，请重新配置。');
export const stateDirectory=path.resolve(settings.state_dir||path.join(serviceDirectory,'state'));
export const motionLockPath=path.resolve(settings.motion_lock_path||path.join(stateDirectory,'.motion-lock'));
