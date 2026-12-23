# Audio

Four things Podlibre does to a recording before it is published: take the room out from under
the words, even out the difference between a shout and an aside, set the peak, and set the
loudness.

They are **one step** of the workflow, `filter_audio`, served by one plugin. They were four
steps, and that was wrong in three ways: it put four rows reading *prepare* on the strip for one
decision, it made the order of four buttons the user's problem, and it wrote four whole copies of
the episode to disk, each read back from the last. Which of them run, and how hard, is read on
the step's own page — where a passage can be [heard and seen](#listening-before-applying) through
the filters before anything is written.

## Nothing is overwritten

A step reads each of the episode's clips, processes it, and writes a **new file beside the
original**, named for the filters that ran:

```
episodes/le-son-du-silence/take.wav
episodes/le-son-du-silence/take.filtered.wav       ← written
```

The clip is then pointed at the new file. The original stays on disk and the clip goes on naming
it, so a step can be undone by hand and a filter applied by mistake costs nothing. Both paths are
relative to the show's folder, so all of this survives the folder being copied to another machine.

**Filtering again starts from the original**, not from the last copy: the new file replaces the
one the clip pointed at, and nothing is compressed or levelled twice.

All the chosen filters run in **one pass** and write **one** file. Where only one filter is on,
the file is named after it; where several are, they share a name, because a chain of four
suffixes names nothing anybody can read:

| On | Writes |
|---|---|
| Reduce noise, alone | `take.denoised.wav` |
| Compress, alone | `take.compressed.wav` |
| Normalise peak, alone | `take.normalised.wav` |
| Normalise loudness, alone | `take.levelled.wav` |
| More than one | `take.filtered.wav` |

The original is never deleted by a filter: a recording is not repeatable. Taking the audio off
the episode deletes both the original and the filtered copy.

## The page, and where its settings live

![The audio page while a passage plays: the spectrum before and after, the meters, and the rack of four filters](../assets/screenshots/audio.png)

