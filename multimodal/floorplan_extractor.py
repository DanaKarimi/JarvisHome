"""Lightweight vision-to-2D floorplan layout extractor with resilient offline fallback."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import struct
from typing import Any, Callable
import urllib.error
import urllib.request
from brain.router import BrainRouter
from config.settings import settings
from core.logger import jarvis_logger
from multimodal.processor import MultimodalProcessor

DEFAULT_CANVAS_WIDTH = 1200
DEFAULT_CANVAS_HEIGHT = 800
DEFAULT_GRID_SIZE = 20

ROOM_PALETTE = [
    "#38bdf8",  # sky
    "#34d399",  # emerald
    "#a78bfa",  # violet
    "#fbbf24",  # amber
    "#f472b6",  # pink
    "#60a5fa",  # blue
]


def _snap(value: float, grid_size: int = DEFAULT_GRID_SIZE) -> int:
    return int(round(value / grid_size) * grid_size)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def read_image_dimensions(image_path: Path) -> tuple[int, int]:
    """
    Read PNG, JPEG, or WEBP pixel dimensions from binary headers without Pillow/OpenCV.
    Falls back safely to (1200, 800) if headers cannot be parsed.
    """
    try:
        data = image_path.read_bytes()
    except OSError:
        return (DEFAULT_CANVAS_WIDTH, DEFAULT_CANVAS_HEIGHT)

    # PNG: 8-byte signature + IHDR length/type + width (4B) + height (4B)
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        if width > 0 and height > 0:
            return (int(width), int(height))

    # WEBP: RIFF....WEBP
    if len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk_type = data[12:16]
        if chunk_type == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            if w > 0 and h > 0:
                return (w, h)
        if chunk_type == b"VP8L" and len(data) >= 25:
            b0, b1, b2, b3 = data[21:25]
            w = 1 + (((b1 & 0x3F) << 8) | b0)
            h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
            if w > 0 and h > 0:
                return (w, h)
        if chunk_type == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            w &= 0x3FFF
            h &= 0x3FFF
            if w > 0 and h > 0:
                return (w, h)

    # JPEG: walk markers until SOF0..SOF3 / SOF5..SOF7 / SOF9..SOF11 / SOF13..SOF15
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        idx = 2
        sof_markers = {
            0xC0, 0xC1, 0xC2, 0xC3,
            0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB,
            0xCD, 0xCE, 0xCF,
        }
        while idx < len(data) - 1:
            if data[idx] != 0xFF:
                idx += 1
                continue
            while idx < len(data) and data[idx] == 0xFF:
                idx += 1
            if idx >= len(data):
                break
            marker = data[idx]
            idx += 1
            if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > len(data):
                break
            seg_len = struct.unpack(">H", data[idx:idx + 2])[0]
            if seg_len < 2 or idx + seg_len > len(data):
                break
            if marker in sof_markers and seg_len >= 7:
                height, width = struct.unpack(">HH", data[idx + 3:idx + 7])
                if width > 0 and height > 0:
                    return (int(width), int(height))
            idx += seg_len

    return (DEFAULT_CANVAS_WIDTH, DEFAULT_CANVAS_HEIGHT)


class FloorplanVisionExtractor:
    """
    Converts an uploaded floorplan photo or sketch into an editable 2D room layout JSON:
    - Uses OpenAI/OpenRouter-compatible multimodal Vision LLM when online and configured
      (or an injected `vision_llm_fn` for deterministic testing).
    - Automatically falls back to a proportional, editable starter zone layout when offline,
      when no API key is configured, or when the Vision response fails/cannot be parsed.
    """

    def __init__(
        self,
        multimodal_processor: MultimodalProcessor | None = None,
        brain_router: BrainRouter | None = None,
        vision_llm_fn: Callable[[Path, str, int, int], str] | None = None,
    ):
        self.multimodal = multimodal_processor or MultimodalProcessor()
        self.brain = brain_router
        self._vision_llm_fn = vision_llm_fn

    def _default_vision_llm_call(
        self,
        image_path: Path,
        mime_type: str,
        canvas_w: int,
        canvas_h: int,
    ) -> str:
        if settings.OFFLINE_MODE or not settings.LLM_API_KEY:
            raise ConnectionError("Cloud Vision API unavailable (offline mode or missing LLM_API_KEY)")

        image_bytes = image_path.read_bytes()
        b64_img = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:{mime_type};base64,{b64_img}"

        prompt = (
            "Analyze this floorplan image or hand-drawn sketch and extract all visible rooms/zones "
            f"as bounding boxes inside a {canvas_w}x{canvas_h} canvas (grid_size={DEFAULT_GRID_SIZE}). "
            "Respond with STRICT JSON ONLY matching this exact schema (no prose, no markdown fences):\n"
            "{\n"
            f'  "canvas": {{"width": {canvas_w}, "height": {canvas_h}, "grid_size": {DEFAULT_GRID_SIZE}}},\n'
            '  "rooms": [\n'
            '    {"id": "zone_1", "name": "Room Label", "purpose": "Functional zone", '
            '"x": 40, "y": 40, "width": 360, "height": 280, "color": "#38bdf8"}\n'
            "  ]\n"
            "}"
        )

        url = f"{settings.LLM_BASE_URL.rstrip('/')}/chat/completions"
        payload = {
            "model": settings.FAST_MODEL,
            "temperature": 0.1,
            "max_tokens": 2048,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.LLM_API_KEY}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=settings.LLM_TIMEOUT_SECONDS) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ConnectionError(f"Vision API HTTP error {exc.code}: {exc}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"Vision API unreachable: {exc}") from exc

        return BrainRouter._extract_message_content(body)

    @staticmethod
    def _extract_json_object(raw_text: str) -> dict[str, Any]:
        cleaned = (raw_text or "").strip()
        fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
        if fence_match:
            cleaned = fence_match.group(1)
        else:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start != -1 and end != -1 and end > start:
                cleaned = cleaned[start:end + 1]
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            raise ValueError("Vision output JSON root must be an object")
        return parsed

    @classmethod
    def _parse_and_normalize_layout(
        cls,
        raw_text: str,
        canvas_w: int = DEFAULT_CANVAS_WIDTH,
        canvas_h: int = DEFAULT_CANVAS_HEIGHT,
    ) -> dict[str, Any]:
        parsed = cls._extract_json_object(raw_text)
        canvas_raw = parsed.get("canvas") if isinstance(parsed.get("canvas"), dict) else {}
        grid_size = int(canvas_raw.get("grid_size") or DEFAULT_GRID_SIZE)
        grid_size = int(_clamp(grid_size, 5, 100))
        cw = int(_clamp(float(canvas_raw.get("width") or canvas_w), 400, 4000))
        ch = int(_clamp(float(canvas_raw.get("height") or canvas_h), 300, 3000))

        raw_rooms = parsed.get("rooms")
        if not isinstance(raw_rooms, list) or not raw_rooms:
            raise ValueError("Vision output JSON contained no valid rooms array")

        normalized_rooms: list[dict[str, Any]] = []
        used_ids: set[str] = set()
        for idx, item in enumerate(raw_rooms):
            if not isinstance(item, dict):
                continue
            raw_id = str(item.get("id") or f"zone_{idx + 1}").strip()
            safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_id)[:64] or f"zone_{idx + 1}"
            if safe_id in used_ids:
                safe_id = f"{safe_id}_{idx + 1}"
            used_ids.add(safe_id)

            name = str(item.get("name") or f"Zone {idx + 1}").strip()[:100]
            purpose = str(item.get("purpose") or "Extracted zone").strip()[:200]
            color_raw = str(item.get("color") or "").strip()
            color = color_raw if re.match(r"^#[0-9a-fA-F]{3,8}$", color_raw) else ROOM_PALETTE[idx % len(ROOM_PALETTE)]

            w_val = float(item.get("width") or 260)
            h_val = float(item.get("height") or 200)
            width = max(80, min(cw, _snap(w_val, grid_size)))
            height = max(80, min(ch, _snap(h_val, grid_size)))
            x = int(_clamp(_snap(float(item.get("x") or 40), grid_size), 0, max(0, cw - width)))
            y = int(_clamp(_snap(float(item.get("y") or 40), grid_size), 0, max(0, ch - height)))

            normalized_rooms.append(
                {
                    "id": safe_id,
                    "name": name,
                    "purpose": purpose,
                    "x": x,
                    "y": y,
                    "width": width,
                    "height": height,
                    "color": color,
                }
            )

        if not normalized_rooms:
            raise ValueError("No valid room dicts found in Vision output")

        return {
            "canvas": {"width": cw, "height": ch, "grid_size": grid_size},
            "rooms": normalized_rooms,
            "device_pins": [],
        }

    def _fallback_layout_from_image(
        self,
        image_path: Path,
        img_w: int,
        img_h: int,
    ) -> dict[str, Any]:
        # Invoke MultimodalProcessor for local metadata consistency
        try:
            self.multimodal.process_visual_or_document(image_path)
        except Exception as exc:  # pragma: no cover - defensive fallback guard
            jarvis_logger.bind(file=image_path.name, error=str(exc)).debug(
                "Local visual metadata inspection skipped during floorplan fallback"
            )

        cw = DEFAULT_CANVAS_WIDTH
        ch = DEFAULT_CANVAS_HEIGHT
        grid = DEFAULT_GRID_SIZE
        aspect = (img_w / img_h) if img_h > 0 else 1.5
        margin = 60

        inner_w = cw - (margin * 2)
        inner_h = ch - (margin * 2)
        if aspect >= 1.25:
            frame_w = inner_w
            frame_h = int(_clamp(_snap(inner_w / aspect, grid), 400, inner_h))
        else:
            frame_h = inner_h
            frame_w = int(_clamp(_snap(inner_h * aspect, grid), 560, inner_w))

        ox = _snap((cw - frame_w) / 2, grid)
        oy = _snap((ch - frame_h) / 2, grid)
        gap = grid

        left_w = max(160, _snap((frame_w - gap) * 0.56, grid))
        right_w = max(160, frame_w - left_w - gap)
        top_h = max(140, _snap((frame_h - gap) * 0.52, grid))
        bottom_h = max(140, frame_h - top_h - gap)

        rooms = [
            {
                "id": "zone_a",
                "name": "Zone A",
                "purpose": "Primary draft area (rename in editor)",
                "x": ox,
                "y": oy,
                "width": left_w,
                "height": frame_h,
                "color": ROOM_PALETTE[0],
            },
            {
                "id": "zone_b",
                "name": "Zone B",
                "purpose": "Secondary draft area (rename in editor)",
                "x": ox + left_w + gap,
                "y": oy,
                "width": right_w,
                "height": top_h,
                "color": ROOM_PALETTE[1],
            },
            {
                "id": "zone_c",
                "name": "Zone C",
                "purpose": "Utility draft area (rename in editor)",
                "x": ox + left_w + gap,
                "y": oy + top_h + gap,
                "width": right_w,
                "height": bottom_h,
                "color": ROOM_PALETTE[2],
            },
        ]

        return {
            "canvas": {"width": cw, "height": ch, "grid_size": grid},
            "rooms": rooms,
            "device_pins": [],
        }

    def extract_layout_from_image(
        self,
        image_path: Path,
        mime_type: str = "image/png",
        user_id: int = 1,
    ) -> tuple[dict[str, Any], bool]:
        """
        Extract an editable 2D floorplan JSON from an uploaded image.
        Returns `(layout_json, used_fallback)`.
        """
        img_w, img_h = read_image_dimensions(image_path)
        caller = self._vision_llm_fn or self._default_vision_llm_call

        try:
            if settings.OFFLINE_MODE and self._vision_llm_fn is None:
                raise ConnectionError("OFFLINE_MODE is enabled")
            raw_output = caller(image_path, mime_type, DEFAULT_CANVAS_WIDTH, DEFAULT_CANVAS_HEIGHT)
            layout = self._parse_and_normalize_layout(
                raw_output,
                canvas_w=DEFAULT_CANVAS_WIDTH,
                canvas_h=DEFAULT_CANVAS_HEIGHT,
            )
            jarvis_logger.bind(
                user_id=user_id,
                file=image_path.name,
                rooms=len(layout["rooms"]),
                used_fallback=False,
            ).info("Extracted 2D floorplan layout via Vision pipeline")
            return layout, False
        except (ConnectionError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            jarvis_logger.bind(
                user_id=user_id,
                file=image_path.name,
                error=str(exc),
                used_fallback=True,
            ).warning("Vision floorplan extraction unavailable; returning proportional editable fallback layout")
            fallback_layout = self._fallback_layout_from_image(image_path, img_w=img_w, img_h=img_h)
            return fallback_layout, True
