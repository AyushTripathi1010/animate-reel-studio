"""Output format of a render: frame size, frame rate, drawing scale and the ffmpeg encoder settings.

Drawing always happens in the 720x1280 design space (engine.W, engine.H). The output surface may be larger; the
cairo context is scaled by `scale` so the art is drawn sharp at the output size, not upscaled.

    spec = output_spec(episode)          # OutputSpec
    is_v2(episode) -> bool

Format 1 (legacy, Part 1 and the samples): 720x1280, 24 fps and the earlier encoder settings, byte for byte.
Format 2 (`format: 2` or `renderer: v2`): docs/PLATFORM_SPECS.md - 1080x1920, 30 fps by default (24/30/60 per
episode), H.264 High yuv420p BT.709 CRF 18 capped at ~12 Mbps, +faststart, AAC-LC 48 kHz stereo 256 kbps.
A format-1 episode may still ask for `fps:` or `resolution:` explicitly; then only those values change.
"""
from dataclasses import dataclass, field

from . import W, H, FPS

FPS_ALLOWED = (24, 30, 60)
RESOLUTIONS = {"720x1280": (720, 1280), "1080x1920": (1080, 1920)}
RENDERERS = ("legacy", "v2")
FORMATS = (1, 2)
V2_SIZE, V2_FPS = (1080, 1920), 30

LEGACY_VIDEO = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
LEGACY_AUDIO = ["-c:a", "aac", "-b:a", "160k"]


def v2_video_args(fps):
    # The raw BGRA frames are converted with the BT.709 matrix (swscale defaults to BT.601) and tagged BT.709,
    # so colours match on phones. Keyframe every 2 s.
    return ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                   "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
            "-c:v", "libx264", "-profile:v", "high", "-preset", "veryfast", "-crf", "18",
            "-maxrate", "12M", "-bufsize", "24M", "-g", str(int(fps) * 2), "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]


V2_AUDIO = ["-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2"]


@dataclass
class OutputSpec:
    width: int = W
    height: int = H
    fps: int = FPS
    v2: bool = False
    video_args: list = field(default_factory=lambda: list(LEGACY_VIDEO))
    audio_args: list = field(default_factory=lambda: list(LEGACY_AUDIO))

    @property
    def scale(self):
        """Design units -> output pixels."""
        return self.width / W

    @property
    def size(self):
        return f"{self.width}x{self.height}"

    def as_dict(self):
        return {"width": self.width, "height": self.height, "fps": self.fps, "v2": self.v2,
                "video_args": list(self.video_args), "audio_args": list(self.audio_args)}

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


def episode_format(ep):
    try:
        return int(ep.get("format", 1) or 1)
    except (TypeError, ValueError):
        return 1


def is_v2(ep):
    return isinstance(ep, dict) and (episode_format(ep) >= 2 or str(ep.get("renderer", "")).lower() == "v2")


def parse_resolution(r):
    if isinstance(r, str) and r in RESOLUTIONS:
        return RESOLUTIONS[r]
    if isinstance(r, (list, tuple)) and len(r) == 2 and tuple(int(x) for x in r) in RESOLUTIONS.values():
        return int(r[0]), int(r[1])
    raise ValueError(f"resolution must be one of {', '.join(RESOLUTIONS)}")


def output_spec(ep, fps=None, resolution=None):
    """OutputSpec for an episode dict (raw or normalised). fps/resolution arguments override the episode."""
    ep = ep if isinstance(ep, dict) else {}
    v2 = is_v2(ep)
    f = fps if fps is not None else ep.get("fps")
    r = resolution if resolution is not None else ep.get("resolution")
    if v2:
        w, h = parse_resolution(r) if r is not None else V2_SIZE
        f = int(f) if f is not None else V2_FPS
        if f not in FPS_ALLOWED:
            raise ValueError(f"fps must be one of {FPS_ALLOWED}")
        return OutputSpec(w, h, f, True, v2_video_args(f), list(V2_AUDIO))
    w, h = parse_resolution(r) if r is not None else (W, H)
    f = int(f) if f is not None else FPS
    if f not in FPS_ALLOWED:
        raise ValueError(f"fps must be one of {FPS_ALLOWED}")
    return OutputSpec(w, h, f, False, list(LEGACY_VIDEO), list(LEGACY_AUDIO))


def validate(ep):
    """-> list of error strings for the output keys of an episode."""
    errs = []
    if "format" in ep and ep["format"] not in FORMATS:
        errs.append(f"episode: format must be 1 or 2 (got {ep['format']!r})")
    if "renderer" in ep and ep["renderer"] not in RENDERERS:
        errs.append(f"episode: renderer must be one of {', '.join(RENDERERS)}")
    if "fps" in ep and (isinstance(ep["fps"], bool) or ep["fps"] not in FPS_ALLOWED):
        errs.append(f"episode: fps must be one of {', '.join(map(str, FPS_ALLOWED))}")
    if "resolution" in ep:
        try:
            parse_resolution(ep["resolution"])
        except (ValueError, TypeError):
            errs.append(f"episode: resolution must be one of {', '.join(RESOLUTIONS)}")
    return errs
