import {z} from 'zod';
import {checkSpeech,readArticle} from './article.mjs';
import {askQuestion} from './ask-question.mjs';

export function createRegistry(){
  const tools=new Map();
  const registry={
    registerTool(name,{inputSchema,...metadata},handler){
      if(tools.has(name))throw new Error('Duplicate tool: '+name);
      tools.set(name,{name,...metadata,schema:z.strictObject(inputSchema),handler});
    }
  };
  return {tools,registry};
}

export function registerSpeechTools(registry,prefix){
  registry.registerTool(prefix+'demo_check_speech',{
    title:'检查机器人朗读连接',description:'只读核对机器人身份、音量和静音，不播放声音。',inputSchema:{},
    annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}
  },(args,extra)=>checkSpeech(extra.signal));

  registry.registerTool(prefix+'speak_text',{
    title:'播报文字或朗读文件',
    description:'朗读用户指定的正文或本机 UTF-8 TXT/Markdown 文件，text 与 file_path 二选一，单次最多4000字。默认配合一次原厂讲话动作；gestures=false只播报语音。动作仅在适合的双足模式和动作库支持时提交，其他动作占用或动作失败时继续播报并返回 gestures 原因。check_only=true不播报、不发动作。语音受理回执用于近似同步，不代表已起播或完成，不自动重发。',
    inputSchema:{text:z.string().min(1).max(20000).optional().describe('用户明确要求朗读的正文，最多4000个Unicode字符。'),
      file_path:z.string().min(1).max(4096).optional().describe('真实存在的本机绝对TXT或MD文件路径；Mac路径由该Mac提供，不使用Windows路径。'),
      check_only:z.boolean().default(false),
      gestures:z.boolean().default(true).describe('默认带一次原厂讲话动作；false仅播报语音。'),
      gesture_variant:z.enum(['auto','A','B','C']).default('auto').describe('Q1 默认随机选择 A/B/C；可指定一个原厂讲话动作。T1 支持 auto/A。')},
    annotations:{readOnlyHint:false,destructiveHint:true,idempotentHint:false,openWorldHint:false}
  },(args,extra)=>readArticle(args,extra.signal));

  registry.registerTool(prefix+'ask_question',{
    title:'播报问题并听取语音回答',
    description:'机器人播报一次问题并返回回答转写。问题与可选快速反馈默认配合原厂讲话动作；gestures=false只播报语音。动作不可用时继续语音并返回原因。Q1 使用机载讯飞 ESR 转写，T1 使用原生语音交互。',
    inputSchema:{question:z.string().trim().min(1).max(300).describe('要由机器人播报的问题。'),
      timeout_seconds:z.number().int().min(1).max(60).default(20).describe('Q1 麦克风最长采音时间，或 T1 语音交互启动后等待回答的秒数。'),
      quick_reply:z.string().trim().min(1).max(40).optional().describe('可选的快速反馈短句，最多40字，例如「收到，我想一想」。收到有效回答后立即提交一次播报；省略时不播报反馈，反馈失败仍返回回答。'),
      collect_all:z.boolean().default(false).describe('以 events 返回结果。Q1 返回机载 ESR 的中间和最终转写，T1 返回窗口内的全部识别消息。'),
      gestures:z.boolean().default(true).describe('问题和快速反馈默认带讲话动作；false仅播报语音。'),
      gesture_variant:z.enum(['auto','A','B','C']).default('auto').describe('Q1 默认随机选择 A/B/C；指定值也作用于快速反馈。T1 支持 auto/A。')},
    annotations:{readOnlyHint:false,destructiveHint:true,idempotentHint:false,openWorldHint:false}
  },(args,extra={})=>askQuestion(args,extra.signal,extra.onSpeechReady));
}
