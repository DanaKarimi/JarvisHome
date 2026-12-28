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
