import type {
  ActiveFloorplanResponse,
  AmbientSnapshot,
  ApprovalRequest,
  AuthResponse,
  AutonomyMode,
  ChatResponse,
  ControlDeviceResponse,
  DeviceCategory,
  ExtractFloorplanResponse,
  FamilyBoardItem,
  FamilyBoardItemType,
  FamilyMemberPublic,
  FloorplanLayout,
  FloorplanRecord,
  HouseholdEvent,
  IoTDevice,
  LearnedRoutine,
  RelayOutcome,
  AgentHandshakeRecord,
  RoutineStatus,
  TaskStatus,
  UserProfile,
  UserRole,
  UserTask,
  VoiceChatResponse,
} from "../types";

const TOKEN_STORAGE_KEY = "jarvis_jwt";

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors in restricted contexts
  }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  includeAuth = true,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (includeAuth) {
    const token = getStoredToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }
  const isFormData = options.body instanceof FormData;
  if (!isFormData && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const resp = await fetch(path, {
    ...options,
    headers,
  });

  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const errBody = await resp.json();
      if (typeof errBody?.detail === "string") {
        detail = errBody.detail;
      } else if (errBody?.detail) {
        detail = JSON.stringify(errBody.detail);
      }
    } catch {
      // keep fallback detail
    }
    throw new ApiError(resp.status, detail);
  }

  return (await resp.json()) as T;
}

export async function login(username: string, password: string): Promise<AuthResponse> {
  return apiFetch<AuthResponse>(
    "/api/auth/login",
    {
      method: "POST",
      body: JSON.stringify({ username, password }),
    },
    false,
  );
}

export async function register(payload: {
  username: string;
  password: string;
  display_name?: string;
}): Promise<{ user: UserProfile }> {
  return apiFetch<{ user: UserProfile }>(
    "/api/auth/register",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    false,
  );
}

export async function fetchMe(): Promise<{ user: UserProfile }> {
  return apiFetch<{ user: UserProfile }>("/api/auth/me");
}

export async function fetchActiveFloorplan(): Promise<ActiveFloorplanResponse> {
  return apiFetch<ActiveFloorplanResponse>("/api/floorplan/active");
}

export async function saveActiveFloorplan(
  name: string,
  layout_json: FloorplanLayout,
): Promise<{ floorplan: FloorplanRecord; devices: IoTDevice[] }> {
  return apiFetch<{ floorplan: FloorplanRecord; devices: IoTDevice[] }>("/api/floorplan/active", {
    method: "PUT",
    body: JSON.stringify({ name, layout_json }),
  });
}

export async function extractFloorplanFromImage(file: File): Promise<ExtractFloorplanResponse> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<ExtractFloorplanResponse>("/api/floorplan/extract-from-image", {
    method: "POST",
    body: form,
  });
}

export async function controlDevice(
  deviceKey: string,
  desiredState: Record<string, unknown>,
  allowObserveOnlyOverride = false,
): Promise<ControlDeviceResponse> {
  return apiFetch<ControlDeviceResponse>(
    `/api/iot/devices/${encodeURIComponent(deviceKey)}/control`,
    {
      method: "POST",
      body: JSON.stringify({
        desired_state: desiredState,
        trigger_source: "user",
        allow_observe_only_override: allowObserveOnlyOverride,
      }),
    },
  );
}

