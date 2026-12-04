import {createRegistry,registerSpeechTools} from '../q1/registry.mjs';
import {registerMediaTools} from '../q1/media-tools.mjs';
import {registerControlTools} from './control/tools.mjs';

export function createToolRegistry(){
  const {tools,registry}=createRegistry();
  registerControlTools(registry);
  registerMediaTools(registry,'t1');
  registerSpeechTools(registry,'qiyuan_');
  return tools;
}
