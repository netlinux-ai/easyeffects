"""Test signals, WAV files and measurements."""

import struct

import numpy as np

RATE = 48000


def write(path, samples, rate=RATE):
    data = np.asarray(samples, dtype="<f4")
    if data.ndim == 1:
        data = data[:, None]
    channels = data.shape[1]
    raw = data.tobytes()
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(raw)) + b"WAVEfmt ")
        f.write(struct.pack("<IHHIIHH", 16, 3, channels, rate, rate * channels * 4, channels * 4, 32))
        f.write(b"data" + struct.pack("<I", len(raw)) + raw)


def read(path):
    """Read a stereo float WAV. The size in the header is not used because an
    interrupted recorder may not have updated it."""
    raw = open(path, "rb").read()
    start = raw.index(b"data") + 8
    return np.frombuffer(raw[start:start + (len(raw) - start) // 8 * 8], "<f4").reshape(-1, 2).astype(float)


def seconds(duration, rate=RATE):
    return np.arange(int(duration * rate)) / rate


def stereo(left, right=None):
    return np.stack([left, left if right is None else right], 1)


def tone(frequency, duration, level_db=-12.0, rate=RATE):
    """A sine with short fades. So it does not start or stop with a click."""
    t = seconds(duration, rate)
    fade = np.clip(np.minimum(t, duration - t) / 0.01, 0, 1)
    return 10 ** (level_db / 20) * np.sin(2 * np.pi * frequency * t) * fade


def rich(duration, seed=1):
    """Harmonics, noise and level changes. It gives work to every kind of effect."""
    rng = np.random.default_rng(seed)
    t = seconds(duration)
    envelope = 0.05 + 0.95 * (np.sin(2 * np.pi * 1.3 * t) > 0)
    phase = np.cumsum(110 + 60 * np.sin(2 * np.pi * 0.8 * t)) / RATE
    voice = sum(np.sin(2 * np.pi * k * phase) / k for k in range(1, 20))
    left = 0.18 * voice + 0.05 * np.sin(2 * np.pi * 7000 * t) + 0.03 * rng.standard_normal(t.size)
    right = 0.15 * voice + 0.12 * np.sin(2 * np.pi * 330 * t) + 0.03 * rng.standard_normal(t.size)
    return stereo(envelope * left, envelope * right)


def padded(samples, before=1.0, after=0.5):
    """Silence around the signal hides the moment when streams are being linked."""
    zeros = lambda s: np.zeros((int(s * RATE), samples.shape[1]))
    return np.concatenate([zeros(before), samples, zeros(after)])


def db(value):
    return 20 * np.log10(max(float(value), 1e-12))


def rms_db(samples):
    return db(np.sqrt(np.mean(np.square(samples)))) if len(samples) else -240.0


def peak_db(samples):
    return db(np.abs(samples).max()) if len(samples) else -240.0


def trim(samples, threshold=1e-3):
    """Remove the silence before and after the signal."""
    loud = np.flatnonzero(np.abs(samples).max(1) > threshold)
    return samples[loud[0]:loud[-1] + 1] if len(loud) else samples[:0]


def middle(samples, skip=0.3):
    """Leave out the edges, where effects are still settling."""
    n = int(skip * RATE)
    return trim(samples)[n:-n]


def frequency(samples):
    """The strongest frequency, in Hz."""
    x = samples * np.hanning(len(samples))
    spectrum = np.abs(np.fft.rfft(x, 2 ** 20))
    return float(np.argmax(spectrum)) * RATE / 2 ** 20


def level_at(samples, f):
    """Level of one frequency, in dB. A full scale sine is 0 dB."""
    w = np.hanning(len(samples))
    return db(2 * abs(np.sum(samples * w * np.exp(-2j * np.pi * f * np.arange(len(samples)) / RATE))) / w.sum())


def lag(a, b):
    """How many samples a is later than b."""
    size = 2 ** int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size)
    k = int(np.argmax(c))
    return k - size if k > size // 2 else k


def difference_db(a, b):
    """Level of a - b relative to a after aligning them. -240 means that every
    sample is identical."""
    a, b = (x[max(0, np.flatnonzero(np.abs(x).max(1) > 2e-3)[0] - 4800):]
            if np.abs(x).max(initial=0) > 2e-3 else x[:0] for x in (a, b))
    if not len(a) or not len(b):
        return 0.0
    k = lag(a.sum(1), b.sum(1))
    a, b = (a[k:], b) if k > 0 else (a, b[-k:])
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    return db(np.sqrt(np.mean((a - b) ** 2)) / max(np.sqrt(np.mean(a ** 2)), 1e-12))


def gaps_ms(samples, threshold=1e-5, minimum=1.0):
    """Lengths of the silent parts inside a continuous signal, in milliseconds."""
    quiet = np.abs(trim(samples)).max(1) < threshold
    edges = np.flatnonzero(np.diff(np.r_[0, quiet.astype(int), 0]))
    lengths = (edges[1::2] - edges[::2]) * 1000 / RATE
    return [round(float(x), 1) for x in lengths if x >= minimum]
