# Custom wake word model files

`install.sh` copies this directory to
`~/.local/share/muse-speaker/wake-model/`, where `voice-input.py`'s
`CustomWakeWordDetector` loads it (when `WAKE_DETECTOR=custom` or
`both`). Expected files:

| file | what |
|---|---|
| `melspectrogram.onnx` | openWakeWord frontend (mel spectrogram) |
| `embedding_model.onnx` | openWakeWord frontend (speech embeddings) |
| `wake_head.npz` | stage-1 CNN head + scaler + threshold (0.67) |
| `wake_verifier.npz` | stage-2 logistic verifier + threshold (0.50) |

The two ONNX files come from the openWakeWord project. The two .npz
heads were trained on synthetic Japanese TTS samples only - see
`tools/wake-training/` for the full pipeline and validation results.

The trained .npz files were generated on the speaker PC
(`~/wake-custom/model/`) and are installed on it; they are not
distributed with this repo yet. Until they are placed here, a fresh
install simply logs that the custom detector is unavailable and
falls back to the SDK detector - the speaker keeps working.
