from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".valorant-translator")) / "ValorantTranslator"
MODEL_DIR = APP_DIR / "models"
CONFIG_FILE = APP_DIR / "config.json"
LOCAL_ASR = "whisper"
LOCAL_TRANSLATION = "m2m100_418M"
ONLINE_ASR = "samefreq_cloud_asr"
ONLINE_TRANSLATION = "samefreq_cloud_translation"
DEFAULT_CLOUD_URL = "https://samefreq.cn"
_SAVE_LOCK = Lock()
CAPTION_FONT_RANGE = (14, 60)
CAPTION_FRAME_SCALE_RANGE = (50, 150)
DEFAULT_CAPTION_FRAME_SCALE = 100
CAPTION_OPACITY_RANGE = (0, 100)
CAPTION_THEMES = ("game", "dark", "light", "high_contrast")
HOTKEY_PRESET_NAMES = (
    "Ctrl+Shift+T / Ctrl+Shift+Z", "Alt+T / Alt+Z", "Ctrl+Alt+T / Ctrl+Alt+Z",
)
MAX_HOTKEY_PROFILES = 20
MAX_HOTKEY_PROFILE_NAME = 32
_RESERVED_HOTKEY_NAMES = frozenset(name.casefold() for name in (
    *HOTKEY_PRESET_NAMES, "Custom", "自定义", "Ctrl+Shift+T/Z", "Alt+T/Z", "Ctrl+Alt+T/Z",
))
_CAPTION_APPEARANCE_MAX_BYTES = 1024 * 1024
_CAPTION_APPEARANCE = {
    "font_size": CAPTION_FONT_RANGE,
    "overlay_opacity": CAPTION_OPACITY_RANGE,
    "show_original": None,
}
SPEED_MODES = {
    "extreme": (ONLINE_ASR, ONLINE_TRANSLATION, True),
    "balanced": (LOCAL_ASR, LOCAL_TRANSLATION, True),
    "precise": (LOCAL_ASR, LOCAL_TRANSLATION, False),
}


@dataclass
class Settings:
    device_id: str = ""
    language: str = "auto"
    target_language: str = "zh"
    ui_language: str = "zh"
    asr_provider: str = LOCAL_ASR
    whisper_model: str = "tiny"
    fast_mode: bool = True
    translation_model: str = LOCAL_TRANSLATION
    speed_mode: str = "balanced"
    cloud_url: str = DEFAULT_CLOUD_URL
    cloud_access_token: str = field(default="", repr=False)
    cloud_refresh_token: str = field(default="", repr=False)
    # Online provider choice, as seen by the client: "domestic" or "foreign".
    # The server maps these to its upstreams; provider/model names are never
    # shown in the UI. Default is domestic.
    online_provider: str = "domestic"
    compute_device: str = "auto"
    font_size: int = 28
    overlay_x: int = 80
    overlay_y: int = 80
    overlay_opacity: int = 65
    overlay_screen: int = 0
    show_original: bool = True
    caption_theme: str = "game"
    save_history: bool = True
    click_through: bool = False
    normal_window: bool = True
    model_source: str = "cos"
    model_dir: str = ""
    game: str = "valorant"
    game_terms: bool = True
    official_lines: bool = True
    asr_correction: bool = True
    teammate_only: bool = True
    routing_intro_seen: bool = False
    routing_verified_id: str = ""
    accent: str = "#FF4655"
    game_accents: dict[str, str] = field(default_factory=dict)
    reduce_motion: bool = False
    background_theme: str = "default"
    background_color: str = ""
    ptt_hotkey: str = "<ctrl>+<shift>+z"
    microphone_id: str = ""
    onboarding_done: bool = False
    hotkey: str = "<ctrl>+<shift>+t"
    vad_level: int = 1
    max_task_age: float = 9.0
    translation_timeout: float = 4.0
    subtitle_seconds: float = 5.0
    tts_enabled: bool = False
    tts_voice_id: str = ""
    tts_rate: int = 180
    tts_volume: int = 100
    hotkey_profiles: dict[str, list[str]] = field(default_factory=dict)
    active_hotkey_profile: str = ""
    caption_frame_scale: int = DEFAULT_CAPTION_FRAME_SCALE

    @property
    def source_language(self) -> str:
        """Legacy `language` remains the persisted source-language setting."""
        return self.language

    def select_speed_mode(self, mode: str) -> bool:
        self.asr_provider, self.translation_model, self.fast_mode = SPEED_MODES[mode]
        self.speed_mode = mode
        if mode == "precise":
            self.game_terms = self.official_lines = self.asr_correction = True
        return True

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            settings = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
            if settings.cloud_url in ("https://cloud.samefreq.example", "https://cloud.samefreq.example/"):
                settings.cloud_url = DEFAULT_CLOUD_URL
                settings.cloud_access_token = settings.cloud_refresh_token = ""
            if type(settings.tts_enabled) is not bool:
                settings.tts_enabled = False
            if not isinstance(settings.tts_voice_id, str):
                settings.tts_voice_id = ""
            settings.tts_rate = min(300, max(80, settings.tts_rate)) if type(settings.tts_rate) is int else 180
            settings.tts_volume = min(100, max(0, settings.tts_volume)) if type(settings.tts_volume) is int else 100
            settings.hotkey_profiles = _clean_hotkey_profiles(settings.hotkey_profiles)
            active = settings.active_hotkey_profile
            active = active.strip() if isinstance(active, str) else ""
            if settings.hotkey_profiles.get(active) != [settings.hotkey, settings.ptt_hotkey]:
                active = ""
            settings.active_hotkey_profile = active
            scale = settings.caption_frame_scale
            if type(scale) is not int or not CAPTION_FRAME_SCALE_RANGE[0] <= scale <= CAPTION_FRAME_SCALE_RANGE[1]:
                settings.caption_frame_scale = DEFAULT_CAPTION_FRAME_SCALE
            if settings.caption_theme not in CAPTION_THEMES:
                settings.caption_theme = "game"
            if settings.speed_mode not in SPEED_MODES:
                settings.speed_mode = "balanced"
            if settings.ui_language not in ("zh", "en"):
                settings.ui_language = "zh"
            if settings.online_provider not in ("domestic", "foreign"):
                settings.online_provider = "domestic"
            if settings.speed_mode == "extreme" and settings.asr_provider == ONLINE_ASR:
                settings.asr_provider, settings.translation_model = ONLINE_ASR, ONLINE_TRANSLATION
            else:
                if settings.speed_mode == "extreme":
                    settings.select_speed_mode("balanced")
                settings.asr_provider, settings.translation_model = LOCAL_ASR, LOCAL_TRANSLATION
            if any(key.startswith("azure_") for key in data):
                try:
                    settings.save()
                except OSError:
                    pass
            return settings
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self) -> None:
        with _SAVE_LOCK:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            _write_json(CONFIG_FILE, asdict(self))

    def export_caption_appearance(self, path: Path) -> None:
        if path.resolve() == CONFIG_FILE.resolve():
            raise ValueError("Choose a separate file for the appearance backup")
        _write_json(path, {
            "format": "samefreq-caption-appearance",
            "version": 1,
            "appearance": _caption_appearance({
                name: getattr(self, name) for name in (*_CAPTION_APPEARANCE, "caption_theme")
            }),
        })

    def import_caption_appearance(self, path: Path) -> None:
        with path.open("rb") as source:
            raw = source.read(_CAPTION_APPEARANCE_MAX_BYTES + 1)
        if len(raw) > _CAPTION_APPEARANCE_MAX_BYTES:
            raise ValueError("Caption appearance file exceeds 1 MiB")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        if "format" in data:
            if (data["format"] != "samefreq-caption-appearance"
                    or type(data.get("version")) is not int or data["version"] != 1):
                raise ValueError("Unsupported appearance backup format")
            data = data.get("appearance")
            if not isinstance(data, dict) or not _CAPTION_APPEARANCE.keys() <= data.keys():
                raise ValueError("Incomplete appearance backup")
        # Older config.json files store these fields at the top level.
        changes = _caption_appearance(data)
        replace(self, **changes).save()
        for name, value in changes.items():
            setattr(self, name, value)


