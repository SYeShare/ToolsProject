"""Bounded media validation. CL-603A accepts only an internal PCM WAV fixture.
No user uploads or persistent files are enabled until the asset backup contract exists.
"""
import hashlib
import io
import struct
import wave

MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 60

class AssetError(ValueError):
    pass

def inspect_wav(data: bytes):
    if not isinstance(data, bytes) or len(data) < 44 or len(data) > MAX_AUDIO_BYTES:
        raise AssetError("Invalid WAV size")
    # Reject truncated or trailing bytes rather than trusting filename/MIME.
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE" or struct.unpack_from("<I", data, 4)[0] + 8 != len(data):
        raise AssetError("Invalid WAV header")
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            channels, width, rate, frames = audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()
            if audio.getcomptype() != "NONE" or channels not in (1, 2) or width != 2 or not 8000 <= rate <= 48000 or not 0 < frames <= rate * MAX_AUDIO_SECONDS:
                raise AssetError("Unsupported PCM WAV")
            expected = frames * channels * width
            if expected > MAX_AUDIO_BYTES or len(audio.readframes(frames)) != expected:
                raise AssetError("Truncated WAV")
    except (wave.Error, EOFError, struct.error) as exc:
        raise AssetError("Invalid WAV") from exc
    return {"mime": "audio/wav", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "duration_ms": (frames * 1000 + rate - 1) // rate}
