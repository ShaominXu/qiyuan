import {selectToolNames} from './cli/tool-names.mjs';

// Load only after the caller has selected its device environment.
export async function createTools(model){
  const {createToolRegistry}=model==='t1'?await import('./t1/tools.mjs'):await import('./q1/tools.mjs');
  const selected=selectToolNames(createToolRegistry(),model);
  const {createRegistry}=await import('./q1/registry.mjs');
  const {registerBatchTool}=await import('./q1/batch.mjs');
  const batch=createRegistry();
  registerBatchTool(batch.registry,selected.tools,selected.aliases,selected.resolve);
  selected.tools.set('qiyuan_batch',batch.tools.get('qiyuan_batch'));
  return selected;
}