def hotkey_profile_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > MAX_HOTKEY_PROFILE_NAME or name.casefold() in _RESERVED_HOTKEY_NAMES:
        raise ValueError("Invalid hotkey profile name")
    return name


def _clean_hotkey_profiles(data) -> dict[str, list[str]]:
    if not isinstance(data, dict):
        return {}
    profiles = {}
    seen = set()
    for raw_name, pair in data.items():
        try:
            name = hotkey_profile_name(raw_name)
        except ValueError:
            continue
        folded = name.casefold()
        if folded in seen or not isinstance(pair, list) or len(pair) != 2:
            continue
        if not all(isinstance(key, str) and key.strip() for key in pair):
            continue
        profiles[name] = pair
        seen.add(folded)
        if len(profiles) == MAX_HOTKEY_PROFILES:
            break
    return profiles


def _caption_appearance(data: dict) -> dict:
    changes = {}
    for name, bounds in _CAPTION_APPEARANCE.items():
        if name not in data:
            continue
        value = data[name]
        if bounds is None:
            valid = type(value) is bool
        else:
            valid = type(value) is int and bounds[0] <= value <= bounds[1]
        if not valid:
            raise ValueError(f"Invalid appearance field: {name}")
        changes[name] = value
    if "caption_theme" in data:
        theme = data["caption_theme"]
        if theme not in CAPTION_THEMES:
            raise ValueError("Invalid appearance field: caption_theme")
        changes["caption_theme"] = theme
    if not changes:
        raise ValueError("No caption appearance fields found")
    return changes


def _write_json(path: Path, data: dict) -> None:
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    tmp = Path(temporary.name)
    try:
        with temporary:
            json.dump(data, temporary, ensure_ascii=False, indent=2)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def get_model_dir(settings: Settings | None = None, *, default: Path | None = None) -> Path:
    """Resolve the saved model location, keeping the existing default for old settings."""
    settings = settings if settings is not None else Settings.load()
    location = settings.model_dir
    if isinstance(location, str) and location.strip():
        return Path(location).expanduser().resolve()
    return default if default is not None else MODEL_DIR
