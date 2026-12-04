export function parseModel(value){
  const model=String(value).toLowerCase();
  if(model!=='q1'&&model!=='t1')throw new Error('Expected robot model q1 or t1.');
  return model;
}

export function modelFromSettings(settings={}){
  const legacy=new Map([['workbuddy-q1-robot-suite','q1'],['workbuddy-t1-robot-suite','t1']]).get(settings.app_id);
  const declared=settings.robot_model===undefined?legacy:parseModel(settings.robot_model);
  if(legacy&&declared!==legacy)throw new Error('Robot model conflicts with the settings app_id.');
  return declared??'q1';
}
