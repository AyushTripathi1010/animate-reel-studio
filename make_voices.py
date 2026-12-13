"""Creates the permanent character voices. Change a voice below and run again if you dislike it."""
from pathlib import Path
import numpy as np, soundfile as sf
from mlx_audio.tts.utils import load_model

VOICES = {"bunty": "Hindi (Male)", "pappu": "Bhojpuri (Male)",
          "sir": "Maithili (Male)", "principal": "Marathi (Male)"}
TEXT = "अरे भाई, कल क्लास में क्या हुआ पता है? मैं तो बस चुपचाप बैठा था, और अचानक सर ने मेरा नाम ले लिया!"

out = Path(__file__).parent / "voices"
out.mkdir(exist_ok=True)
model = load_model("mlx-community/svara-tts-v1")
for name, voice in VOICES.items():
    parts = [np.asarray(r.audio) for r in model.generate(text=TEXT, voice=voice, temperature=0.75, top_p=0.9, top_k=40,
                                                          repetition_penalty=1.1, max_tokens=1200)]
    sf.write(out / f"{name}.wav", np.concatenate(parts), model.sample_rate)
    print("saved", name)
