# Audio

Four things Podlibre does to a recording before it is published: quieten what is between the
words, even out the difference between a shout and an aside, set the peak, and set the loudness.

They are four steps of the workflow rather than one button, because a podcaster does them
separately and may not want all of them. They are one plugin, because they share their plumbing.

## Nothing is overwritten

A step reads each of the episode's clips, processes it, and writes a **new file beside the
original** with the step's name in it:

```
episodes/le-son-du-silence/take.wav
episodes/le-son-du-silence/take.normalised.wav     ← written
```

The clip is then pointed at the new file. The original stays on disk, so a step can be undone by
hand, and a filter applied by mistake costs nothing. A clip's source is relative to the show's
folder, so all of this survives the folder being copied to another machine.

Each step has its own name, so a folder says what has been done to it and in what order:

| Step | Writes |
|---|---|
| Reduce noise | `take.denoised.wav` |
| Compress | `take.compressed.wav` |
| Normalise | `take.normalised.wav` |
| Normalise loudness | `take.levelled.wav` |

Nothing tidies these up. Disk is cheap and a recording is not repeatable.

## Loudness, and why it has its own module

Every podcast host normalises to a loudness target — Apple and Spotify both aim at −16 LUFS for
stereo. A meter that is wrong is wrong in every episode published through it, and wrong by a
fraction of a decibel is invisible to any listening test. So the measurement is
[ITU-R BS.1770](https://www.itu.int/rec/R-REC-BS.1770) integrated loudness, implemented properly
and checked against the EBU's own conformance signals.

**The gating is the point.** BS.1770 throws away the quiet blocks before averaging: anything below
−70 LUFS absolutely, and anything more than 10 LU below the rest of the programme. Without it the
silence between sentences drags the number down — 3.6 LU on ten seconds of speech against ten of
silence — and a podcast normalised on that number is published that much too loud.

| | |
|---|---|
| Measured against | EBU Tech 3341 cases 1 and 2 |
| Error | 0.007 LU, where the tolerance is 0.1 |
| Sample rates | Any; a 44.1 kHz file reads the same as a 48 kHz one |

The K-weighting coefficients are the standard's own rather than derived from its analog
prototype. Deriving them is a textbook exercise and it was got wrong the first time here — the
shelf came out 0.25 dB off at 1 kHz, which nothing but a conformance signal would have caught.

Filtering is done in the frequency domain, one block at a time, because a biquad in the time
domain is a sample-by-sample recursion that Python cannot do at this scale and the project has no
SciPy. Each bin is weighted at its real frequency, which is what resampling to 48 kHz first would
amount to, without the resampling.

Silence, and audio shorter than one 400 ms block, have **no** loudness rather than a very low one.
A caller that read silence as "very quiet" and applied the gain that implies would destroy the
file.

## The filters

| Step | What it is | Default |
|---|---|---|
| Reduce noise | Two high-pass stages, then a gate | 80 Hz, 12 dB/octave; gate at −40 dB, 4:1 |
| Compress | A compressor, gentle by the standards of music | −18 dBFS, 3:1 |
| Normalise | Scale so the peak sits below the ceiling | −1 dBFS |
| Normalise loudness | Measured gain, then a brickwall limiter | −16 LUFS, ceiling −1 dBFS |

Three details are worth knowing because each was wrong before it was measured.

**A gate measures level, not RMS.** Broadband hiss peaks about 13 dB above its RMS, so a threshold
set at the noise floor's RMS never engages at all — which looks exactly like a filter that works
and does nothing.

**One high-pass stage is 6 dB per octave**, which leaves a 30 Hz rumble only 9 dB down. Two stages
give the 12 dB per octave speech wants.

**The limiter after the gain is a brickwall limiter, not a "limiter".** pedalboard's `Limiter` is
loudness-maximising and adds makeup gain: putting it after a measured gain overshot the target by
4.75 dB, undoing the whole point of measuring. `BrickwallLimiter` only prevents clipping, and does
it on true peak, which is what the −1 dBFS ceiling is for — a file peaking at exactly 0 comes out
of an MP3 encoder clipped.

## What it declares, and what it writes

| Field | |
|---|---|
| `audio_file` | where the episode's audio is. **Declared, not written** — it is what these steps require, and something that imports audio is what sets it |
| `loudness_lufs` | what the meter read, written after the last step that changed it |

Both are shared, so an exporter can check an episode is at the level a host wants without knowing
this plugin exists. See [the data model](data-model.md).

Which means the four steps read *waiting for `audio_file`* in this version: nothing ships that
imports audio into an episode yet — `import_audio` has no provider — so there is nothing for them
to work on. The plumbing, the meter and the filters are finished and tested against signals whose
answer is known; what is missing is the step before them.

## Testing it

The processing and the measurement are in modules that import nothing from Podlibre, so both are
tested against signals whose answer is known — the EBU's tones for the meter, and for the filters
a signal built so that the thing being tested is the thing that changes.

That matters more here than elsewhere. Audio is the easiest thing to test badly: run the filter,
see no exception, call it working. A filter that quietly does nothing passes that and fails every
test in `tests/test_filters.py`.
