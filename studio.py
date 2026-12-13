"""Record -> convert -> render. Usage: ./make.sh part1   (redo lines: ./make.sh part1 --redo 02 05)"""
import argparse, os, subprocess, sys, tempfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def read_episode(name):
    rows = (ROOT / "episodes" / f"{name}.txt").read_text(encoding="utf-8").splitlines()
    return [r.split("|") for r in rows if r.strip()]

def record(path, line, note):
    import numpy as np, sounddevice as sd, soundfile as sf
    sr = 44100
    while True:
        print(f"\n[{path.stem}]  {line}\n  Acting: {note}")
        input("  Press Enter to START... ")
        chunks = []
        with sd.InputStream(samplerate=sr, channels=1, callback=lambda d, *_: chunks.append(d.copy())):
            input("  Recording. Press Enter to STOP... ")
        if not chunks:
            continue
        audio = np.concatenate(chunks)
        if np.abs(audio).max() < 0.02:
            print("  Nothing heard. Allow Terminal under System Settings > Privacy & Security > Microphone.")
            continue
        sd.play(audio, sr); sd.wait()
        if input("  Enter = keep, r = retake: ").strip().lower() != "r":
            sf.write(path, audio, sr)
            return

def convert(src, voice, dest):
    vc = ROOT / "seed-vc"
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([str(vc / ".venv/bin/python"), "inference.py", "--source", str(src), "--target", str(voice),
            "--output", tmp, "--diffusion-steps", "30", "--length-adjust", "1.0",
            "--inference-cfg-rate", "0.7", "--f0-condition", "False", "--fp16", "False"],
            cwd=vc, check=True, env={**os.environ, "PYTORCH_ENABLE_MPS_FALLBACK": "1"})
        made = list(Path(tmp).glob("*.wav"))
        if not made:
            sys.exit(f"Seed-VC made no file for {src.name}")
        shutil.move(made[0], dest)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("episode")
    ap.add_argument("--redo", nargs="*", default=[], help="line numbers to record again")
    args = ap.parse_args()
    lines = read_episode(args.episode)
    raw = ROOT / "raw" / args.episode
    done = ROOT / "converted" / args.episode
    raw.mkdir(parents=True, exist_ok=True); done.mkdir(parents=True, exist_ok=True)

    for lid, line, note in lines:
        if not (raw / f"{lid}.wav").exists() or lid.split("_")[0] in args.redo:
            record(raw / f"{lid}.wav", line, note)

    for lid, _, _ in lines:
        src, dest = raw / f"{lid}.wav", done / f"{lid}.wav"
        voice = ROOT / "voices" / f"{lid.split('_', 1)[1]}.wav"
        if not voice.exists():
            sys.exit(f"Missing voice: {voice}")
        newest = max(src.stat().st_mtime, voice.stat().st_mtime)
        if not dest.exists() or dest.stat().st_mtime < newest:
            print("Converting", lid)
            convert(src, voice, dest)

    (ROOT / "videos").mkdir(exist_ok=True)
    out = ROOT / "videos" / f"{args.episode}.mp4"
    subprocess.run([sys.executable, str(ROOT / "renderers" / f"{args.episode}.py"), str(done), str(out)], check=True)
    print("Video saved:", out)
    if sys.platform == "darwin":
        subprocess.run(["open", str(out)])

if __name__ == "__main__":
    main()
