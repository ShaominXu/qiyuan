import path from 'node:path';
import {z} from 'zod';

const motionStarts=new Set([
  'native_action','turn','move_distance','transform','set_posture','move',
  'align_head_camera','dance','raise_hand_dance',
]);
const writes={
  motion:[...motionStarts,'stop_motion','confirm_motion_finished'],
  speaker:['speak_text','ask_question','play_audio','stop_audio','set_volume'],
  audioBridge:['setup_audio_bridge','play_audio','stop_audio'],
  audioCapture:['audio_capture_start','audio_capture_stop','audio_capture_set_gain'],
  screen:['show_emotion','show_image','restore_screen'],
  video:['video_start','video_stop','open_video_preview','start_auto_greeting','virtual_camera_start'],
  greeting:['start_auto_greeting','stop_auto_greeting'],
  virtualCamera:['virtual_camera_start','virtual_camera_stop'],
};
const reads={
  motion:['get_motion_state','get_input_source','motion_task_status'],
  speaker:['get_volume','demo_check_speech'],
  audioBridge:['audio_check','audio_status'],
  audioCapture:['audio_capture_check','audio_capture_status'],
  screen:['screen_check'],
  video:['video_status','get_camera_frame','camera_snapshot','check_auto_greeting'],
  greeting:['auto_greeting_status','check_auto_greeting'],
  virtualCamera:['virtual_camera_status'],
};

function resources(suffix,args,readOnly){
  const access=new Map();
  for(const [resource,names] of Object.entries(reads)){
    if(names.includes(suffix))access.set(resource,'read');
  }
  for(const [resource,names] of Object.entries(writes)){
    if(names.includes(suffix))access.set(resource,args.check_only?'read':'write');
  }
  if(suffix==='start_auto_greeting'&&!args.dry_run)access.set('speaker','write');
  if(suffix==='speak_text'&&args.check_only)access.set('speaker','read');
  if(['speak_text','ask_question'].includes(suffix)&&args.gestures!==false&&!args.check_only)
    access.set('motion','write');
  return {access,exclusive:!readOnly&&access.size===0&&suffix!=='camera_snapshot'};
}

export function registerBatchTool(registry,tools,aliases,resolve){
  const name='qiyuan_batch';
  const call=z.strictObject({
    tool:z.enum([...tools.keys()]).describe('使用 prime-cli list 显示的工具名。'),
    args:z.record(z.string(),z.unknown()).default({}),
  });
  registry.registerTool(name,{
    title:'批量调用机器人工具',
    description:'调用当前型号的工具。Q1/T1 原厂预设动作搭配语音时先等待该动作完成再播报；其余兼容资源并行。执行前校验参数和资源冲突，按输入顺序返回回执。',
    inputSchema:{calls:z.array(z.preprocess(value=>{
      if(!value||typeof value!=='object')return value;
      return {...value,tool:aliases.get(value.tool)??value.tool};
    },call)).min(1).max(16)},
    annotations:{readOnlyHint:false,destructiveHint:true,idempotentHint:false,openWorldHint:false},
  },async({calls},extra={})=>{
    const planned=calls.map(({tool,args})=>{
      const entry=resolve(tool);
      if(!entry||tool===name)throw new Error(`批次不支持工具 ${tool}。`);
      const parsed=entry.schema.safeParse(args);
      if(!parsed.success)throw new Error(`${tool} 参数无效：${parsed.error.message}`);
      const suffix=entry.name.replace(/^qiyuan_(?:q1_)?/u,'');
      const startsMotion=motionStarts.has(suffix)&&!parsed.data.check_only;
      const requiresSceneConfirmation=itemSceneRequired(entry.name,suffix);
      if(startsMotion&&requiresSceneConfirmation&&parsed.data.scene_clear!==true)
        throw new Error(`${tool} 需要明确确认现场条件 scene_clear=true。`);
      if(suffix==='confirm_motion_finished'&&parsed.data.observed_stable!==true)
        throw new Error(`${tool} 需要明确确认现场动作已结束且姿态稳定。`);
      return {entry,args:parsed.data,suffix,startsMotion,...resources(suffix,parsed.data,entry.annotations?.readOnlyHint)};
    });

    const occupied=new Map();
    const outputs=new Set();
    for(const item of planned){
      if(item.exclusive&&planned.length>1)throw new Error(`${item.entry.name} 的资源冲突规则尚未定义。`);
      for(const [resource,mode] of item.access){
        const previous=occupied.get(resource);
        if(previous&&(mode==='write'||previous.mode==='write'))
          throw new Error(`批次资源冲突（${resource}）：${previous.tool} 与 ${item.entry.name}。`);
        occupied.set(resource,{mode,tool:item.entry.name});
      }
      if(item.suffix==='camera_snapshot'&&item.args.output){
        const output=path.resolve(item.args.output);
        if(outputs.has(output))throw new Error('并行截图须使用不同的输出路径。');
        outputs.add(output);
      }
    }

    extra.signal?.throwIfAborted();
    const invoke=async({entry,args},options)=>{
      try{
        const result=await entry.handler(args,options);
        return {tool:entry.name,ok:result.ok!==false,result};
      }catch(error){
        return {tool:entry.name,ok:false,error:error.message};
      }
    };

    const motion=planned.find(item=>item.startsMotion);
    const question=planned.find(item=>item.suffix==='ask_question');
    const speech=planned.find(item=>['speak_text','ask_question'].includes(item.suffix)&&!item.args.check_only);
    const sequential=motion?.suffix==='native_action'&&speech;
    const nativeResult=sequential?invoke({...motion,args:{...motion.args,wait_for_completion:true}},extra):undefined;
    let motionResult;
    const pending=planned.map(item=>{
      if(sequential){
        if(item===motion)return nativeResult;
        if(item===speech)return (async()=>{
          const action=await nativeResult;
          if(!action.ok||action.result?.completion?.completed!==true)
            return {tool:item.entry.name,ok:false,skipped:true,error:'原厂动作未确认完成，未提交语音。'};
          if(extra.signal?.aborted)return {tool:item.entry.name,ok:false,skipped:true,error:'操作已取消，未提交语音。'};
          return invoke(item,extra);
        })();
      }else if(motion&&question){
        if(item===motion)return undefined;
        if(item===question)return invoke(item,{...extra,onSpeechReady:()=>{motionResult=invoke(motion,extra);}});
      }
      return invoke(item,extra);
    });
    const results=await Promise.all(pending);
    if(!sequential&&motion&&question){
      results[planned.indexOf(motion)]=motionResult?await motionResult:{
        tool:motion.entry.name,ok:false,skipped:true,error:'语音问答未就绪，未提交动作。',
      };
    }
    return results.every(result=>result.ok)
      ? {ok:true,results}
      : {ok:false,error:'批次中有工具调用失败，请查看各项回执。',results};
  });
}

function itemSceneRequired(name,suffix){
  if(name==='qiyuan_native_action')return true;
  return !['native_action','turn','move_distance','transform'].includes(suffix);
}
