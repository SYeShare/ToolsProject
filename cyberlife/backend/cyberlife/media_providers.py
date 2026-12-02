"""Mock adapter only; no network or credential access in CL-603A."""
import io
import wave
from .assets import inspect_wav

def fixture_wav():
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * 1600)
    return output.getvalue()

class MockMedia:
    def diagnostic(self, capability):
        asset = inspect_wav(fixture_wav())
        if capability == "stt":
            return {"simulated": True, "asset": asset, "sample_text": "模拟转写样例（非实际识别）", "quantity": asset["duration_ms"], "unit": "ms"}
        if capability == "tts":
            return {"simulated": True, "asset": asset, "sample_text": "模拟语音样例（静音 PCM，非真实合成）", "quantity": len("语音服务测试"), "unit": "characters"}
        raise ValueError("Unsupported media capability")
