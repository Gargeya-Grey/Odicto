"""Sounds for speech tests, made with numpy: no recording of a person is stored in the repository.

``voice`` is a buzz at a changing pitch through moving vowel resonances. The real voice detector
hears it as a voice; ``room``, ``typing`` and ``breath`` are the sounds it must not hear as one.
``whisper`` is air through the same resonances: the detector does not hear a voice there either.
"""
import numpy as np

RATE = 16000
_VOWELS = ((730, 1090, 2440), (270, 2290, 3010), (300, 870, 2240), (530, 1840, 2480), (570, 840, 2410))


def voice(seconds: float, pitch: float = 120.0, level: float = 0.1, syllable: float = 0.22) -> np.ndarray:
    count = int(seconds * RATE)
    time = np.arange(count) / RATE
    pitches = pitch * (1 + 0.12 * np.sin(2 * np.pi * 0.7 * time))
    phase = 2 * np.pi * np.cumsum(pitches) / RATE
    vowel = (time / syllable).astype(int) % len(_VOWELS)
    out = np.zeros(count)
    for harmonic in range(1, 30):
        gain = np.zeros(count)
        for index, resonances in enumerate(_VOWELS):
            here = vowel == index
            for centre, weight in zip(resonances, (1.0, 0.6, 0.3)):
                gain[here] += weight / (1 + ((harmonic * pitches[here] - centre) / 90.0) ** 2)
        out += gain / harmonic ** 0.3 * np.sin(harmonic * phase)
    out *= np.sin(np.pi * (time / syllable % 1)) ** 0.5
    return (out * level / np.sqrt(np.mean(out ** 2))).astype(np.float32)


def whisper(seconds: float, level: float = 0.01, syllable: float = 0.22, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed + 300)
    length = int(syllable * RATE)
    hertz = np.fft.rfftfreq(length, 1 / RATE)
    syllables = []
    for index in range(-(-int(seconds * RATE) // length)):
        gain = sum(weight / (1 + ((hertz - centre) / 90.0) ** 2)
                   for centre, weight in zip(_VOWELS[index % len(_VOWELS)], (1.0, 0.6, 0.3)))
        air = np.fft.irfft(np.fft.rfft(rng.standard_normal(length)) * gain * (hertz > 450), length)
        syllables.append(air * np.sin(np.linspace(0, np.pi, length)) ** 0.5)
    out = np.concatenate(syllables)[: int(seconds * RATE)]
    return (out * level / np.sqrt(np.mean(out ** 2))).astype(np.float32)


def room(seconds: float, level: float = 0.001, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * RATE)) * level).astype(np.float32)


def typing(seconds: float, seed: int = 0) -> np.ndarray:
    """Key clicks of 35 ms, four to ten a second, louder than the room."""
    rng = np.random.default_rng(seed + 100)
    out = room(seconds, seed=seed)
    length = int(0.035 * RATE)
    at = 0.1
    while at < seconds - 0.05:
        click = rng.standard_normal(length) * np.exp(-np.arange(length) / (0.006 * RATE))
        start = int(at * RATE)
        click = click[: out.size - start] * rng.uniform(0.03, 0.09) / np.max(np.abs(click))
        out[start:start + click.size] += click.astype(np.float32)
        at += rng.uniform(0.1, 0.25)
    return out


def breath(seconds: float, seed: int = 0) -> np.ndarray:
    """A breath of up to 0.9 s, then the room."""
    rng = np.random.default_rng(seed + 200)
    out = room(seconds, seed=seed)
    count = min(out.size, int(0.9 * RATE))
    spectrum = np.fft.rfft(rng.standard_normal(count))
    hertz = np.fft.rfftfreq(count, 1 / RATE)
    air = np.fft.irfft(spectrum * ((hertz > 400) & (hertz < 3500)), count)
    air *= np.sin(np.linspace(0, np.pi, count)) ** 2
    out[:count] += (air / np.sqrt(np.mean(air ** 2)) * 0.012).astype(np.float32)
    return out
