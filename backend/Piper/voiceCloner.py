# import wave
# from piper import PiperVoice

# voice = PiperVoice.load(r"C:\Users\neera\Downloads\Piper_my\Piper\en_GB-alan-medium.onnx")
# with wave.open("test1.wav", "wb") as wav_file:
#     voice.synthesize_wav("The rapid growth of artificial intelligence over the past decade has reshaped ", wav_file)

# import io
# import wave
# from piper import PiperVoice

# MODEL_PATH = r"C:\Users\neera\Downloads\Piper_my\Piper\en_GB-alan-medium.onnx"
# voice = PiperVoice.load(MODEL_PATH)

# def synthesize_text_to_wav(text: str, output_path: str = "output.wav"):
#     with wave.open(output_path, "wb") as wav_file:
#         voice.synthesize_wav(text, wav_file)
#     return output_path


import io
import wave
import os
import tempfile
import hashlib
from datetime import datetime
try:
    from piper import PiperVoice
except Exception as piper_import_error:
    PiperVoice = None

from common.runtime_config import load_runtime_config, optional_env

load_runtime_config()

MODEL_PATH = optional_env(
    "PIPER_MODEL_PATH",
    os.path.join(os.path.dirname(__file__), "en_US-kusal-medium.onnx"),
)

# Initialize voice model globally
voice = None

def initialize_voice():
    """Initialize the Piper voice model"""
    global voice
    if PiperVoice is None:
        raise RuntimeError(f"Piper is not installed or failed to import: {piper_import_error}")
    if voice is None:
        try:
            print(f"[INFO] Loading Piper voice model from: {MODEL_PATH}")
            voice = PiperVoice.load(MODEL_PATH)
            print("[DONE] Piper voice model loaded successfully")
        except Exception as e:
            print(f"[ERROR] Failed to load Piper voice model: {e}")
            raise RuntimeError(f"Voice model initialization failed: {e}")

LEADING_SILENCE_SECONDS = float(optional_env("TTS_LEADING_SILENCE_SECONDS", "0.3") or 0.3)


def _prepend_silence(path: str, seconds: float = None) -> None:
    """Put a short silence before the speech so the player/audio device waking up cannot clip the
    first word. Best effort: on any problem the original file is left as is."""
    seconds = LEADING_SILENCE_SECONDS if seconds is None else seconds
    if seconds <= 0:
        return
    try:
        with wave.open(path, "rb") as src:
            params = src.getparams()
            frames = src.readframes(src.getnframes())
        silence = bytes(int(params.framerate * seconds) * params.nchannels * params.sampwidth)
        with wave.open(path, "wb") as dst:
            dst.setparams(params)
            dst.writeframes(silence + frames)
    except Exception as e:
        print(f"[WARN] Could not add leading silence to TTS audio: {e}")


def synthesize_text_to_wav(text: str, output_path: str = None):
    """Synthesize text to WAV file and return the path"""
    if voice is None:
        initialize_voice()
    
    if not output_path:
        # Create temporary file
        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
        output_path = temp_file.name
        temp_file.close()
    
    try:
        with wave.open(output_path, "wb") as wav_file:
            voice.synthesize_wav(text, wav_file)
        _prepend_silence(output_path)
        return output_path
    except Exception as e:
        print(f"[ERROR] Text synthesis failed: {e}")
        raise RuntimeError(f"Text synthesis failed: {e}")

def synthesize_text_to_bytes(text: str):
    """Synthesize text to WAV bytes (for direct upload)"""
    if voice is None:
        initialize_voice()
    
    try:
        # Create in-memory WAV file
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            voice.synthesize_wav(text, wav_file)
        
        wav_buffer.seek(0)
        return wav_buffer.getvalue()
    except Exception as e:
        print(f"[ERROR] Text synthesis to bytes failed: {e}")
        raise RuntimeError(f"Text synthesis to bytes failed: {e}")

def generate_filename(text: str, user_id: str = None):
    """Generate unique filename for TTS audio"""
    # Create hash of text for consistent naming
    text_hash = hashlib.md5(text.encode()).hexdigest()[:8]
    timestamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    
    if user_id:
        return f"tts_{user_id}_{text_hash}_{timestamp}.wav"
    else:
        return f"tts_{text_hash}_{timestamp}.wav"

# Defer initialization until the first real TTS request so the app can boot
# even when Piper is intentionally not installed on the server yet.
