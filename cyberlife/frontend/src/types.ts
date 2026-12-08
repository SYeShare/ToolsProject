export type CharacterDraft = {name:string; persona:string; style:string; background:string; boundaries:string; model_profile_id:string; enabled:boolean}
export type Character = Omit<CharacterDraft,'enabled'> & { id:string; enabled:boolean|number; revision:number; archived_at:string|null; avatar_asset_id?:string|null; color?:string }
export type Conversation = {id:string; title:string; kind:'private'|'group'; member_ids:string[];revision?:number}
export type ToolSummary={mode:string;counts:Record<string,number>|null;sources:{url:string;title:string}[];provider?:string}
export type TurnMetrics={tool_mode?:string;tool_summary?:ToolSummary|null;turn_index:number;character_name:string;provider:string;model_label:string;model_name:string;base_url:string;status:string;elapsed_ms:number|null;input_tokens:number|null;output_tokens:number|null;usage_status:string|null;estimated_cost?:string|null;currency?:string|null;cached_tokens?:number|null}
export type Message = {id:string; seq:number; sender_kind:'user'|'character'|'system'; character_id:string|null; display_name_snapshot:string; avatar_asset_id?:string|null; attachments?:{asset_id:string;width:number;height:number;sha256:string;position:number}[]; content:string; created_at:string; run_id?:string|null;turn_index?:number|null;model_source?:TurnMetrics}
export type RunStatus = 'queued'|'running'|'cancel_requested'|'completed'|'cancelled'|'failed'|'interrupted'
export type Run = {id:string; conversation_id:string; status:RunStatus; max_turns:number; current_turn:number; error_code:string|null; last_seq?:number; trigger_message_id?:string;current_character_id?:string|null;completed_turns?:number;context_memory_count?:number;context_relation_included?:boolean;group_memory_deliveries?:number;proactive?:boolean;role_exchange?:boolean;diagnostic?:{detail:string|null;reply:string|null};turn_metrics?:TurnMetrics[];used_contexts?:{turn_index:number;character_name:string;text:string;local_memories:string[]}[]}
export type ConversationDetail = Conversation & {latest_run:Run|null}
export type Usage = {daily_reserved:number; monthly_reserved:number; daily_limit:number; monthly_limit:number; unit:string; cost:number|null;input_tokens?:number;output_tokens?:number;reported_count?:number;estimated_costs?:CostGroup[]}
export type Page<T,C=string> = {items:T[];next_cursor:C|null}
export type Accepted = {message_id:string;run_id:string;status:RunStatus;max_turns?:number}
export type StreamEvent = {phase?:string;name:string;run_id:string;seq:number;delta?:string;character_id?:string;status?:RunStatus;error_code?:string|null;turn_index?:number;message?:Message}
export const active = (r:Run|null) => !!r && ['queued','running','cancel_requested'].includes(r.status)
export const statusText:Record<RunStatus,string> = {queued:'排队中',running:'运行中',cancel_requested:'停止中',completed:'已完成',cancelled:'已停止',failed:'失败',interrupted:'已中断'}
export const emptyDraft = ():CharacterDraft => ({name:'',persona:'',style:'',background:'',boundaries:'',model_profile_id:'mock-default',enabled:true})
export type ModelDraft={label:string;model_name:string;base_url:string;secret_ref:string;context_tokens:number;temperature:number;max_output_tokens:number;enabled:boolean;include_usage:boolean}
export type ModelProfile=Omit<ModelDraft,'enabled'|'include_usage'>&{id:string;provider:'mock'|'openai_compatible';enabled:boolean|number;include_usage?:boolean|number;revision:number;secret_source?:'env'|'dpapi';credential_status?:'stored'|'available'|'missing'|'none';archived_at?:string|null}
export type RuntimeState={paused:boolean;closing:boolean;storage_fault:boolean;scheduler_clock_blocked?:boolean;disk?:{free_bytes:number|null;reserve_bytes:number;low:boolean};executing:number;queued:number;max_parallel_runs:number;queue_capacity:number;queue_timeout_sec:number;run_timeout_sec:number;managed:boolean}
export type GroupPreview={approval_token:string;requires_confirmation:boolean;external_requests:number;max_external_output_tokens:number;turns:{character_id:string;character_name:string;model_id:string;model_label:string;provider:'mock'|'openai_compatible';model_name:string;base_url:string;model_revision:number;history_from_seq:number;max_output_tokens:number;context_text:string;memory_count:number}[]}
export type ContextPreview={context_approval:string;context_text:string;memory_count:number;relation_included:boolean;base_url:string;model_name:string;model_id:string;model_revision:number}
export type MemoryMode='off'|'confirm'|'auto'
export type MemoryPolicy={mode:MemoryMode;revision:number;valid:boolean;configured:boolean}
export type CostGroup={key:string[];currency:string;known:number;unknown:number;cost:string|null;reserved:string;input_tokens:number;output_tokens:number}
