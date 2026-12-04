/** Tool names include canonical names and compatibility aliases. */
export type Q1ToolName =
  | 'batch'
  | 'qiyuan_ask_question'
  | 'qiyuan_audio_check'
  | 'qiyuan_audio_status'
  | 'qiyuan_auto_greeting_status'
  | 'qiyuan_batch'
  | 'qiyuan_camera_snapshot'
  | 'qiyuan_check_auto_greeting'
  | 'qiyuan_demo_check_speech'
  | 'qiyuan_get_camera_frame'
  | 'qiyuan_get_network_state'
  | 'qiyuan_get_robot_state'
  | 'qiyuan_greeting_preview'
  | 'qiyuan_media_auth_status'
  | 'qiyuan_motion_task_status'
  | 'qiyuan_native_action'
  | 'qiyuan_open_video_preview'
  | 'qiyuan_play_audio'
  | 'qiyuan_q1_ask_question'
  | 'qiyuan_q1_audio_check'
  | 'qiyuan_q1_audio_status'
  | 'qiyuan_q1_auto_greeting_status'
  | 'qiyuan_q1_batch'
  | 'qiyuan_q1_camera_snapshot'
  | 'qiyuan_q1_check_auto_greeting'
  | 'qiyuan_q1_confirm_motion_finished'
  | 'qiyuan_q1_demo_check_speech'
  | 'qiyuan_q1_demo_get_network_state'
  | 'qiyuan_q1_demo_get_robot_state'
  | 'qiyuan_q1_get_camera_frame'
  | 'qiyuan_q1_greeting_preview'
  | 'qiyuan_q1_list_native_actions'
  | 'qiyuan_q1_media_auth_status'
  | 'qiyuan_q1_motion_task_status'
  | 'qiyuan_q1_move_distance'
  | 'qiyuan_q1_native_action'
  | 'qiyuan_q1_open_video_preview'
  | 'qiyuan_q1_play_audio'
  | 'qiyuan_q1_screen_check'
  | 'qiyuan_q1_set_volume'
  | 'qiyuan_q1_setup_audio_bridge'
  | 'qiyuan_q1_show_emotion'
  | 'qiyuan_q1_speak_text'
  | 'qiyuan_q1_start_auto_greeting'
  | 'qiyuan_q1_stop_audio'
  | 'qiyuan_q1_stop_auto_greeting'
  | 'qiyuan_q1_stop_motion'
  | 'qiyuan_q1_turn'
  | 'qiyuan_q1_video_start'
  | 'qiyuan_q1_video_status'
  | 'qiyuan_q1_video_stop'
  | 'qiyuan_q1_virtual_camera_start'
  | 'qiyuan_q1_virtual_camera_status'
  | 'qiyuan_q1_virtual_camera_stop'
  | 'qiyuan_screen_check'
  | 'qiyuan_setup_audio_bridge'
  | 'qiyuan_speak_text'
  | 'qiyuan_start_auto_greeting'
  | 'qiyuan_stop_audio'
  | 'qiyuan_stop_auto_greeting'
  | 'qiyuan_stop_motion'
  | 'qiyuan_video_start'
  | 'qiyuan_video_status'
  | 'qiyuan_video_stop'
  | 'qiyuan_virtual_camera_start'
  | 'qiyuan_virtual_camera_status'
  | 'qiyuan_virtual_camera_stop';

