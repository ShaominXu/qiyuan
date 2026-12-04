import {isIP} from 'node:net';
import {createInterface} from 'node:readline/promises';
import {sshSettings} from '../../setup.mjs';

export async function promptSetup(settingsFile,values={},previous={},model='q1'){
  console.log('Set up your '+model.toUpperCase()+' robot');
  console.log('Settings will be saved to '+settingsFile);
  const input=createInterface({input:process.stdin,output:process.stdout});
  const controller=new AbortController();
  const cancel=()=>controller.abort();
  input.once('SIGINT',cancel);
  input.once('close',cancel);

  async function ask(prompt,validate,defaultValue){
    while(true){
      const label=defaultValue===undefined?prompt:prompt+' ['+defaultValue+']';
      const answer=(await input.question(label+': ',{signal:controller.signal})).trim();
      const value=answer||(defaultValue===undefined?'':String(defaultValue));
      controller.signal.throwIfAborted();
      const error=await validate(value);
      controller.signal.throwIfAborted();
      if(!error)return value;
      console.log(error);
    }
  }

  async function validateSsh(options){
    try{await sshSettings(options);}
    catch(error){return error.message;}
  }

  try{
    const host=values.host??await ask(model.toUpperCase()+' IP address',value=>isIP(value)!==4&&'Enter the robot’s IPv4 address.',previous.robot_host);
    const serial=values.serial??await ask(model.toUpperCase()+' serial number',value=>!value&&'Enter the robot’s serial number.',
      previous.expected_serial);
    const defaults=serial.trim()===previous.expected_serial?previous:{};
    const sshKeyFile=values['ssh-key-file']??await ask('SSH private key path',value=>value?
      validateSsh({sshKeyFile:value}):'Enter the path to your SSH private key.',defaults.robot_ssh_key_file);
    const sshUser=values['ssh-user']??await ask('SSH username',value=>validateSsh({sshUsername:value}),defaults.robot_ssh_username??'run');
    const sshPort=values['ssh-port']??await ask('SSH port',value=>validateSsh({sshPort:value}),defaults.robot_ssh_port??22);
    return {host,serial,'ssh-key-file':sshKeyFile,'ssh-user':sshUser,'ssh-port':sshPort};
  }catch(error){
    if(!controller.signal.aborted)throw error;
    console.log('Setup canceled.');
    process.exitCode=130;
    return;
  }finally{input.close();}
}
