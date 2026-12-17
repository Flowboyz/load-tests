# media_generator.py — Synthetic Audio/Video Track Generators for WebRTC (Option C: Rich Built-in Visuals + Custom media_assets/ Support)

import asyncio
import fractions
import glob
import math
import os
import time
import av
import numpy as np
from aiortc import MediaStreamTrack
from av import AudioFrame, VideoFrame

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# Tuned framerates for crisp visible quality and low CPU overhead
CAMERA_PROFILES = {
    "low": {"width": 320, "height": 240, "fps": 12},
    "medium": {"width": 640, "height": 480, "fps": 15},
    "high": {"width": 1280, "height": 720, "fps": 15},
    "full": {"width": 1920, "height": 1080, "fps": 15},
}

SCREEN_PROFILES = {
    "low": {"width": 640, "height": 480, "fps": 10},
    "medium": {"width": 1280, "height": 720, "fps": 10},
    "high": {"width": 1280, "height": 720, "fps": 10},
    "full": {"width": 1920, "height": 1080, "fps": 10},
}

CAMERA_PALETTES = [
    ((18, 38, 84), (37, 99, 235), (56, 189, 248)),     # Ocean Blue
    ((22, 62, 55), (16, 185, 129), (110, 231, 183)),   # Emerald Teal
    ((62, 26, 84), (147, 51, 234), (216, 180, 254)),   # Violet Studio
    ((82, 34, 24), (234, 88, 12), (253, 186, 116)),    # Warm Amber
    ((24, 52, 74), (14, 165, 233), (125, 211, 252)),   # Sky Slate
]

PRESENTATION_SLIDES = [
    {
        "title": "Konn3ct Platform Architecture",
        "subtitle": "Real-Time SFU Media & Signaling Pipeline",
        "bullets": [
            "Mediasoup WebRTC SFU with VP8 / H.264 simulcast",
            "Redis-backed room presence & horizontal pod routing",
            "Authoritative waiting room & role-based moderation",
            "Automated cloud recording & AI meeting insights",
        ],
    },
    {
        "title": "Live Load & Telemetry Verification",
        "subtitle": "Active Media Streams & End-to-End Health",
        "bullets": [
            "Bi-directional DTLS/SRTP encryption handshake OK",
            "Dynamic bitrate adaptation & keyframe recovery (PLI)",
            "Concurrent reaction & chat propagation monitoring",
            "Tiered viewer / publisher scaling for large rooms",
        ],
    },
    {
        "title": "Launch Readiness Checklist",
        "subtitle": "Production Staging Verification Sweep",
        "bullets": [
            "[PASS] Prejoin & Join JWT session authentication",
            "[PASS] Camera & Screen Share WebRTC publication",
            "[PASS] Real-time reactions with sender name badge",
            "[PASS] Cross-browser mobile & desktop tile layout",
        ],
    },
]

_FONT_CACHE = {}
_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".avi"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _load_font(size, bold=False):
    if not HAS_PIL:
        return None
    key = (int(size), bool(bold))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:\\Windows\\Fonts\\segoeuib.ttf",
            "C:\\Windows\\Fonts\\arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:\\Windows\\Fonts\\segoeui.ttf",
            "C:\\Windows\\Fonts\\arial.ttf",
        ]
    )
    font = None
    for path in candidates:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, int(size))
                break
            except Exception:
                pass
    if font is None:
        try:
            font = ImageFont.load_default(size=int(size))
        except TypeError:
            font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _find_custom_asset(bot_id, is_screen):
    """Finds an optional custom video or image in media_assets/ for Option C."""
    assets_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media_assets")
    if not os.path.isdir(assets_dir):
        return None

    prefix = "screen" if is_screen else "camera"
    valid_exts = _VIDEO_EXTS | _IMAGE_EXTS
    # Check exact bot_id match first (e.g., screen_2.mp4 / camera_1.png)
    for ext in valid_exts:
        exact = os.path.join(assets_dir, f"{prefix}_{bot_id}{ext}")
        if os.path.isfile(exact):
            return exact
    # Check default file (e.g., screen.mp4 / camera.mp4 / screen.png / camera.jpg)
    for ext in valid_exts:
        default_p = os.path.join(assets_dir, f"{prefix}{ext}")
        if os.path.isfile(default_p):
            return default_p
    # Otherwise match any prefixed file round-robin by bot_id
    matches = sorted(
        p for p in glob.glob(os.path.join(assets_dir, f"{prefix}*"))
        if os.path.splitext(p)[1].lower() in valid_exts
    )
    if matches:
        return matches[(bot_id - 1) % len(matches)]
    return None


