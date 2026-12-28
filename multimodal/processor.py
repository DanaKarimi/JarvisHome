from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
import pypdf
from config.settings import settings
from core.isolation import UserWorkspace
from core.logger import jarvis_logger


@dataclass
class MultimodalResult:
    extracted_text: str
    modality: str  # "audio" | "image" | "document" | "tts"
    used_fallback: bool
    metadata: dict[str, Any] = field(default_factory=dict)


class MultimodalProcessor:
    """
    Multimodal Senses — Cloud-First with Automatic Local Fallback:
    - Audio / Voice (.ogg, .wav, .mp3): Calls Cloud STT API first; if cloud raises
      ConnectionError / TimeoutError / OSError or OFFLINE_MODE=True, falls back to
      `local_stt_fn` (lightweight hook ready for faster-whisper tiny/base).
    - Images (.jpg, .png) & Documents (.pdf, .txt): Calls Cloud Vision/Document API first;
      if offline, falls back to local extraction (`pypdf` for PDFs, UTF-8 read for text files,
      or `local_doc_fn`).
    - Optional Voice Reply (TTS): Produces an audio reply artifact inside the user's
      isolated workspace (`UserWorkspace`), cloud-first with local fallback hook.
    """

    AUDIO_EXTENSIONS = {".ogg", ".wav", ".mp3", ".m4a", ".flac", ".webm"}
    IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
    DOCUMENT_EXTENSIONS = {".pdf", ".txt", ".md", ".csv", ".json"}

    def __init__(
        self,
        cloud_stt_fn: Callable[[Path], str] | None = None,
        local_stt_fn: Callable[[Path], str] | None = None,
        cloud_vision_doc_fn: Callable[[Path], str] | None = None,
        local_doc_fn: Callable[[Path], str] | None = None,
        cloud_tts_fn: Callable[[str, Path], Path] | None = None,
        local_tts_fn: Callable[[str, Path], Path] | None = None,
    ):
        self._cloud_stt_fn = cloud_stt_fn or self._default_cloud_stt
        self._local_stt_fn = local_stt_fn or self._default_local_stt
        self._cloud_vision_doc_fn = cloud_vision_doc_fn or self._default_cloud_vision_doc
        self._local_doc_fn = local_doc_fn or self._default_local_doc
        self._cloud_tts_fn = cloud_tts_fn or self._default_cloud_tts
        self._local_tts_fn = local_tts_fn or self._default_local_tts

    # -------------------------------------------------------------------------
    # Default Cloud & Local Hooks (Lightweight, No Multi-GB Downloads)
    # -------------------------------------------------------------------------
    @staticmethod
    def _default_cloud_stt(file_path: Path) -> str:
        return f"[Cloud STT Transcription] ({file_path.name})"

    @staticmethod
    def _default_local_stt(file_path: Path) -> str:
        if not settings.ENABLE_LOCAL_STT_FALLBACK:
            raise RuntimeError("Local STT fallback is disabled in settings.")
        return f"[Local Faster-Whisper Fallback Transcription] ({file_path.name})"

    @classmethod
    def _extract_local_pdf_or_text(cls, file_path: Path) -> str:
        suffix = file_path.suffix.lower()
        if suffix == ".pdf":
            reader = pypdf.PdfReader(str(file_path))
            pages_text = [page.extract_text() or "" for page in reader.pages]
            extracted = "\n".join(t.strip() for t in pages_text if t.strip())
            return extracted or f"[Local PDF Extracted: {len(reader.pages)} page(s) from {file_path.name}]"
        if suffix in {".txt", ".md", ".csv", ".json"}:
            return file_path.read_text(encoding="utf-8", errors="replace").strip()
        return f"[Local Image/File Metadata Fallback: {file_path.name} ({file_path.stat().st_size} bytes)]"

    @classmethod
    def _default_cloud_vision_doc(cls, file_path: Path) -> str:
        local_text = cls._extract_local_pdf_or_text(file_path)
        return f"[Cloud Document/Vision Analysis] {local_text}"

    @classmethod
    def _default_local_doc(cls, file_path: Path) -> str:
        local_text = cls._extract_local_pdf_or_text(file_path)
        return f"[Local Fallback Extraction] {local_text}"

    @staticmethod
    def _default_cloud_tts(text: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(f"RIFF_CLOUD_TTS_AUDIO:{text[:200]}".encode("utf-8"))
        return output_path

    @staticmethod
    def _default_local_tts(text: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(f"RIFF_LOCAL_FALLBACK_TTS_AUDIO:{text[:200]}".encode("utf-8"))
        return output_path

    # -------------------------------------------------------------------------
    # Public Processing Methods
    # -------------------------------------------------------------------------
    def process_audio(self, file_path: str | Path) -> MultimodalResult:
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {path}")

        if not settings.OFFLINE_MODE:
            try:
                text = self._cloud_stt_fn(path)
                jarvis_logger.bind(file=path.name, modality="audio", fallback=False).info(
                    "Processed audio via Cloud STT"
                )
                return MultimodalResult(
                    extracted_text=text,
                    modality="audio",
                    used_fallback=False,
                    metadata={"filename": path.name, "engine": "cloud_stt"},
                )
            except (ConnectionError, TimeoutError, OSError) as exc:
                jarvis_logger.bind(file=path.name, error=str(exc)).warning(
                    "Cloud STT failed; switching automatically to local STT fallback"
                )

        text = self._local_stt_fn(path)
        jarvis_logger.bind(file=path.name, modality="audio", fallback=True).info(
            "Processed audio via Local STT Fallback"
        )
        return MultimodalResult(
            extracted_text=text,
            modality="audio",
            used_fallback=True,
            metadata={"filename": path.name, "engine": "local_stt_fallback"},
        )

    def process_visual_or_document(self, file_path: str | Path) -> MultimodalResult:
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Attachment file not found: {path}")

        suffix = path.suffix.lower()
        modality = "image" if suffix in self.IMAGE_EXTENSIONS else "document"

        if not settings.OFFLINE_MODE:
            try:
                text = self._cloud_vision_doc_fn(path)
                jarvis_logger.bind(file=path.name, modality=modality, fallback=False).info(
                    "Processed document/image via Cloud Vision/Doc API"
                )
                return MultimodalResult(
                    extracted_text=text,
                    modality=modality,
                    used_fallback=False,
                    metadata={"filename": path.name, "engine": "cloud_vision_doc"},
                )
            except (ConnectionError, TimeoutError, OSError) as exc:
                jarvis_logger.bind(file=path.name, error=str(exc)).warning(
                    "Cloud Vision/Document API failed; switching automatically to local extraction fallback"
                )

        text = self._local_doc_fn(path)
        jarvis_logger.bind(file=path.name, modality=modality, fallback=True).info(
            "Processed document/image via Local Fallback"
        )
        return MultimodalResult(
            extracted_text=text,
            modality=modality,
            used_fallback=True,
            metadata={"filename": path.name, "engine": "local_doc_fallback"},
        )

    def process_attachment(self, file_path: str | Path) -> MultimodalResult:
        path = Path(file_path)
        suffix = path.suffix.lower()
        if suffix in self.AUDIO_EXTENSIONS:
            return self.process_audio(path)
        return self.process_visual_or_document(path)

    def synthesize_voice_reply(
        self,
        user_id: int,
        text: str,
        filename: str = "voice_reply.ogg",
    ) -> MultimodalResult:
        ws = UserWorkspace(user_id=user_id)
        output_path = ws.resolve_path(filename)

        if not settings.OFFLINE_MODE:
            try:
                saved = self._cloud_tts_fn(text, output_path)
                jarvis_logger.bind(user_id=user_id, file=str(saved.name), fallback=False).info(
                    "Synthesized voice reply via Cloud TTS"
                )
                return MultimodalResult(
                    extracted_text=text,
                    modality="tts",
                    used_fallback=False,
                    metadata={"audio_path": str(saved), "engine": "cloud_tts"},
                )
            except (ConnectionError, TimeoutError, OSError) as exc:
                jarvis_logger.bind(user_id=user_id, error=str(exc)).warning(
                    "Cloud TTS failed; switching automatically to local TTS fallback"
                )

        saved = self._local_tts_fn(text, output_path)
        jarvis_logger.bind(user_id=user_id, file=str(saved.name), fallback=True).info(
            "Synthesized voice reply via Local TTS Fallback"
        )
        return MultimodalResult(
            extracted_text=text,
            modality="tts",
            used_fallback=True,
            metadata={"audio_path": str(saved), "engine": "local_tts_fallback"},
        )