export type T1ToolName =
  | 'batch'
  | 'qiyuan_audio_capture_check'
  | 'qiyuan_audio_capture_start'
  | 'qiyuan_audio_capture_status'
  | 'qiyuan_audio_capture_stop'
  | 'qiyuan_audio_capture_set_gain'
  | 'qiyuan_align_head_camera'
  | 'qiyuan_ask_question'
  | 'qiyuan_audio_check'
  | 'qiyuan_audio_status'
  | 'qiyuan_auto_greeting_status'
  | 'qiyuan_batch'
  | 'qiyuan_camera_snapshot'
  | 'qiyuan_check_auto_greeting'
  | 'qiyuan_dance'
  | 'qiyuan_demo_check_speech'
  | 'qiyuan_get_camera_frame'
  | 'qiyuan_get_input_source'
  | 'qiyuan_get_motion_state'
  | 'qiyuan_get_network_state'
  | 'qiyuan_get_robot_state'
  | 'qiyuan_get_runtime_model'
  | 'qiyuan_get_volume'
  | 'qiyuan_get_wifi_state'
  | 'qiyuan_greeting_preview'
  | 'qiyuan_media_auth_status'
  | 'qiyuan_motion_task_status'
  | 'qiyuan_move'
  | 'qiyuan_move_distance'
  | 'qiyuan_native_action'
  | 'qiyuan_open_video_preview'
  | 'qiyuan_play_audio'
  | 'qiyuan_raise_hand_dance'
  | 'qiyuan_restore_screen'
  | 'qiyuan_screen_check'
  | 'qiyuan_set_posture'
  | 'qiyuan_setup_audio_bridge'
  | 'qiyuan_show_image'
  | 'qiyuan_speak_text'
  | 'qiyuan_start_auto_greeting'
  | 'qiyuan_stop_audio'
  | 'qiyuan_stop_auto_greeting'
  | 'qiyuan_stop_motion'
  | 'qiyuan_transform'
  | 'qiyuan_video_start'
  | 'qiyuan_video_status'
  | 'qiyuan_video_stop'
  | 'qiyuan_virtual_camera_start'
  | 'qiyuan_virtual_camera_status'
  | 'qiyuan_virtual_camera_stop';

export type RobotModel = 'q1' | 't1';
export type ToolName<M extends RobotModel = RobotModel> = M extends 'q1' ? Q1ToolName : T1ToolName;
export type ToolArguments = Record<string, unknown>;
export type ToolResult = Record<string, unknown>;

export interface ClientOptions<M extends RobotModel = RobotModel> {
  /** When omitted, use saved model preferences and settings detection. */
  model?: M;
  /** Settings JSON path; defaults to QIYUAN_SUITE_SETTINGS or CLI configuration discovery. */
  settings?: string;
}

export interface CallOptions {
  signal?: AbortSignal;
  /** Defaults to 300000 for questions/batch and 120000 for other tools. */
  timeoutMs?: number;
}

export interface ToolSummary {
  name: string;
  title?: string;
  description?: string;
  annotations?: Record<string, boolean>;
}

export interface ToolDescription extends ToolSummary {
  inputSchema: Record<string, unknown>;
}

export type ToolFunction = (args?: ToolArguments, options?: CallOptions) => Promise<ToolResult>;

export interface PrimeClientBase<M extends RobotModel = RobotModel> {
  readonly model: M;
  readonly settings: string;
  readonly tools: Readonly<Record<ToolName<M>, ToolFunction>>;
  listTools(): ToolSummary[];
  describeTool(name: ToolName<M>): ToolDescription;
  /** Returns the native tool result. Failures reject with ToolError. */
  callTool(name: ToolName<M>, args?: ToolArguments, options?: CallOptions): Promise<ToolResult>;
  /** Wait for submitted calls, then release this client's worker and transport. */
  close(): Promise<void>;
}

/** Every tool is callable directly and through the `tools` namespace. */
export type PrimeClient<M extends RobotModel = RobotModel> = PrimeClientBase<M> &
  Readonly<Record<ToolName<M>, ToolFunction>>;

export class ToolError extends Error {
  constructor(message: string, details?: {
    code?: string; issues?: unknown[]; result?: ToolResult; request_id?: string; name?: string;
  });
  code: string;
  issues?: unknown[];
  result?: ToolResult;
  request_id?: string;
}

export function createClient<M extends RobotModel>(options: ClientOptions<M> & {model: M}): Promise<PrimeClient<M>>;
export function createClient(options?: ClientOptions): Promise<PrimeClient>;
