import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {modelFromSettings,parseModel} from './robot-model.mjs';

export const configDirectory=path.join(os.homedir(),'.prime-cli');
export const defaultSettings=path.join(configDirectory,'config.json');
export const modelFile=path.join(configDirectory,'model.json');
const q1Settings=path.join(configDirectory,'q1.json');
export const t1Settings=path.join(configDirectory,'t1.json');
const legacySettings=[path.join(os.homedir(),'.prime-mcp','config.json'),path.join(os.homedir(),'.config','prime-mcp','suite-settings.json')];

export async function readSettings(file){
  try{
    const value=JSON.parse((await fs.readFile(file,'utf8')).replace(/^\uFEFF/u,''));
    if(!value||typeof value!=='object'||Array.isArray(value))throw new Error('Expected a JSON object in '+file);
    return value;
  }catch(error){
    if(error.code!=='ENOENT')throw error;
  }
}

export async function findSettings({settings:override,model:requested}={}){
  const explicit=override??process.env.QIYUAN_SUITE_SETTINGS;
  const requestedModel=requested===undefined?undefined:parseModel(requested);
  if(explicit!==undefined){
    const file=path.resolve(explicit),saved=await readSettings(file);
    const model=saved?modelFromSettings(saved):requestedModel??'q1';
    if(requestedModel&&model!==requestedModel)throw new Error('Requested model does not match '+file);
    return {file,saved,model};
  }
  const preference=requestedModel??(await readSettings(modelFile))?.model;
  const selected=preference===undefined||preference==='auto'?undefined:parseModel(preference);
  const candidates=selected==='t1'?[t1Settings,defaultSettings]:[defaultSettings,q1Settings,...legacySettings,t1Settings];
  for(const file of candidates){
    const saved=await readSettings(file);
    if(!saved)continue;
    const model=modelFromSettings(saved);
    if(!selected||model===selected)return {file,saved,model};
  }
  const model=selected??'q1';
  const q1Path=await readSettings(defaultSettings)?q1Settings:defaultSettings;
  const file=model==='t1'?t1Settings:q1Path;
  if(await readSettings(file))throw new Error('The default settings path is occupied by another model. Pass --settings with a separate file.');
  return {file,model};
}

