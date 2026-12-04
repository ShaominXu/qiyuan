const sharedQ1Suffixes=new Set([
  'motion_task_status','stop_motion','screen_check','get_camera_frame',
  'audio_check','setup_audio_bridge','play_audio','stop_audio','audio_status',
  'video_start','video_stop','video_status','open_video_preview','camera_snapshot',
  'start_auto_greeting','stop_auto_greeting','auto_greeting_status','check_auto_greeting',
  'greeting_preview','virtual_camera_start','virtual_camera_stop','virtual_camera_status',
  'media_auth_status','demo_check_speech','speak_text','ask_question',
]);
const q1Names={
  qiyuan_q1_demo_get_robot_state:'qiyuan_get_robot_state',
  qiyuan_q1_demo_get_network_state:'qiyuan_get_network_state',
  qiyuan_q1_batch:'qiyuan_batch',
};

export function selectToolNames(entries,model){
  const tools=new Map();
  const aliases=new Map([['batch','qiyuan_batch']]);
  if(model==='q1'){
    aliases.set('qiyuan_q1_batch','qiyuan_batch');
    aliases.set('qiyuan_native_action','qiyuan_q1_native_action');
  }
  for(const entry of entries.values()){
    let name=entry.name;
    if(model==='q1'){
      const suffix=name.slice('qiyuan_q1_'.length);
      name=q1Names[name]??(sharedQ1Suffixes.has(suffix)?'qiyuan_'+suffix:name);
    }
    if(name!==entry.name)aliases.set(entry.name,name);
    tools.set(name,{...entry,name});
  }
  return {tools,aliases,resolve:name=>tools.get(aliases.get(name)??name)};
}
