// Replace this starter with the developer's confirmed business workflow.
export async function runWorkflow(robot, input) {
  if (typeof input.text !== 'string' || !input.text.trim()) {
    throw new Error('input.text is required for the starter speech workflow');
  }
  return robot.qiyuan_speak_text({ text: input.text, gestures: false });
}
