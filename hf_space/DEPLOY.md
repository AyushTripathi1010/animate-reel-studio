# Deploy to Hugging Face Space

This directory is the Space. The GitHub repo and the Space repo are two
different git remotes — the Space repo only contains what's in `hf_space/`
plus the synced assets.

## One-time setup

1. Create a new Space at <https://huggingface.co/new-space>
   - **SDK:** Streamlit
   - **Hardware:** CPU basic (free) — plenty for a read-only browser
   - **Space name:** e.g. `animate-reel-studio`

2. From the Space page, copy its git URL (looks like
   `https://huggingface.co/spaces/<user>/animate-reel-studio`).

3. Make sure `huggingface-cli` is set up with a write token:
   ```bash
   pip install huggingface_hub
   huggingface-cli login
   ```

## Run locally first (optional but recommended)

```bash
cd hf_space
pip install -r requirements.txt
streamlit run app.py
```

The app reads straight from `../characters/`, `../pack_kit/`, `../samples/`
when assets aren't synced locally — so this works with no extra copying.

## Push to the Space

From the repo root:

```bash
# 1. Pull the assets the Space needs into hf_space/assets/
cd hf_space
./sync_assets.sh

# 2. Init a separate git repo just for the Space contents
git init
git remote add space https://huggingface.co/spaces/<your-user>/animate-reel-studio
git branch -M main

# 3. Commit everything (assets/ is gitignored at GitHub-repo level,
#    but the .gitignore in this dir is separate from the outer one —
#    assets/ WILL be committed to the Space repo on this push).
git add -A
git commit -m "Initial Space scaffold"
git push -u space main
```

The Space will build and start in a few minutes. Watch the logs tab on the
Space page.

## Updating

After changing `app.py` or syncing fresh assets:

```bash
cd hf_space
./sync_assets.sh         # if character/sample data changed
git add -A
git commit -m "Update"
git push space main
```

## What this Space does NOT do

- No video rendering — the cairo engine and model weights aren't bundled.
- No voice conversion — seed-vc is 10 GB, way beyond a free Space.
- No user uploads — read-only showcase of the permanent cast and sample scripts.

Those belong in the full local pipeline. See the main README at the repo root.
