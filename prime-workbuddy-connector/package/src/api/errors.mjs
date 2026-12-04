export class ToolError extends Error {
  constructor(message,{code='TOOL_ERROR',issues,result,request_id,name}={}){
    super(message);
    this.name=name??'ToolError';
    this.code=code;
    if(issues!==undefined)this.issues=issues;
    if(result!==undefined)this.result=result;
    if(request_id!==undefined)this.request_id=request_id;
  }
}

export function serializeError(error){
  return {message:error?.message??String(error),name:error?.name,
    code:error?.code,issues:error?.issues,result:error?.result,request_id:error?.request_id};
}