def _fit_image_to_frame(pil_img, width, height):
    """Resizes and letterboxes a PIL image cleanly into an RGB canvas of (width, height)."""
    src = pil_img.convert("RGB")
    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (width, height), (15, 23, 42))
    scale = min(width / sw, height / sh)
    nw, nh = max(1, int(sw * scale)), max(1, int(sh * scale))
    resized = src.resize((nw, nh), Image.Resampling.BILINEAR if hasattr(Image, "Resampling") else Image.BILINEAR)
    canvas = Image.new("RGB", (width, height), (12, 17, 28))
    canvas.paste(resized, ((width - nw) // 2, (height - nh) // 2))
    return canvas


class SyntheticVideoTrack(MediaStreamTrack):
    kind = "video"

    def __init__(self, bot_id, bot_name, quality="medium", is_screen=False):
        super().__init__()
        self.bot_id = bot_id
        self.bot_name = bot_name
        self.is_screen = is_screen
        self.enabled = True

        profiles = SCREEN_PROFILES if is_screen else CAMERA_PROFILES
        profile = profiles.get(quality, profiles["medium"])
        self.width = profile["width"]
        self.height = profile["height"]
        self.fps = profile["fps"]

        self.frame_count = 0
        self.time_base = fractions.Fraction(1, 90000)
        self.start_time = None

        # Precompute gradient backdrop for fast per-frame rendering
        self._palette = CAMERA_PALETTES[(bot_id - 1) % len(CAMERA_PALETTES)]
        self._bg_template = self._build_bg_template()

        # Optional custom asset state (Option C)
        self.asset_path = _find_custom_asset(bot_id, is_screen)
        self._static_asset_img = None
        self._video_container = None
        self._video_frame_iter = None
        self._init_custom_asset()

    def _init_custom_asset(self):
        if not self.asset_path:
            return
        ext = os.path.splitext(self.asset_path)[1].lower()
        if ext in _IMAGE_EXTS and HAS_PIL:
            try:
                with Image.open(self.asset_path) as im:
                    self._static_asset_img = _fit_image_to_frame(im, self.width, self.height)
            except Exception:
                self._static_asset_img = None
        elif ext in _VIDEO_EXTS:
            self._open_video_container()

    def _open_video_container(self):
        try:
            if self._video_container:
                self._video_container.close()
            self._video_container = av.open(self.asset_path)
            self._video_frame_iter = self._video_container.decode(video=0)
        except Exception:
            self._video_container = None
            self._video_frame_iter = None

    def _next_custom_frame_array(self):
        if self._static_asset_img is not None:
            return np.array(self._static_asset_img)
        if self._video_frame_iter is not None:
            for attempt in range(2):
                try:
                    decoded = next(self._video_frame_iter)
                    rgb_frame = decoded.reformat(width=self.width, height=self.height, format="rgb24")
                    return rgb_frame.to_ndarray()
                except StopIteration:
                    self._open_video_container()
                except Exception:
                    if attempt == 0:
                        self._open_video_container()
                    else:
                        break
        return None

    def _build_bg_template(self):
        h, w = self.height, self.width
        y_grad = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        if self.is_screen:
            # Clean slate dark presentation canvas
            top = np.array([15, 23, 42], dtype=np.float32)
            bot = np.array([24, 35, 58], dtype=np.float32)
        else:
            dark, accent, _ = self._palette
            top = np.array(dark, dtype=np.float32)
            bot = np.array([min(255, dark[0] + accent[0] // 4), min(255, dark[1] + accent[1] // 4), min(255, dark[2] + accent[2] // 4)], dtype=np.float32)
        bg = (1.0 - y_grad[:, :, None]) * top + y_grad[:, :, None] * bot
        return np.broadcast_to(bg, (h, w, 3)).astype(np.uint8).copy()

    def _draw_camera_pil(self, img_arr, now, ts_str):
        w, h = self.width, self.height
        _, accent, light = self._palette
        pil_img = Image.fromarray(img_arr)
        draw = ImageDraw.Draw(pil_img)

        f_badge = _load_font(max(13, int(h * 0.032)), bold=True)
        f_name = _load_font(max(20, int(h * 0.052)), bold=True)
        f_sub = _load_font(max(13, int(h * 0.030)), bold=False)
        f_init = _load_font(max(32, int(h * 0.11)), bold=True)

        # Subtle decorative studio bokeh rings
        pulse = (math.sin(now * 2.4 + self.bot_id) + 1.0) * 0.5
        cx = w // 2 + int(math.sin(now * 1.1 + self.bot_id) * w * 0.015)
        cy = int(h * 0.44) + int(math.cos(now * 1.6 + self.bot_id) * h * 0.012)
        r_outer = int(min(w, h) * (0.23 + 0.02 * pulse))
        r_inner = int(min(w, h) * 0.18)

        draw.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], outline=light, width=3)
        draw.ellipse([cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner], fill=accent)

        # Head & shoulders stylized presenter silhouette + initials
        head_r = max(14, int(r_inner * 0.34))
        draw.ellipse([cx - head_r, cy - int(r_inner * 0.48), cx + head_r, cy - int(r_inner * 0.48) + head_r * 2], fill=(241, 245, 249))
        sh_w, sh_h = int(r_inner * 0.86), int(r_inner * 0.55)
        draw.pieslice([cx - sh_w, cy + int(r_inner * 0.06), cx + sh_w, cy + int(r_inner * 0.06) + sh_h * 2], start=180, end=360, fill=(241, 245, 249))

        initials = "".join(p[0] for p in self.bot_name.split()[:2] if p).upper() or f"B{self.bot_id}"
        draw.text((16, h - 18), "", fill=(255, 255, 255))
        draw.text((w - 82, 16), ts_str[:8], font=f_badge, fill=(226, 232, 240))

        # Top-left live camera badge
        draw.rounded_rectangle([14, 12, min(w - 100, 235), 40], radius=10, fill=(10, 15, 28))
        dot_color = (34, 197, 94) if (int(now * 2) % 2 == 0) else (22, 163, 74)
        draw.ellipse([24, 21, 34, 31], fill=dot_color)
        draw.text((42, 17), f"LIVE CAM  #{self.bot_id}", font=f_badge, fill=(248, 250, 252))

        # Bottom name plate + animated voice/activity bars
        plate_y1 = int(h * 0.72)
        plate_y2 = h - 14
        draw.rounded_rectangle([18, plate_y1, w - 18, plate_y2], radius=12, fill=(12, 18, 32))
        draw.text((34, plate_y1 + 10), f"{self.bot_name} ({initials})", font=f_name, fill=(255, 255, 255))
        draw.text((34, plate_y1 + int((plate_y2 - plate_y1) * 0.52)), f"Konn3ct Video Feed  |  {w}x{h} @ {self.fps}fps", font=f_sub, fill=(148, 163, 184))

        # Animated activity equalizer bars on bottom right
        bar_base_x = w - 120
        bar_base_y = plate_y2 - 14
        for idx in range(7):
            amp = 0.25 + 0.75 * abs(math.sin(now * 5.0 + idx * 0.7 + self.bot_id))
            bh = int(28 * amp)
            bx = bar_base_x + idx * 12
            draw.rounded_rectangle([bx, bar_base_y - bh, bx + 7, bar_base_y], radius=2, fill=light)

        return np.array(pil_img)

    def _draw_screen_pil(self, img_arr, now, ts_str):
        w, h = self.width, self.height
        pil_img = Image.fromarray(img_arr)
        draw = ImageDraw.Draw(pil_img)

        f_hdr = _load_font(max(16, int(h * 0.028)), bold=True)
        f_title = _load_font(max(24, int(h * 0.044)), bold=True)
        f_sub = _load_font(max(16, int(h * 0.026)), bold=False)
        f_body = _load_font(max(15, int(h * 0.024)), bold=False)
        f_sm = _load_font(max(13, int(h * 0.020)), bold=True)

        # Header bar
        hdr_h = int(h * 0.10)
        draw.rectangle([0, 0, w, hdr_h], fill=(10, 15, 30))
        draw.rectangle([0, hdr_h - 3, w, hdr_h], fill=(37, 99, 235))
        draw.rounded_rectangle([18, 14, 240, hdr_h - 14], radius=8, fill=(22, 163, 74))
        draw.text((32, 22), "SCREEN SHARE ACTIVE", font=f_sm, fill=(255, 255, 255))
        draw.text((260, 20), f"Presenter: {self.bot_name} (Bot #{self.bot_id})", font=f_hdr, fill=(241, 245, 249))
        draw.text((w - 190, 22), f"LIVE {ts_str[:8]}", font=f_hdr, fill=(74, 222, 128))

        slide_idx = int(now // 8) % len(PRESENTATION_SLIDES)
        slide = PRESENTATION_SLIDES[slide_idx]

        # Left panel: Slide Deck
        left_x1, left_y1 = 24, hdr_h + 22
        left_x2, left_y2 = int(w * 0.58), h - 56
        draw.rounded_rectangle([left_x1, left_y1, left_x2, left_y2], radius=14, fill=(30, 41, 59), outline=(51, 65, 85), width=2)
        draw.text((left_x1 + 26, left_y1 + 22), f"SLIDE {slide_idx + 1} / {len(PRESENTATION_SLIDES)}", font=f_sm, fill=(96, 165, 250))
        draw.text((left_x1 + 26, left_y1 + 52), slide["title"], font=f_title, fill=(255, 255, 255))
        draw.text((left_x1 + 26, left_y1 + 98), slide["subtitle"], font=f_sub, fill=(148, 163, 184))
        draw.line([left_x1 + 26, left_y1 + 132, left_x2 - 26, left_y1 + 132], fill=(71, 85, 105), width=2)

        for idx, bullet in enumerate(slide["bullets"]):
            by = left_y1 + 156 + idx * max(44, int(h * 0.075))
            draw.ellipse([left_x1 + 28, by + 6, left_x1 + 40, by + 18], fill=(16, 185, 129))
            draw.text((left_x1 + 52, by), bullet, font=f_body, fill=(226, 232, 240))

        # Right panel: Animated Live Telemetry Graph & Bar Chart
        right_x1, right_y1 = left_x2 + 20, hdr_h + 22
        right_x2, right_y2 = w - 24, h - 56
        draw.rounded_rectangle([right_x1, right_y1, right_x2, right_y2], radius=14, fill=(20, 29, 47), outline=(51, 65, 85), width=2)
        draw.text((right_x1 + 22, right_y1 + 20), "REAL-TIME TELEMETRY FEED", font=f_sm, fill=(56, 189, 248))

        # Animated bar chart
        chart_top = right_y1 + 65
        chart_bot = right_y1 + int((right_y2 - right_y1) * 0.52)
        chart_w = (right_x2 - right_x1) - 44
        n_bars = 8
        bar_gap = 10
        bar_w = max(8, (chart_w - (n_bars - 1) * bar_gap) // n_bars)
        for i in range(n_bars):
            val = 0.25 + 0.70 * abs(math.sin(now * 2.2 + i * 0.55))
            bh = int((chart_bot - chart_top) * val)
            bx = right_x1 + 22 + i * (bar_w + bar_gap)
            color = (37, 99, 235) if i % 2 == 0 else (16, 185, 129)
            draw.rounded_rectangle([bx, chart_bot - bh, bx + bar_w, chart_bot], radius=4, fill=color)

        # Animated sine wave graph in lower half of right panel
        wave_y1 = chart_bot + 30
        wave_y2 = right_y2 - 42
        wave_mid = (wave_y1 + wave_y2) // 2
        wave_amp = max(10, (wave_y2 - wave_y1) // 3)
        draw.rectangle([right_x1 + 20, wave_y1, right_x2 - 20, wave_y2], fill=(15, 23, 42), outline=(30, 41, 59))
        pts = []
        steps = 40
        for s in range(steps + 1):
            px = right_x1 + 24 + int((right_x2 - right_x1 - 48) * (s / steps))
            py = wave_mid + int(math.sin(s * 0.35 - now * 4.5) * wave_amp * 0.8)
            pts.append((px, py))
        if len(pts) >= 2:
            draw.line(pts, fill=(74, 222, 128), width=3)

        draw.text((right_x1 + 22, right_y2 - 30), f"Frame #{self.frame_count}  |  {w}x{h} @ {self.fps}fps", font=f_sm, fill=(148, 163, 184))

        # Animated pointer cursor moving smoothly across the slide
        cur_x = int(left_x1 + 80 + (math.sin(now * 0.9) + 1.0) * 0.5 * (w - left_x1 - 140))
        cur_y = int(left_y1 + 60 + (math.cos(now * 0.7) + 1.0) * 0.5 * (left_y2 - left_y1 - 100))
        draw.polygon([(cur_x, cur_y), (cur_x, cur_y + 22), (cur_x + 15, cur_y + 15)], fill=(255, 255, 255), outline=(15, 23, 42))

        # Footer progress ticker
        draw.rectangle([24, h - 38, w - 24, h - 14], fill=(15, 23, 42))
        prog = ((self.frame_count % (self.fps * 8)) / float(self.fps * 8))
        draw.rectangle([24, h - 38, 24 + int((w - 48) * prog), h - 14], fill=(37, 99, 235))
        draw.text((34, h - 35), f"Konn3ct WebRTC Presentation Stream — Advancing slide automatically...", font=f_sm, fill=(226, 232, 240))

        return np.array(pil_img)

    async def recv(self):
        if self.start_time is None:
            self.start_time = time.time()

        self.frame_count += 1
        target_ts = self.start_time + (self.frame_count / float(self.fps))
        sleep_for = target_ts - time.time()
        if sleep_for > 0:
            await asyncio.sleep(sleep_for)
        else:
            await asyncio.sleep(0)

        now = time.time()
        pts = int(self.frame_count * (90000 / float(self.fps)))
        ts_str = time.strftime("%H:%M:%S") + f".{int((now % 1) * 1000):03d}"

        if not self.enabled:
            img = np.full((self.height, self.width, 3), (20, 24, 30), dtype=np.uint8)
            if HAS_PIL:
                pil_img = Image.fromarray(img)
                draw = ImageDraw.Draw(pil_img)
                f_off = _load_font(max(16, int(self.height * 0.045)), bold=True)
                draw.rounded_rectangle([self.width // 6, self.height // 2 - 32, 5 * self.width // 6, self.height // 2 + 32], radius=12, fill=(38, 45, 58))
                draw.text((self.width // 6 + 24, self.height // 2 - 12), f"Camera Off — {self.bot_name}", font=f_off, fill=(180, 190, 205))
                img = np.array(pil_img)
        else:
            custom_arr = self._next_custom_frame_array()
            if custom_arr is not None:
                img = custom_arr
                if HAS_PIL:
                    pil_img = Image.fromarray(img)
                    draw = ImageDraw.Draw(pil_img)
                    f_badge = _load_font(15, bold=True)
                    label = f"{'SCREEN' if self.is_screen else 'CAM'}: {self.bot_name} | {ts_str[:8]}"
                    draw.rounded_rectangle([12, 12, min(self.width - 12, 390), 40], radius=8, fill=(10, 15, 28))
                    draw.text((22, 18), label, font=f_badge, fill=(74, 222, 128))
                    img = np.array(pil_img)
            else:
                img = self._bg_template.copy()
                if HAS_PIL:
                    img = self._draw_screen_pil(img, now, ts_str) if self.is_screen else self._draw_camera_pil(img, now, ts_str)
                else:
                    # Pure-NumPy animated fallback (high contrast blocks + moving bar)
                    bx = int(((math.sin(now * 2.0) + 1.0) * 0.5) * max(1, self.width - 80))
                    img[self.height // 4 : 3 * self.height // 4, bx : bx + 80] = [37, 99, 235] if not self.is_screen else [16, 185, 129]

        frame = VideoFrame.from_ndarray(img, format="rgb24")
        frame.pts = pts
        frame.time_base = self.time_base
        return frame

    def stop(self):
        if self._video_container:
            try:
                self._video_container.close()
            except Exception:
                pass
            self._video_container = None
            self._video_frame_iter = None
        super().stop()


class SyntheticAudioTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self, bot_id=1, sample_rate=48000, tone_freq=440, mode="conversational"):
        super().__init__()
        self.bot_id = bot_id
        self.sample_rate = sample_rate
        self.tone_freq = tone_freq
        self.mode = mode  # "conversational" or "continuous"
        self.samples_per_frame = 960  # 20ms of audio at 48kHz
        self.frame_count = 0
        self.time_base = fractions.Fraction(1, self.sample_rate)
        self.start_time = time.time()
        self.enabled = True

        # Conversational timing parameters (offset by bot_id to create natural turn-taking)
        self.speech_duration = 3.5 + (bot_id % 3) * 0.8
        self.pause_duration = 5.0 + ((bot_id * 7) % 5) * 1.0
        self.cycle_period = self.speech_duration + self.pause_duration
        self.cycle_offset = (bot_id * 2.3) % self.cycle_period

    async def recv(self):
        """Generates 20ms of synthetic audio frames (continuous tone or conversational speech bursts)."""
        now = time.time()
        pts = int((now - self.start_time) * self.sample_rate)
        if pts <= self.frame_count:
            pts = self.frame_count + self.samples_per_frame
        self.frame_count = pts

        is_actively_speaking = self.enabled
        if self.enabled and self.mode == "conversational":
            elapsed = (now - self.start_time + self.cycle_offset) % self.cycle_period
            is_actively_speaking = elapsed < self.speech_duration

        if is_actively_speaking:
            t = np.arange(self.frame_count, self.frame_count + self.samples_per_frame) / self.sample_rate
            fundamental = 3500 * np.sin(2 * np.pi * self.tone_freq * t)
            harmonic = 1200 * np.sin(2 * np.pi * (self.tone_freq * 2) * t)
            audio_ndarray = (fundamental + harmonic).astype(np.int16).reshape(1, self.samples_per_frame)
        else:
            audio_ndarray = np.zeros((1, self.samples_per_frame), dtype=np.int16)

        frame = AudioFrame.from_ndarray(audio_ndarray, format="s16", layout="mono")
        frame.pts = self.frame_count
        frame.sample_rate = self.sample_rate
        frame.time_base = self.time_base

        await asyncio.sleep(0.02)
        return frame


class MediaGenerator:
    @staticmethod
    def create_video_track(bot_id, bot_name, quality="medium", is_screen=False):
        return SyntheticVideoTrack(bot_id, bot_name, quality, is_screen=is_screen)

    @staticmethod
    def create_audio_track(bot_id=1, mode="conversational"):
        return SyntheticAudioTrack(bot_id=bot_id, mode=mode)
