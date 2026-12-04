import {randomUUID} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {projectRoot as root} from '../paths.mjs';
export const SKILLS=Object.freeze(["prime-cli", "q1-device-status", "q1-native-motion", "q1-turn-move", "q1-led-expression", "q1-speech", "q1-camera", "q1-media"]);

async function bundledFiles(directory,prefix=''){
  const files=[];
  const entries=await fs.readdir(path.join(directory,prefix),{withFileTypes:true});
  for(const entry of entries.sort((a,b)=>a.name.localeCompare(b.name))){
    const relative=path.join(prefix,entry.name),file=path.join(directory,relative);
    if(entry.isSymbolicLink())throw new Error('技能资源是符号链接，未安装：'+file);
    if(entry.isDirectory())files.push(...await bundledFiles(directory,relative));
    else if(entry.isFile()){
      let data=await fs.readFile(file);
      if(entry.name.endsWith('.md'))data=Buffer.from(data.toString('utf8').replace(/^\uFEFF/u,'').replace(/\r\n/g,'\n'));
      files.push({relative,data,mode:(await fs.stat(file)).mode&0o777});
    }else throw new Error('技能资源不是普通文件：'+file);
  }
  return files;
}

async function inspect(file,kind){
  let stat;
  try{stat=await fs.lstat(file);}catch(error){if(error.code==='ENOENT')return false;throw error;}
  if(stat.isSymbolicLink())throw new Error('技能目录或文件是符号链接，未覆盖：'+file);
  if(kind==='directory'?!stat.isDirectory():!stat.isFile())throw new Error('技能路径类型不匹配：'+file);
  return true;
}

async function inspectDirectories(base,relative){
  await inspect(base,'directory');
  let directory=base;
  for(const part of relative.split(path.sep).filter(Boolean)){
    directory=path.join(directory,part);
    await inspect(directory,'directory');
  }
}

export async function installSkills(profile){
  const profileDirectory=path.resolve(profile),target=path.join(profileDirectory,'.workbuddy/skills');
  const backupRelative=path.join('.workbuddy/skill-backups/q1-suite',Date.now()+'-'+randomUUID());
  const backupRoot=path.join(profileDirectory,backupRelative);
  await inspectDirectories(profileDirectory,path.join('.workbuddy','skills'));
  const plans=[];
  // Validate every destination before updating any skill, including nested resources.
  for(const name of SKILLS){
    const files=await bundledFiles(path.join(root,'skills',name));
    const entry=files.find(file=>file.relative==='SKILL.md')?.data.toString('utf8');
    if(!entry?.startsWith('---\n')||!entry.includes('\nname: '+name+'\n'))throw new Error('技能元数据不匹配：'+name);
    const directory=path.join(target,name),exists=await inspect(directory,'directory');
    const updates=[];
    for(const file of files){
      await inspectDirectories(directory,path.dirname(file.relative)==='.'?'':path.dirname(file.relative));
      const destination=path.join(directory,file.relative),present=await inspect(destination,'file');
      if(!present||!file.data.equals(await fs.readFile(destination)))updates.push(file);
    }
    if(updates.length)plans.push({name,directory,exists,updates});
  }
  if(plans.some(plan=>plan.exists))await inspectDirectories(profileDirectory,backupRelative);
  let backedUp=false;
  const changed=[];
  for(const plan of plans){
    if(plan.exists){
      const backup=path.join(backupRoot,plan.name);
      await fs.mkdir(path.dirname(backup),{recursive:true});
      await fs.cp(plan.directory,backup,{recursive:true,verbatimSymlinks:true,errorOnExist:true,force:false});
      backedUp=true;
    }
    for(const file of plan.updates){
      const destination=path.join(plan.directory,file.relative);
      await fs.mkdir(path.dirname(destination),{recursive:true});
      await fs.writeFile(destination,file.data,{mode:file.mode});
    }
    changed.push(plan.name);
  }
  return {installed:SKILLS.length,skill_names:[...SKILLS],changed,backup_directory:backedUp?backupRoot:null};
}
