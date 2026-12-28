import type {
  ActiveFloorplanResponse,
  ApprovalRequest,
  AuthResponse,
  AutonomyMode,
  ControlDeviceResponse,
  ExtractFloorplanResponse,
  FloorplanLayout,
  FloorplanRecord,
  HouseholdEvent,
  IoTDevice,
  UserProfile,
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
