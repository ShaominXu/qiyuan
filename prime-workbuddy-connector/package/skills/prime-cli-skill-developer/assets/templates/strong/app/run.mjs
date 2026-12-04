import { readFile } from 'node:fs/promises';
import { createClient, ToolError } from 'prime-cli';
import { runWorkflow } from './workflow.mjs';

const [mode, value, model = 'q1'] = process.argv.slice(2);
let robot;
try {
  if (mode === '--describe') {
    robot = await createClient({ model });
    console.log(JSON.stringify(robot.describeTool(value || 'qiyuan_speak_text'), null, 2));
  } else if (mode === '--run' && value) {
    const request = JSON.parse(await readFile(value, 'utf8'));
    if (!['q1', 't1'].includes(request.model) || typeof request.settings !== 'string' || !request.settings) {
      throw new Error('Request requires model (q1/t1) and a settings path');
    }
    robot = await createClient({ model: request.model, settings: request.settings });
    const result = await runWorkflow(robot, request.input ?? {});
    console.log(JSON.stringify({ ok: true, result }, null, 2));
  } else {
    throw new Error('Usage: node run.mjs --describe TOOL MODEL | --run REQUEST.json');
  }
} catch (error) {
  console.error(JSON.stringify({ ok: false, error: error.message,
    ...(error instanceof ToolError ? { code: error.code, issues: error.issues,
      result: error.result, request_id: error.request_id } : {}),
  }, null, 2));
  process.exitCode = 1;
} finally {
  await robot?.close();
}
