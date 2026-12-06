"""Tempo (BPM) and musical key of a song.

Runs inside the AI engine (librosa and numpy come with audio-separator), NOT inside HyperLoader.
Key: the average chroma of the harmonic part (drums blur it) compared with the Krumhansl-Kessler major/minor
profiles in all 12 positions – the best match wins. Tempo: librosa's beat tracker.
"""
import numpy as np

NOTES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"]
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def detect_key(chroma_mean):
    """(key name like "A minor", correlation -1..1) for a 12-value pitch-class profile starting at C."""
    best_r, best = -2.0, ""
    for root in range(12):
        for profile, mode in ((MAJOR, "major"), (MINOR, "minor")):
            r = float(np.corrcoef(chroma_mean, np.roll(profile, root))[0, 1])
            if r > best_r:
                best_r, best = r, f"{NOTES[root]} {mode}"
    return best, best_r


def analyze(path, max_seconds=300):
    """{"bpm": 120.2, "key": "A minor", "key_confidence": 0.81} – empty for clips shorter than 5 seconds."""
    import librosa

    y, sr = librosa.load(path, sr=22050, mono=True, duration=max_seconds)
    if y.size < sr * 5:
        return {}
    tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
    bpm = float(np.atleast_1d(tempo)[0])  # coarse: a whole number of 23 ms frames per beat (117.5, 123 …)
    times = librosa.frames_to_time(beats, sr=sr)
    if len(times) >= 8:  # finer: the average distance of the beats found (missed/extra beats left out)
        gaps = np.diff(times)
        med = np.median(gaps)
        good = gaps[np.abs(gaps - med) < 0.15 * med]
        if good.size:
            bpm = 60.0 / float(good.mean())
    chroma = librosa.feature.chroma_cqt(y=librosa.effects.harmonic(y), sr=sr)
    key, confidence = detect_key(chroma.mean(axis=1))
    return {"bpm": round(bpm, 1), "key": key, "key_confidence": round(confidence, 2)}
