/**
 * VoiceTransport abstraction for Jarvis Chat.
 *
 * Today: `HttpMultipartVoiceTransport` captures push-to-talk audio via MediaRecorder
 * and sends a turn to `POST /api/chat/voice`.
 * Future: Swap in a full-duplex `WebRtcLiveVoiceTransport` or WebSocket streaming
 * transport without rewriting `ChatView.tsx`.
 */

import { sendVoiceChat } from "./api";
import type { VoiceChatResponse } from "../types";

export type VoiceCaptureState =
  | "idle"
  | "requesting_mic"
  | "recording"
  | "processing"
  | "error";

export interface VoiceTransport {
  readonly mode: "http-turn" | "live-duplex";
  isSupported(): boolean;
  startCapture(): Promise<void>;
  stopAndSend(prompt?: string): Promise<VoiceChatResponse>;
  cancelCapture(): void;
}

function pickSupportedMimeType(): { mimeType: string; extension: string } {
  const candidates: Array<{ mimeType: string; extension: string }> = [
    { mimeType: "audio/webm;codecs=opus", extension: "webm" },
    { mimeType: "audio/webm", extension: "webm" },
    { mimeType: "audio/ogg;codecs=opus", extension: "ogg" },
    { mimeType: "audio/mp4", extension: "m4a" },
  ];
  if (typeof MediaRecorder === "undefined") {
    return { mimeType: "audio/webm", extension: "webm" };
  }
  for (const cand of candidates) {
    if (typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(cand.mimeType)) {
      return cand;
    }
  }
  return { mimeType: "", extension: "webm" };
}

export class HttpMultipartVoiceTransport implements VoiceTransport {
  readonly mode = "http-turn" as const;

  private mediaRecorder: MediaRecorder | null = null;
  private stream: MediaStream | null = null;
  private chunks: BlobPart[] = [];
  private selectedMime = "";
  private selectedExt = "webm";

  isSupported(): boolean {
    return (
      typeof window !== "undefined" &&
      typeof navigator !== "undefined" &&
      Boolean(navigator.mediaDevices?.getUserMedia) &&
      typeof MediaRecorder !== "undefined"
    );
  }

  private cleanupTracks(): void {
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
    this.mediaRecorder = null;
  }

  async startCapture(): Promise<void> {
    if (!this.isSupported()) {
      throw new Error("Microphone recording is not supported in this browser.");
    }
    this.cancelCapture();

    const chosen = pickSupportedMimeType();
    this.selectedMime = chosen.mimeType;
    this.selectedExt = chosen.extension;
    this.chunks = [];

    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    this.stream = stream;

    const recorder = this.selectedMime
      ? new MediaRecorder(stream, { mimeType: this.selectedMime })
      : new MediaRecorder(stream);

    recorder.ondataavailable = (ev: BlobEvent) => {
      if (ev.data && ev.data.size > 0) {
        this.chunks.push(ev.data);
      }
    };

    this.mediaRecorder = recorder;
    recorder.start(250);
  }

  async stopAndSend(prompt = ""): Promise<VoiceChatResponse> {
    const recorder = this.mediaRecorder;
    if (!recorder || recorder.state === "inactive") {
      this.cleanupTracks();
      throw new Error("No active voice recording.");
    }

    const blob = await new Promise<Blob>((resolve, reject) => {
      recorder.onstop = () => {
        const mime = this.selectedMime || recorder.mimeType || "audio/webm";
        const assembled = new Blob(this.chunks, { type: mime });
        this.chunks = [];
        this.cleanupTracks();
        if (assembled.size === 0) {
          reject(new Error("Recorded audio was empty. Hold or record slightly longer."));
          return;
        }
        resolve(assembled);
      };
      recorder.onerror = () => {
        this.chunks = [];
        this.cleanupTracks();
        reject(new Error("Microphone recording failed."));
      };
      recorder.stop();
    });

    const filename = `voice_turn_${Date.now()}.${this.selectedExt}`;
    return sendVoiceChat(blob, filename, prompt);
  }

  cancelCapture(): void {
    const recorder = this.mediaRecorder;
    if (recorder && recorder.state !== "inactive") {
      recorder.onstop = null;
      recorder.onerror = null;
      try {
        recorder.stop();
      } catch {
        // ignore stop errors on cancelled stream
      }
    }
    this.chunks = [];
    this.cleanupTracks();
  }
}