export async function updateDeviceMetadata(
  deviceKey: string,
  payload: {
    name?: string;
    room?: string | null;
    clear_room?: boolean;
    autonomy_mode?: AutonomyMode;
  },
): Promise<{ device: IoTDevice }> {
  return apiFetch<{ device: IoTDevice }>(`/api/iot/devices/${encodeURIComponent(deviceKey)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function fetchDashboardOverview(): Promise<{
  user: UserProfile;
  pending_approvals: ApprovalRequest[];
  household_events: HouseholdEvent[];
}> {
  return apiFetch("/api/dashboard/overview");
}

export async function resolveApproval(
  approvalId: number,
  approved: boolean,
): Promise<Record<string, unknown>> {
  return apiFetch(`/api/approvals/${approvalId}/resolve`, {
    method: "POST",
    body: JSON.stringify({ approved }),
  });
}

// --- Chat & Voice ---
export async function sendChatMessage(
  message: string,
  requestVoiceReply = false,
): Promise<ChatResponse> {
  return apiFetch<ChatResponse>("/api/chat", {
    method: "POST",
    body: JSON.stringify({ message, request_voice_reply: requestVoiceReply }),
  });
}

export async function sendVoiceChat(
  audioBlob: Blob,
  filename: string,
  prompt = "",
): Promise<VoiceChatResponse> {
  const form = new FormData();
  form.append("file", audioBlob, filename);
  if (prompt.trim()) {
    form.append("prompt", prompt.trim());
  }
  return apiFetch<VoiceChatResponse>("/api/chat/voice", {
    method: "POST",
    body: form,
  });
}

// --- Private Tasks ---
export async function fetchMyTasks(): Promise<{ user_id: number; tasks: UserTask[] }> {
  return apiFetch<{ user_id: number; tasks: UserTask[] }>("/api/tasks");
}

export async function createTask(payload: {
  title: string;
  description?: string;
  priority?: number;
}): Promise<{ task: UserTask }> {
  return apiFetch<{ task: UserTask }>("/api/tasks", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateTaskStatus(
  taskId: number,
  status: TaskStatus,
): Promise<{ task: UserTask }> {
  return apiFetch<{ task: UserTask }>(`/api/tasks/${taskId}/status`, {
    method: "PATCH",
    body: JSON.stringify({ status }),
  });
}

// --- Learned Routines ---
export async function fetchRoutines(
  statusFilter?: RoutineStatus,
): Promise<{ routines: LearnedRoutine[] }> {
  const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
  return apiFetch<{ routines: LearnedRoutine[] }>(`/api/iot/routines${qs}`);
}

export async function discoverRoutines(): Promise<{ discovered: LearnedRoutine[] }> {
  return apiFetch<{ discovered: LearnedRoutine[] }>("/api/iot/routines/discover", {
    method: "POST",
  });
}

export async function respondToRoutine(
  routineId: number,
  decision: "approve" | "reject",
): Promise<{ routine: LearnedRoutine }> {
  return apiFetch<{ routine: LearnedRoutine }>(`/api/iot/routines/${routineId}/respond`, {
    method: "POST",
    body: JSON.stringify({ decision }),
  });
}

// --- Family Board & Agent Relay ---
export async function fetchFamilyBoard(
  statusFilter = "active",
): Promise<{ items: FamilyBoardItem[] }> {
  return apiFetch<{ items: FamilyBoardItem[] }>(
    `/api/family/board?status=${encodeURIComponent(statusFilter)}`,
  );
}

export async function createFamilyBoardItem(payload: {
  item_type: FamilyBoardItemType;
  title: string;
  details?: Record<string, unknown>;
  event_at?: string | null;
}): Promise<{ item: FamilyBoardItem }> {
  return apiFetch<{ item: FamilyBoardItem }>("/api/family/board", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteFamilyBoardItem(
  itemId: number,
): Promise<{ deleted: boolean; item: FamilyBoardItem }> {
  return apiFetch<{ deleted: boolean; item: FamilyBoardItem }>(
    `/api/family/board/${itemId}`,
    { method: "DELETE" },
  );
}

export async function fetchFamilyMembers(): Promise<{ members: FamilyMemberPublic[] }> {
  return apiFetch<{ members: FamilyMemberPublic[] }>("/api/family/members");
}

export async function fetchFamilyRelays(): Promise<{ relays: AgentHandshakeRecord[] }> {
  return apiFetch<{ relays: AgentHandshakeRecord[] }>("/api/family/relays");
}

export async function sendFamilyRelay(payload: {
  to_user_id: number;
  intent?: string;
  message: string;
  priority?: "low" | "normal" | "urgent";
}): Promise<RelayOutcome> {
  return apiFetch<RelayOutcome>("/api/family/relay", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function respondToFamilyRelay(
  handshakeId: number,
  reply_text: string,
): Promise<RelayOutcome> {
  return apiFetch<RelayOutcome>(`/api/family/relay/${handshakeId}/respond`, {
    method: "POST",
    body: JSON.stringify({ reply_text }),
  });
}

// --- Admin Management ---
export async function adminListUsers(): Promise<{ users: UserProfile[] }> {
  return apiFetch<{ users: UserProfile[] }>("/api/admin/users");
}

export async function adminApproveUser(
  userId: number,
  is_approved = true,
): Promise<{ user: UserProfile }> {
  return apiFetch<{ user: UserProfile }>(`/api/admin/users/${userId}/approve`, {
    method: "POST",
    body: JSON.stringify({ is_approved }),
  });
}

export async function adminSetUserRole(
  userId: number,
  role: UserRole,
): Promise<{ user: UserProfile }> {
  return apiFetch<{ user: UserProfile }>(`/api/admin/users/${userId}/role`, {
    method: "PATCH",
    body: JSON.stringify({ role }),
  });
}

export async function fetchIoTDevices(): Promise<{ devices: IoTDevice[] }> {
  return apiFetch<{ devices: IoTDevice[] }>("/api/iot/devices");
}

export async function adminUpsertDevice(payload: {
  device_key: string;
  name: string;
  room?: string | null;
  category: DeviceCategory;
  driver_type: "tuya_lan" | "wifi_tv" | "tablet_lock_bridge" | "presence_hook";
  autonomy_mode: AutonomyMode;
  is_online?: boolean;
}): Promise<{ device: IoTDevice }> {
  return apiFetch<{ device: IoTDevice }>("/api/iot/devices", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// --- Ambient Standby Snapshot ---
export async function fetchAmbientSnapshot(): Promise<AmbientSnapshot> {
  return apiFetch<AmbientSnapshot>("/api/system/ambient");
}
