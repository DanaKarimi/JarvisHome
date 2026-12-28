export type UserRole = "admin" | "member" | "kiosk";

export interface UserProfile {
  id: number;
  username: string | null;
  display_name: string | null;
  role: UserRole;
  is_approved: boolean;
  persona: Record<string, unknown>;
  telegram_id: number | null;
  created_at: string | null;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserProfile;
}

export interface CanvasConfig {
  width: number;
  height: number;
  grid_size: number;
}

export interface FloorplanRoom {
  id: string;
  name: string;
  purpose: string;
  x: number;
  y: number;
  width: number;
  height: number;
  color: string;
}

export interface DevicePin {
  device_key: string;
  room_id: string | null;
  x: number;
  y: number;
}

export interface FloorplanLayout {
  canvas: CanvasConfig;
  rooms: FloorplanRoom[];
  device_pins: DevicePin[];
}

export interface FloorplanRecord {
  id: number | null;
  name: string;
  layout_json: FloorplanLayout;
  is_active: boolean;
  updated_by: number | null;
  updated_at: string | null;
}

export type DeviceCategory =
  | "light"
  | "switch"
  | "tv"
  | "lock"
  | "climate"
  | "presence_sensor";

export type AutonomyMode = "autonomous" | "observe_only";

export interface IoTDevice {
  id?: number;
  device_key: string;
  name: string;
  room: string | null;
  category: DeviceCategory;
  driver_type: string;
  autonomy_mode: AutonomyMode;
  state_json: Record<string, unknown>;
  is_online: boolean;
  updated_at: string | null;
}

export interface HouseholdEvent {
  id?: number;
  source_app: string;
  package_name: string;
  title: string;
  body: string;
  event_type: string;
  metadata_json?: Record<string, unknown>;
  created_at: string | null;
}

export interface ApprovalRequest {
  id: number;
  user_id: number;
  action: string;
  reason: string;
  status: string;
  created_at: string | null;
}

export interface ActiveFloorplanResponse {
  floorplan: FloorplanRecord;
  devices: IoTDevice[];
  household_events: HouseholdEvent[];
}

export interface ExtractFloorplanResponse {
  layout_json: FloorplanLayout;
  used_fallback: boolean;
  upload_filename: string;
}

export interface ControlDeviceResponse {
  status?: string;
  requires_approval?: boolean;
  approval_request?: ApprovalRequest;
  device?: IoTDevice;
  message?: string;
}

export type RoutineStatus = "proposed" | "approved" | "rejected";

export interface LearnedRoutine {
  id: number;
  pattern_key: string;
  title: string;
  description: string;
  trigger_condition_json: Record<string, unknown>;
  suggested_action_json: Record<string, unknown>;
  confidence: number;
  evidence_count: number;
  status: RoutineStatus;
  created_at: string | null;
  updated_at: string | null;
}

export type FamilyBoardItemType = "event" | "shopping" | "announcement" | "presence";

export interface FamilyBoardItem {
  id: number;
  item_type: FamilyBoardItemType;
  title: string;
  details: Record<string, unknown>;
  created_by_user_id: number;
  event_at: string | null;
  status: "active" | "completed" | "cancelled";
  created_at: string | null;
  updated_at: string | null;
}

export interface FamilyMemberPublic {
  id: number;
  username: string | null;
  display_name: string;
  role: UserRole;
}

export interface AgentHandshakeRecord {
  id: number;
  from_user_id: number;
  to_user_id: number;
  intent: string;
  raw_request: string;
  delivered_prompt: string;
  response_text: string | null;
  status: string;
  created_at: string | null;
  answered_at: string | null;
}

export interface RelayOutcome {
  handshake: AgentHandshakeRecord;
  delivery_status: string;
  delivery?: Record<string, unknown>;
}

export type TaskStatus = "pending" | "in_progress" | "completed" | "cancelled";

export interface UserTask {
  id: number;
  user_id: number;
  title: string;
  description: string;
  status: TaskStatus;
  due_at: string | null;
  priority: number;
  created_at: string | null;
}

export interface ChatResponse {
  user_id: number;
  channel: string;
  reply: string;
  tier: string;
  requires_approval: boolean;
  approval_request: ApprovalRequest | null;
  voice_reply_path?: string | null;
}

export interface VoiceChatResponse {
  user_id: number;
  channel: string;
  transcript: string;
  used_fallback: boolean;
  response: string;
  reply: string;
  tier: string;
  requires_approval: boolean;
  pending_approval: ApprovalRequest | null;
  approval_request: ApprovalRequest | null;
}

export interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  text: string;
  timestamp: string;
  transcriptBadge?: string;
  usedFallback?: boolean;
  tier?: string;
  approvalRequest?: ApprovalRequest | null;
}

export interface AmbientSnapshot {
  server_time: string;
  devices_summary: {
    total: number;
    online: number;
    active: number;
    by_category: Record<string, number>;
  };
  pinned_board_items: Array<{
    id: number;
    item_type: FamilyBoardItemType | string;
    title: string;
    event_at: string | null;
  }>;
  latest_lock_event: {
    id: number;
    title: string;
    body: string;
    event_type: string;
    source_app: string;
    created_at: string | null;
  } | null;
}

export interface AnomalyAlert {
  id: string;
  reason: string;
  event_id?: number;
  created_at: string;
  raw?: Record<string, unknown>;
}
