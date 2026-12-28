import { io, type Socket } from "socket.io-client";
import type {
  ApprovalRequest,
  FamilyBoardItem,
  FloorplanRecord,
  HouseholdEvent,
  IoTDevice,
  RelayOutcome,
} from "../types";

export interface RadarSocketHandlers {
  onStatusChange: (connected: boolean) => void;
  onDeviceStateUpdated: (device: IoTDevice) => void;
  onHouseholdEvent: (event: HouseholdEvent) => void;
  onFloorplanUpdated: (floorplan: FloorplanRecord) => void;
  onApprovalRequired: (approval: ApprovalRequest) => void;
  onHouseholdAnomaly: (anomaly: Record<string, unknown>) => void;
  onFamilyBoardUpdated?: (payload: {
    action?: string;
    item_id?: number;
    item?: FamilyBoardItem;
  }) => void;
  onAgentRelayUpdate?: (payload: RelayOutcome) => void;
}

export function connectRadarSocket(
  token: string,
  handlers: RadarSocketHandlers,
): Socket {
  const socket = io({
    auth: { token },
    transports: ["websocket", "polling"],
    reconnection: true,
    reconnectionAttempts: Infinity,
    reconnectionDelay: 1500,
  });

  socket.on("connect", () => handlers.onStatusChange(true));
  socket.on("disconnect", () => handlers.onStatusChange(false));
  socket.on("connect_error", () => handlers.onStatusChange(false));

  socket.on("device_state_updated", (payload: { device?: IoTDevice } | IoTDevice) => {
    const dev = "device" in payload && payload.device ? payload.device : (payload as IoTDevice);
    if (dev && dev.device_key) {
      handlers.onDeviceStateUpdated(dev);
    }
  });

  socket.on("household_event", (payload: HouseholdEvent) => {
    if (payload && (payload.title || payload.event_type)) {
      handlers.onHouseholdEvent(payload);
    }
  });

  socket.on("floorplan_updated", (payload: { floorplan?: FloorplanRecord }) => {
    if (payload?.floorplan) {
      handlers.onFloorplanUpdated(payload.floorplan);
    }
  });

  socket.on("approval_required", (payload: ApprovalRequest) => {
    if (payload && typeof payload.id === "number") {
      handlers.onApprovalRequired(payload);
    }
  });

  socket.on("household_anomaly", (payload: Record<string, unknown>) => {
    if (payload) {
      handlers.onHouseholdAnomaly(payload);
    }
  });

  socket.on(
    "family_board_updated",
    (payload: { action?: string; item_id?: number; item?: FamilyBoardItem }) => {
      if (payload && handlers.onFamilyBoardUpdated) {
        handlers.onFamilyBoardUpdated(payload);
      }
    },
  );

  socket.on("agent_relay_update", (payload: RelayOutcome) => {
    if (payload && handlers.onAgentRelayUpdate) {
      handlers.onAgentRelayUpdate(payload);
    }
  });

  return socket;
}
