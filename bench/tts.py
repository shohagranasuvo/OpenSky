"""Synthesize test speech with the system libespeak-ng. 16 kHz mono int16 PCM, no audio device."""
import ctypes
import numpy as np

_lib = None
_rate = 0
_chunks = []
CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)


@CALLBACK
def _collect(wav, count, _events):
    if wav and count > 0:
        _chunks.append(np.ctypeslib.as_array(wav, shape=(count,)).copy())
    return 0


def _init():
    global _lib, _rate
    if _lib is None:
        lib = ctypes.CDLL("libespeak-ng.so.1")
        _rate = lib.espeak_Initialize(2, 0, None, 0)  # AUDIO_OUTPUT_SYNCHRONOUS
        if _rate <= 0:
            raise RuntimeError("espeak-ng unavailable")
        lib.espeak_SetSynthCallback(_collect)
        _lib = lib
    return _lib


def speak(text, voice="en", rate=165, pad=0.4):
    lib = _init()
    lib.espeak_SetVoiceByName(voice.encode())
    lib.espeak_SetParameter(1, rate, 0)  # espeakRATE
    _chunks.clear()
    data = text.encode()
    lib.espeak_Synth(data, len(data) + 1, 0, 0, 0, 0x10, None, None)  # espeakCHARS_UTF8
    lib.espeak_Synchronize()
    audio = np.concatenate(_chunks) if _chunks else np.zeros(0, np.int16)
    src = np.arange(audio.size) / _rate
    dst = np.arange(int(audio.size * 16000 / _rate)) / 16000
    out = np.interp(dst, src, audio.astype(np.float32)).astype(np.int16)
    silence = np.zeros(int(16000 * pad), np.int16)
    return np.concatenate([silence, out, silence]).tobytes()
