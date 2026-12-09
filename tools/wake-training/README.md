# Wake word training pipeline

How the custom "Hey Muse" detector in `voice-input.py`
(`CustomWakeWordDetector`, used when `WAKE_DETECTOR=custom` or `both`)
was built. Trained **only on synthetic Japanese TTS samples** - no
recordings of the user. Developed on the speaker PC under
`~/wake-custom/` in a dedicated venv (`openwakeword`, `scikit-learn`,
`torch` CPU, `soundfile`); the runtime detector itself needs only
`numpy` + `onnxruntime`, both already in the wake-word venv.

## Why

The SDK wake word model was trained on synthetic English voices and
under-fires on the user's Japanese mora-timed pronunciation of
"Hey Muse" (measured: 1 fire in a 60 s many-attempt recording).

## Pipeline

1. `render_tts.py`, `render_tts2.py` - render Open JTalk samples:
   positives are 「ヘイミューズ」 and variants across 5 voices
   (nitech male + tohoku-f01 female neutral/happy/sad/angry) x pitch
   (-fm -6..+6) x speed (-r 0.8..1.35) = 835 clips; negatives are 89
   ordinary sentences plus 19 hard confusables (エイミューズ,
   ヘイミュージ, ヘイ、ミスター, ヘイミュージック, ...) = 3,004 clips.
   Note: render at the native 48 kHz - open_jtalk's `-s` flag does
   NOT resample, it only relabels.
2. `make16.py` - FFT-resample to 16 kHz and energy-trim silence.
3. `build_dataset.py` - turn each render into augmented 2.56 s clips
   (tempo jitter 0.85-1.18, random EQ/band shaping, reverb, noise beds
   at SNR inf..2 dB, clipping) and extract openWakeWord embedding
   windows (16 x 96). A window is positive when it ends within
   [phrase_end, phrase_end + 0.40 s]. Group split by raw render.
   Result: 71,283 windows (22,895 positive / 48,388 negative).
4. `train_cnn.py` - stage 1: temporal CNN (Conv1d 96->96 k5, 96->96 k3,
   global max-pool, linear) on the embedding sequence; best checkpoint
   by validation recall at FPR <= 0.02%. Exports `wake_head.npz`.
   (Plain logistic regression / MLP heads in `train.py` were tried
   first and were far worse.)
5. `train_verifier.py` - stage 2: logistic regression trained only on
   positives vs. hard negatives. Exports `wake_verifier.npz`.
6. Deployment thresholds (chosen on the validation gate below, center
   of the passing plateau): CNN 0.67, verifier 0.50, stored in the
   .npz files.

## Runtime rule

Over the last 3 classification steps (~80 ms apart): the CNN scores
>= 0.67 in at least 2 steps AND the verifier scores >= 0.50 in at
least 1. `wake_detector.py` is the standalone reference implementation;
the same class is embedded in `voice-input.py`.

## Validation (user's real recordings, vs SDK at high sensitivity)

| file | SDK | custom |
|---|---|---|
| wake-analyze.wav (30 s, external mic, ~5 attempts in first 15 s) | 3 fires [4.9, 11.3, 14.7] | **4 fires [5.3, 7.9, 11.3, 14.6]**, 0 in 15-30 s |
| wake-test.wav (60 s, internal mic, many attempts) | 1 fire | **4 fires [6.3, 10.5, 20.8, 56.9]** |
| 60 s generated noise | 0 | 0 |
| 60 s synthesized non-phrase speech (heavy in confusables) | 1 false fire | **0** |

`evaluate.py` reproduces this table (it regenerates the noise/speech
test files deterministically); `eval_cascade.py` was the development
harness for the two-stage rule. Detector cost: ~5-8 ms per 100 ms
chunk on the speaker PC.
