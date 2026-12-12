"""Give each delivered song a clean ending: a short fade-out, then digital silence."""
import numpy as np
import soundfile as sf

FADE_S = 3.0
SILENCE_S = 2.0
_ACTIVE = 10 ** (-60 / 20)  # same -60 dBFS line release_preflight uses for silence


def finish_ending(source, target, *, fade_s=FADE_S, silence_s=SILENCE_S):
    """Write `source` to `target` (new file) with the fade and silence added.

    The fade ends where the music ends (last sample above -60 dBFS), so a long
    silent tail is cut first and replaced by exactly `silence_s` seconds of zeros.
    Gain only goes down, so the true peak never rises above the master's.
    """
    info = sf.info(str(source))
    data, sr = sf.read(str(source), dtype='float64', always_2d=True)
    active = np.flatnonzero(np.any(np.abs(data) >= _ACTIVE, axis=1))
    end = int(active[-1]) + 1 if active.size else 0
    music = data[:end].copy()
    fade = min(int(round(fade_s * sr)), end)
    if fade > 0:
        ramp = 0.5 * (1 + np.cos(np.pi * np.arange(1, fade + 1) / fade))
        music[end - fade:] *= ramp[:, None]
    silence = np.zeros((int(round(silence_s * sr)), data.shape[1]))
    with open(target, 'xb') as writer:
        sf.write(writer, np.concatenate([music, silence]), sr,
                 subtype=info.subtype, format='WAV')