A rack: one panel per filter, left to right in the order the sound goes through them, each with
a switch and its own dials. A filter that is in has a lit switch, the word *On* under its name and
a line of the accent along the top of its panel; one that is out says *Off*, and its panel sinks
back behind a broken outline with its dials dimmed. The state is written as well as lit so that
reading it does not depend on telling two colours apart. Above the rack are the instruments and the Play button — see
[Listening before applying](#listening-before-applying). Under it, one button that applies the
filters that are on to the whole episode.

The filters always run in the order the rack shows them, which is not a choice: rumble and hiss
come out before anything decides how loud the words are, and the level is set last, because
compressing after it would undo it.

Reducing noise is **off** to begin with, and the other three are on. It is the only one of the
four that changes what the recording sounds like rather than how loud it is, and deciding what in
a recording is noise is a decision for somebody who has heard the recording.

With peak and loudness normalisation both on, the peak pass is work whose result the next filter
replaces: normalising the loudness applies a measured gain and ends in a brickwall limiter at the
same ceiling. It costs one pass over samples already in memory, and it is what somebody who
switches the loudness pass off is left with.

**A dial** is dragged up and down, turned with the wheel or the arrow keys, and typed into
through the figure under it; Shift makes a drag five times finer and a double-click puts it back
where its filter starts. It stays on the steps its filter takes and inside its range. The
compressor's ratio and its two times are spread by ratio rather than evenly, because the
difference between 2:1 and 3:1 matters and the one between 18:1 and 19:1 does not. What a dial
says is stored when the hand lets go, not at every value it passes through.

The settings are kept **in the show file, against the workflow in use** — `Show.plugin_settings`,
in the `workflow_state` table. A setting that belongs to how this podcast is made belongs with
the way of working: copy the folder to another machine and the settings go with it, choose another
workflow and its own settings come with it.

A number the filter would refuse — a ratio of 500, a target above any host's — is brought into
range when it is read, because a show file can be written by hand or by a later version. One the
show file lacks, because it was written before the filter had that dial, is the filter's own
default: what that show was in fact being processed with.

### Presets, and a default of your own

A list at the top of the page turns every dial at once. Each preset is the defaults with a few
things changed, and is written that way in `presets.py`, so that it says what it is *for*:

| Preset | What differs from the standard one |
|---|---|
| Voice — standard | nothing: the filters as they come |
| Clean studio — light touch | compressor at −16 dBFS, 2:1, attack 10 ms, release 120 ms |
| Noisy room | noise reduction on at 12 dB, low cut at 100 Hz; compressor threshold −20 dBFS |
| Interview — uneven voices | compressor at −24 dBFS, 4:1, attack 3 ms, release 150 ms, 3 dB of make-up |
| Mono voice | target −19 LUFS, which is as loud in one channel as −16 is in two |
| Broadcast | compressor at −20 dBFS, 2:1; target −23 LUFS, the EBU R 128 level |
| Loud | compressor at −22 dBFS, 4:1, 2 dB of make-up; target −14 LUFS |

Which preset the list shows is worked out from the numbers, not remembered: one that has been
nudged is no longer that preset and the list says *Your own settings*, and one arrived at by hand
is named.

**Save as my default** keeps what is on the page as what a new podcast starts with. That one is
in the application's settings and not in the show: it is this person's habit rather than this
podcast's sound. It joins the list as *My default*. A show that has stored settings of its own
keeps them — somebody else's default must not change how a podcast they were handed sounds.

## Listening before applying

**Play renders half a minute of the episode through the filters and plays it.** Nothing is
written to the podcast: the passage is read from the original recording, run through the same
chain the step runs, and written as two scratch files — as recorded, and as filtered — in a
temporary folder that goes when Podlibre exits. The slider beside the button chooses which half
minute; an episode is first opened a fifth of the way in, because its first half minute is
usually its jingle.

It plays in **Podlibre's own player**, the one in the drawer, which the page asks for with
`self.listen(clips, …, reveal=False)`: one player in the window, so the preview stops when
something else is played and is stopped by the same controls. The drawer is left shut, because
the sound is drawn on this page and the drawer would open over the dials being turned to hear it.

**Bypass** swaps the filtered passage for the recorded one at the same word, which is the only
honest way to judge a filter: the two files are the same length, so the swap is a seek and not a
restart. Clicking the wave plays from there.

**Dragging on the wave keeps to one part of the passage**: a word that hisses, a breath, the one
sentence a dial is being turned for. Play then starts at the start of the part and, at its end,
goes round again until it is stopped: a part is chosen to hear the same words while a dial is
turned, and that takes more than one hearing. The passage as a whole still plays once. Bypass, a
click inside the part and a dial turned while listening all stay inside it. The page is what
sends the player round, so a part left playing when the page is left runs on to the end of the
passage and stops. The part is let go of by the cross in its corner, by
**Escape** anywhere on the page, or by a click on the wave outside it, and it goes with the
passage when the slider chooses another half minute. The page takes Escape only while there is a
part to let go of, so the key still closes whatever else it closes.

The small button before Play goes **back to the start** — of the part when there is one, of the
passage when there is not. While something plays it plays from there; while nothing does it only
moves the mark on the wave, and Play starts from it. Podlibre's player is moved by playing, so
the page keeps that place itself until Play is pressed.

**The space bar is Play and Stop** for as long as this page is the one showing, wherever the
keyboard happens to be: on a dial, on the wave, in the number under a dial, in the sidebar. It is
a shortcut of the window's rather than the button's own key, because a button takes Space only
while it was the last thing clicked — after Bypass, Space was Bypass again, and after a click on
the wave it was nothing. Three things follow from that. The buttons on the page are pressed with
**Return** instead. Space pressed with the keyboard on a button elsewhere in the window, while
this page is showing, plays the passage and does not press that button. And what a press does is
decided by what the round button is showing, not by whether sound is coming out that instant:
while a passage is being rendered for somebody who pressed Play, and in the moment the player
takes to open a file, a second press is still a Stop.

**Turning a dial while listening renders the passage again**, a third of a second after the hand
is still, and carries on from the same word. With nobody listening nothing is rendered: a render
is a task — it is on the Tasks tab like everything slow, with a Stop button — and one per turn of
a dial would push the tasks that matter off the list. The page says the passage is out of date,
and Play brings it up to date.

What the preview cannot tell you is the level the whole episode will end at. Loudness
normalisation measures what it is given, so the passage lands on the target *for those thirty
seconds*; the episode lands on it for the episode. A passage from the quiet half of an interview
previews louder than it will be published.

### The instruments

All of them are drawn from measurements made once, when the passage is rendered — thirty
readings a second of level and spectrum, ten of loudness — and then looked up at the place the
player has reached. Nothing is analysed while it plays, so the meters cost a table lookup a
frame, and the clock that redraws them runs only while the page is on screen.

| Instrument | Shows |
|---|---|
| Spectrum | 76 bands from 20 Hz to 20 kHz, spaced by ratio; the recording in grey behind, the result over it. At rest, the average of the passage |
| IN and OUT | per channel: the level averaged over 300 ms, as a needle would, with the peak held above it |
| GR | what the compressor alone is taking off, measured either side of it, make-up gain left out |
| LUFS | momentary loudness (400 ms), against a mark at the target |
| The wave | the passage as recorded and as filtered, where the player is in it, and the part being kept to |
| The compressor's curve | level in against level out, drawn from the threshold and ratio as they are turned, with a dot at the level going in |
| The figures | before and after, for the passage: integrated loudness, true peak, noise floor |

The figures are coloured by whether they are what was asked for: loudness within one LU of the
target, true peak at or under the ceiling. A true peak above full scale is drawn as an error,
because it is one.

The true peak is estimated by reading the signal at four times its rate. It is a meter's
estimate, good to about a tenth of a decibel, and it is for reading — the limiter that enforces
the ceiling is pedalboard's and does its own.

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

| Filter | What it is | Default | On the page |
|---|---|---|---|
| Reduce noise | Two high-pass stages, then spectral subtraction, then a gate | 80 Hz, 12 dB/octave; 14 dB down; gate at the measured floor + 12 dB, 4:1 | strength, 0 to 30 dB; low cut, 20 to 200 Hz |
| Compress | A compressor, gentle by the standards of music | −18 dBFS, 3:1, attack 5 ms, release 100 ms, no make-up | threshold, ratio, attack, release, make-up |
| Normalise peak | Scale so the peak sits below the ceiling | −1 dBFS | ceiling |
| Normalise loudness | Measured gain, then a brickwall limiter, measured again until it lands | −16 LUFS, ceiling −1 dBFS | target, ceiling |

### Compressing

**The timing is for speech.** An attack of 5 ms is fast enough to catch the front of a hard
consonant and slow enough to leave it sounding like one; a release of 100 ms lets the level
recover between words without pumping on every syllable. Sources disagree about the attack —
anything from 1 to 25 ms is recommended somewhere — which is why it is a dial and why two of the
presets move it.

**Make-up gain ends in a limiter.** Gain after a compressor is how a podcast gets clipped, so
whenever the dial is above zero the gain is followed by the same brickwall limiter the loudness
pass uses, at the same ceiling. At zero there is no limiter and the compressor is only a
compressor. With loudness normalisation on, make-up gain changes how hard the voice is squeezed
and not how loud the episode ends: the level is set afterwards, by measurement.

### Reducing noise

**A gate alone only works between words.** It is one number for the whole spectrum, so while
somebody is talking it passes the hiss under their voice along with the voice. That is the bulk
of what a listener hears as a noisy recording, and no threshold anywhere can reach it.

So the middle stage is **spectral**: the recording is cut into 43 ms windows, a level is measured
for every frequency, and the bins that hold nothing louder than that are turned down by 14 dB.
It is Podlibre's own, in numpy, because the project has no SciPy and nothing else is needed:
an FFT, a comparison and an overlap-add.

**The background is measured bin by bin, from the quiet fifth of each frequency's own history.**
Picking the quietest *frames* instead needs the recording to have silences in it — and a
recording with none had its voice measured as the noise and then subtracted from itself. Speech
moves about the spectrum syllable by syllable, so even where the talking never stops, any one
frequency holds nothing but the room most of the time.

The line is drawn at **about twice the average noise**, not at it: noise is noisy, and a line at
the average leaves the louder half behind, which chirps. The mask is smoothed across frequency
and across time before it is applied, for the same reason — an unsmoothed mask turns a bin on
and off between neighbouring frames and that flicker is the "musical noise" that gives spectral
subtraction its bad name.

**Nothing is removed, only turned down.** A bin the measurement misjudges is quietened by 14 dB
and no more, so the worst case is a sound that got quieter, never one that was invented. The
limit of the method is the other side of the same coin: a sound at one frequency for the whole
recording is indistinguishable from a fan, and is treated as one. That is right for hum, and it
is why this is a filter for speech.

**The windows are padded by one window at each end.** A Hann window is zero at its own edges, so
without the padding the first and last 43 ms of a file come back as rubbish — the part of a file
a listener hears first.

**The gate's threshold is measured, not fixed.** At a constant −40 dBFS it did nothing whatever
to a recording with a fan in it: the hiss sat above the threshold and the gate stood open from
the first word to the last, which is exactly the recording somebody opens this step for. It is
set from this recording's own floor, twelve decibels above it and never higher than −40 dBFS,
and it is measured *before* the spectral stage: a threshold set against what the subtraction
leaves sits in the middle of that residue, and the gate then opens and closes on the noise's own
fluctuations, which is the pumping a listener hears as "over-processed".

**A gate measures level, not RMS.** Broadband hiss peaks about 13 dB above its RMS, so a threshold
set at the noise floor's RMS never engages at all — which looks exactly like a filter that works
and does nothing.

On an eight-second recording of speech with a −45 dBFS floor — a laptop fan an arm's length from
the microphone — the three stages together take the gaps down 30 dB, the hiss under the voice
down 10 dB, and leave the speech within 2 dB of where it was. The gate alone managed nothing
measurable on the same recording.

**One high-pass stage is 6 dB per octave**, which leaves a 30 Hz rumble only 9 dB down. Two stages
give the 12 dB per octave speech wants.

**The limiter takes some of the gain back, so the result is measured again.** A gain worked out
from the recording brings it to the target only if nothing happens afterwards, and the limiter
happens afterwards: a recording with sharp peaks, asked for at −16 LUFS, came out at −17.7. The
gain is now raised by what is missing and tried again, always from the audio as it came in, until
the loudness is within a tenth of a unit. It stops at 6 dB past the first gain: beyond that the
limiter is holding the whole programme down, and an episode left a little short, where the page
shows it, is better than one that pumps. A recording with room above it is not measured twice;
one that needs the tries costs about half a minute more per hour of audio for each.

**The limiter after the gain is a brickwall limiter, not a "limiter".** pedalboard's `Limiter` is
loudness-maximising and adds makeup gain: putting it after a measured gain overshot the target by
4.75 dB, undoing the whole point of measuring. `BrickwallLimiter` only prevents clipping, and does
it on true peak, which is what the −1 dBFS ceiling is for — a file peaking at exactly 0 comes out
of an MP3 encoder clipped.

## What it declares, and what it writes

| Field | |
|---|---|
| `loudness_lufs` | what the meter read, written after every run that changed the audio |

It is shared, so an exporter can check an episode is at the level a host wants without knowing
this plugin exists. See [the data model](data-model.md).

`audio_file`, which the step requires, belongs to whatever imports audio — the plugin that
*sets* a field is the one that should define it. The bundled **Local audio** plugin does both:
it copies a recording into the episode's folder, registers it as a clip, and writes the field,
which is what turns the step from *waiting* into *ready*. With no such plugin switched on, the
field does not exist and the step reads *not ready*, which is the truth.

It plays back what it imported, too — in **Podlibre's own player, down in the drawer**, which it
asks for with `self.listen()`. A page that lists a recording and will not let you hear it asks
the user to open a file manager to find out whether the right file arrived, and every step after
it is about audio nobody has listened to. The clips go over in the order the page lists them,
read at the moment the button is pressed, so what plays is what the episode has now.

It used to do the playing itself: PortAudio, a block at a time, on a worker thread, with a Stop
button and a task of its own. All of that is what the drawer already is, and two players in one
window is two recordings at once.

## How the plugin is laid out

| Module | Holds | Imports |
|---|---|---|
| `filters.py`, `loudness.py` | the processing and the BS.1770 meter | numpy, pedalboard |
| `chain.py` | which filters there are, their dials and defaults, and running them in order | nothing, until it runs |
| `presets.py` | the presets, as differences from the defaults | `chain` |
| `metering.py` | levels, spectrum, momentary loudness, true peak, gain reduction | numpy |
| `preview.py` | rendering a passage to two scratch files, measured | the above |
| `dials.py`, `scopes.py` | the painted controls and instruments | PySide6 |
| `audio_filters_plugin.py` | the page, the settings, the step | all of them |

One table in `chain.py` is read by the page, the step and the preview, so a dial cannot be drawn
that the step does not take, and the preview cannot run a chain the step does not.

Nothing here imports numpy until audio is actually processed: the Plugins screen describes a
plugin by importing it, and that must not cost a second and a hundred megabytes.

The controls take their colours from the theme at the moment they paint, through
`Plugin.colour(token)` — a stylesheet reaches what Qt draws and cannot reach a dial drawn with a
painter — so a change of theme reaches a page already on screen.

## Testing it

The processing and the measurement are in modules that import nothing from Podlibre, so both are
tested against signals whose answer is known — the EBU's tones for the meter, and for the filters
a signal built so that the thing being tested is the thing that changes. The instruments are
tested the same way (`tests/test_metering.py`): a full-scale sine peaks at zero and sits three
decibels under it, a tone lands in the band its frequency is in, a sound turned down by six
reads minus six.

That matters more here than elsewhere. Audio is the easiest thing to test badly: run the filter,
see no exception, call it working. A filter that quietly does nothing passes that and fails every
test in `tests/test_filters.py`.
