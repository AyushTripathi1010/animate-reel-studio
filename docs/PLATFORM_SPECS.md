# Output specs: Instagram Reels + YouTube Shorts

One master file works for both platforms. Checked 2026-12-14 (mostly third-party guides; neither platform publishes exact safe-zone pixels).

| Setting | Value |
|---|---|
| Resolution | 1080 x 1920, 9:16 (YouTube Shorts max is 1080p; larger gives no benefit) |
| Frame rate | 30 fps default; 60 fps optional per episode (doubles render time) |
| Video codec | H.264 High profile, yuv420p, BT.709 tags, CRF 18 with maxrate ~12 Mbps, `-movflags +faststart` |
| Audio | AAC-LC, 48 kHz, stereo, 256 kbps; integrated loudness about -14 LUFS, true peak <= -1.5 dBTP |
| Length | Keep 15-60 s per part (both allow up to 3 min; Instagram up to 20 min, but long reels reach new viewers less) |

## Safe zone (union of both platforms, 1080 x 1920 px)

Keep faces, key action, inserts and any on-screen text inside this box:

| Edge | Margin | Pixels |
|---|---|---|
| Top | 14% | 0-269 px unsafe (status bar, top UI) |
| Bottom | 35% | 1248-1920 px unsafe (Instagram caption + username; YouTube title, channel, sound) |
| Left | 6% | 0-65 px unsafe |
| Right | 12% | 950-1080 px unsafe (like / comment / share / remix buttons) |

Safe box: x 65-950, y 269-1248. This is stricter than the video-direction skill's 12-75% height rule, so it satisfies both. Backgrounds, feet, floors and the foreground layer may extend into unsafe areas; faces and story-critical objects may not.

The renderer's direction checker should verify that every face and insert bounding box stays inside the safe box.

Sources: aragon.ai/blog/instagram-reel-size, presly.ai/blog/instagram-reels-dimensions-2026, deliveredsocial.com/instagram-reels-size, hopperhq.com/blog/youtube-shorts-dimensions, socialkit.tools/guides/youtube-shorts-size-guide.html, compresto.app/blog/youtube-shorts-size.
