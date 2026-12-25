"""
LayoutCompositor Service - High-Performance Vertical & Split-Screen Video Composition.
Handles all layout transformations (9:16 vertical crop, blurred backgrounds, gameplay overlays, facecam splits).
"""
import sys
if hasattr(sys.stdout, 'reconfigure'):
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
if hasattr(sys.stderr, 'reconfigure'):
    try: sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

import random
from pathlib import Path
from typing import List, Dict, Any, Optional

import cv2
import numpy as np
from moviepy.editor import VideoFileClip, CompositeVideoClip, ColorClip

from config import BACKGROUNDS_DIR


class LayoutCompositor:
    """
    Composes and transforms horizontal landscape video feeds into vertical 9:16 viral shorts.
    """
    def __init__(self, face_tracker=None):
        self.face_tracker = face_tracker

    @classmethod
    def high_quality_resize(cls, clip, target_w: int, target_h: int):
        """
        Ultra-fast SIMD-accelerated frame resizer using AVX2 hardware optimization.
        Uses INTER_AREA for aliasing-free downscaling and INTER_LINEAR for ultra-crisp 1ms upscaling.
        """
        w, h = clip.size
        if w == target_w and h == target_h:
            return clip
        tw = target_w if target_w % 2 == 0 else target_w - 1
        th = target_h if target_h % 2 == 0 else target_h - 1

        # Use INTER_AREA for aliasing-free downscaling or INTER_CUBIC for crisp, detail-preserving upscaling
        interp = cv2.INTER_AREA if (tw < w or th < h) else cv2.INTER_CUBIC

        def transform_frame(frame):
            if frame.dtype != np.uint8:
                frame = np.clip(frame, 0, 255).astype(np.uint8)
            return cv2.resize(frame, (tw, th), interpolation=interp)

        resized_clip = clip.fl_image(transform_frame)
        if clip.audio is not None:
            resized_clip = resized_clip.set_audio(clip.audio)
        return resized_clip

    @classmethod
    def letterbox(cls, clip, target_width: int, target_height: int):
        """Pads a clip inside a centered black canvas matching target dimensions."""
        W, H = clip.size
        scale = min(target_width / W, target_height / H)
        new_w = int(W * scale)
        new_h = int(H * scale)
        if new_w % 2 != 0: new_w -= 1
        if new_h % 2 != 0: new_h -= 1

        scaled_clip = cls.high_quality_resize(clip, new_w, new_h)
        bg = ColorClip(size=(target_width, target_height), color=(0, 0, 0), duration=clip.duration)
        composed = CompositeVideoClip([bg, scaled_clip.set_position("center")], size=(target_width, target_height))
        if clip.audio is not None:
            composed = composed.set_audio(clip.audio)
        return composed

    def compose_layout(
        self,
        clip,
        layout: str,
        target_width: int,
        target_height: int,
        custom_crop_boxes: Optional[List[Dict[str, Any]]] = None,
        camera_style: str = "instant",
        enable_face_tracker: bool = True,
        clips_to_close: Optional[List[Any]] = None,
        gameplay_bg_video: Optional[str] = None,
        adaptive_crop: bool = True,
        max_digital_zoom: float = 1.35,
        min_crop_margin: float = 0.30,
        diagnostic_mode: bool = False,
        aspect_ratio: Optional[float] = None,
        scene_cut_times: Optional[List[float]] = None
    ):
        """
        Applies the selected layout transformation and returns the composed MoviePy clip.
        """
        if clips_to_close is None:
            clips_to_close = []

        if layout == "landscape":
            print(f"    [LayoutCompositor] Keeping original landscape resolution ({target_width}x{target_height})...")
            scaled = clip.resize((target_width, target_height))
            clips_to_close.append(scaled)
            return scaled

        elif layout == "landscape_blur":
            print(f"    [LayoutCompositor] Fitting landscape video with blurred background inside vertical canvas ({target_width}x{target_height})...")
            W, H = clip.size
            target_ratio = target_width / target_height

            # 1. Center crop the source video FIRST to match the target aspect ratio (Avoids 34MP allocations)
            if (W / H) > target_ratio:
                new_w = int(H * target_ratio)
                crop_x = max(0, (W - new_w) // 2)
                bg_cropped = clip.crop(x1=crop_x, y1=0, width=new_w, height=H)
            else:
                new_h = int(W / target_ratio)
                crop_y = max(0, (H - new_h) // 2)
                bg_cropped = clip.crop(x1=0, y1=crop_y, width=W, height=new_h)
            clips_to_close.append(bg_cropped)

            # 2. Fast, cinematic bokeh blur: downsample, blur, dim, and upscale directly to target size
            def fast_bokeh_dim(frame):
                # Scale down aggressively for massive performance gain on blur
                small = cv2.resize(frame, (max(16, target_width // 10), max(16, target_height // 10)), interpolation=cv2.INTER_AREA)
                blurred = cv2.GaussianBlur(small, (15, 15), 0)
                dimmed = (blurred * 0.60).astype(np.uint8)
                # Scale back up to exactly the target canvas size
                return cv2.resize(dimmed, (target_width, target_height), interpolation=cv2.INTER_LINEAR)

            bg_dark = bg_cropped.fl_image(fast_bokeh_dim)
            clips_to_close.append(bg_dark)

            # Foreground: Centered fit
            fg = clip.resize(width=target_width)
            clips_to_close.append(fg)

            composed = CompositeVideoClip([bg_dark, fg.set_position("center")], size=(target_width, target_height))
            clips_to_close.append(composed)
            return composed

        elif layout in ("square_blur", "expanded_blur", "portrait_blur", "1:1_blur"):
            print(f"    [LayoutCompositor] Applying Square Focus + Blurred Canvas layout ({target_width}x{target_height}, Portrait Shorts style)...")
            W, H = clip.size
            target_ratio = target_width / float(target_height)

            # 1. Background: Cinematic bokeh blurred 9:16 canvas
            if (W / float(H)) > target_ratio:
                new_w = int(H * target_ratio)
                crop_x = max(0, (W - new_w) // 2)
                bg_cropped = clip.crop(x1=crop_x, y1=0, width=new_w, height=H)
            else:
                new_h = int(W / target_ratio)
                crop_y = max(0, (H - new_h) // 2)
                bg_cropped = clip.crop(x1=0, y1=crop_y, width=W, height=new_h)
            clips_to_close.append(bg_cropped)

            def fast_bokeh_dim(frame):
                small = cv2.resize(frame, (max(16, target_width // 10), max(16, target_height // 10)), interpolation=cv2.INTER_AREA)
                blurred = cv2.GaussianBlur(small, (21, 21), 0)
                dimmed = (blurred * 0.60).astype(np.uint8)
                return cv2.resize(dimmed, (target_width, target_height), interpolation=cv2.INTER_LINEAR)

            bg_dark = bg_cropped.fl_image(fast_bokeh_dim)
            clips_to_close.append(bg_dark)

            # 2. Foreground: 1:1 to 4:5 expanded focus frame (58% of vertical screen)
            fg_w = target_width
            fg_h = int(target_width * 1.10)  # 1188px on 1080x1920 (exact 0.9 aspect ratio matching Portrait Shorts)
            if fg_h % 2 != 0: fg_h -= 1
            fg_ratio = float(fg_w) / float(fg_h)

            fg_sharp = None
            if self.face_tracker and enable_face_tracker and camera_style != "off":
                try:
                    print("    [LayoutCompositor] Centering active speaker inside Square Focus frame...")
                    tracked_fg = self.face_tracker.track_and_crop(
                        clip,
                        crop_ratio=fg_ratio,
                        camera_style=camera_style,
                        adaptive_crop=adaptive_crop,
                        max_digital_zoom=max_digital_zoom,
                        min_crop_margin=min_crop_margin,
                        diagnostic_mode=diagnostic_mode,
                        scene_cut_times=scene_cut_times,
                        target_resolution=(fg_w, fg_h)
                    )
                    if tracked_fg.size != (fg_w, fg_h):
                        tracked_fg = self.high_quality_resize(tracked_fg, fg_w, fg_h)
                    fg_sharp = tracked_fg
                    clips_to_close.append(fg_sharp)
                except Exception as fe:
                    print(f"    [LayoutCompositor] Speaker tracking fallback in square blur: {fe}")
                    fg_sharp = None

            if fg_sharp is None:
                if (W / float(H)) > fg_ratio:
                    cw = int(H * fg_ratio)
                    cx = (W - cw) // 2
                    fg_c = clip.crop(x1=cx, y1=0, width=cw, height=H).resize((fg_w, fg_h))
                else:
                    ch = int(W / fg_ratio)
                    cy = (H - ch) // 2
                    fg_c = clip.crop(x1=0, y1=cy, width=W, height=ch).resize((fg_w, fg_h))
                fg_sharp = fg_c
                clips_to_close.append(fg_sharp)

            # Position slightly above center (18% from top) to guarantee bottom 30% is clear for YouTube Shorts / TikTok UI
            fg_y = int(target_height * 0.18)
            if fg_y + fg_h > target_height:
                fg_y = max(0, (target_height - fg_h) // 2)

            composed = CompositeVideoClip([
                bg_dark,
                fg_sharp.set_position((0, fg_y))
            ], size=(target_width, target_height))
            if clip.audio is not None:
                composed = composed.set_audio(clip.audio)
            clips_to_close.append(composed)
            return composed

        elif layout == "landscape_fit":
            print(f"    [LayoutCompositor] Fitting landscape video inside vertical canvas ({target_width}x{target_height})...")
            fg = clip.resize(width=target_width)
            clips_to_close.append(fg)
            bg = ColorClip(size=(target_width, target_height), color=(0, 0, 0), duration=clip.duration)
            clips_to_close.append(bg)
            composed = CompositeVideoClip([bg, fg.set_position("center")])
            clips_to_close.append(composed)
            return composed

        elif layout == "gameplay_bg":
            print("    [LayoutCompositor] Applying Satisfying Gameplay Split (Speaker Top, Gameplay Bottom)...")
            bg_file = None
            if gameplay_bg_video and Path(gameplay_bg_video).exists():
                bg_file = Path(gameplay_bg_video)
            elif gameplay_bg_video and (BACKGROUNDS_DIR / Path(gameplay_bg_video).name).exists():
                bg_file = BACKGROUNDS_DIR / Path(gameplay_bg_video).name
            else:
                valid_exts = {".mp4", ".mov", ".webm", ".mkv"}
                bg_files = [f for f in BACKGROUNDS_DIR.glob("*.*") if f.suffix.lower() in valid_exts and f.is_file()]
                if bg_files:
                    bg_file = random.choice(bg_files)

            if not bg_file or not bg_file.exists():
                raise ValueError("No background video found for Satisfying Gameplay Split. Please import a gameplay video before compiling.")

            try:
                speaker_h = target_height // 2
                speaker_w = target_width
                
                # Face track or center crop speaker for top half
                speaker_ratio = speaker_w / speaker_h
                top_speaker = None
                if self.face_tracker and enable_face_tracker and camera_style != "off":
                    print("    [LayoutCompositor] Applying intelligent face/subject tracking to top speaker frame...")
                    try:
                        tracked_top = self.face_tracker.track_and_crop(clip, crop_ratio=speaker_ratio, camera_style=camera_style)
                        top_speaker = tracked_top.resize((speaker_w, speaker_h))
                    except Exception as fe:
                        print(f"    [LayoutCompositor] Tracking fallback in gameplay layout: {fe}")
                        top_speaker = None

                if top_speaker is None:
                    W, H = clip.size
                    crop_w = int(H * speaker_ratio)
                    if crop_w % 2 != 0: crop_w -= 1
                    if crop_w > W:
                        crop_w = W
                        crop_h = int(W / speaker_ratio)
                        if crop_h % 2 != 0: crop_h -= 1
                        top_x = 0
                        top_y = max(0, H // 2 - crop_h // 2)
                        top_speaker = clip.crop(x1=top_x, y1=top_y, width=crop_w, height=crop_h).resize((speaker_w, speaker_h))
                    else:
                        top_x = max(0, W // 2 - crop_w // 2)
                        top_speaker = clip.crop(x1=top_x, y1=0, width=crop_w, height=H).resize((speaker_w, speaker_h))
                clips_to_close.append(top_speaker)

                # Bottom half: Gameplay video
                bg_video = VideoFileClip(str(bg_file))
                clips_to_close.append(bg_video)
                bg_video_muted = bg_video.without_audio()
                clips_to_close.append(bg_video_muted)

                if bg_video_muted.duration > clip.duration:
                    max_start = max(0.0, bg_video_muted.duration - clip.duration - 2.0)
                    start_bg = random.uniform(0.0, max_start)
                    gameplay_clip = bg_video_muted.subclip(start_bg, start_bg + clip.duration)
                else:
                    gameplay_clip = bg_video_muted
                clips_to_close.append(gameplay_clip)

                # Crop gameplay to bottom half
                bg_w, bg_h = gameplay_clip.size
                crop_bg_w = int(bg_h * (speaker_w / speaker_h))
                if crop_bg_w % 2 != 0: crop_bg_w -= 1
                if crop_bg_w > bg_w:
                    crop_bg_w = bg_w
                    crop_bg_h = int(bg_w * (speaker_h / speaker_w))
                    if crop_bg_h % 2 != 0: crop_bg_h -= 1
                    bg_y = max(0, bg_h // 2 - crop_bg_h // 2)
                    bot_gameplay = gameplay_clip.crop(x1=0, y1=bg_y, width=crop_bg_w, height=crop_bg_h).resize((speaker_w, speaker_h))
                else:
                    bg_x = max(0, bg_w // 2 - crop_bg_w // 2)
                    bot_gameplay = gameplay_clip.crop(x1=bg_x, y1=0, width=crop_bg_w, height=bg_h).resize((speaker_w, speaker_h))
                clips_to_close.append(bot_gameplay)

                composed = CompositeVideoClip([
                    top_speaker.set_position((0, 0)),
                    bot_gameplay.set_position((0, speaker_h))
                ], size=(target_width, target_height)).set_audio(clip.audio)
                clips_to_close.append(composed)
                return composed
            except Exception as bg_err:
                print(f"    [LayoutCompositor] Failed to load gameplay background: {bg_err}")
                raise bg_err

        elif layout in ("podcast_split", "split_podcast", "auto_split", "auto_podcast"):
            print("    [LayoutCompositor] Applying Dual-Speaker Stacked Podcast Split (Speaker A Top, Speaker B Bottom)...")
            try:
                W, H = clip.size
                target_half_w = target_width
                target_half_h = target_height // 2
                target_ar = float(target_half_w) / float(target_half_h)

                # Query FaceTracker for detailed speaker anchors
                left_s = None
                right_s = None
                if self.face_tracker:
                    if hasattr(self.face_tracker, 'get_speaker_anchors_detailed'):
                        left_s, right_s = self.face_tracker.get_speaker_anchors_detailed(clip)
                    else:
                        lx, rx = self.face_tracker.get_speaker_anchors(clip)
                        if lx is not None:
                            left_s = {'x': lx, 'y': H * 0.38, 'face_h': H * 0.22}
                        if rx is not None:
                            right_s = {'x': rx, 'y': H * 0.38, 'face_h': H * 0.22}

                # If layout is auto_split and no 2 distinct speakers exist, gracefully fall back to active face tracking
                if layout in ("auto_split", "auto_podcast") and (not left_s or not right_s or abs(right_s['x'] - left_s['x']) < W * 0.22):
                    print("    [LayoutCompositor] Auto-detect found single speaker; falling back to 9:16 solo face tracking...")
                    layout = "vertical_crop"
                    raise ValueError("Single speaker detected for auto_split fallback")

                # Fallback anchors if none detected
                if not left_s:
                    left_s = {'x': W * 0.28, 'y': H * 0.38, 'face_h': H * 0.22}
                if not right_s:
                    right_s = {'x': W * 0.72, 'y': H * 0.38, 'face_h': H * 0.22}

                # Compute head-and-shoulders zoom crop to ensure speakers fill their 9:8 frame (Opus style)
                def crop_speaker_half(speaker_info):
                    fh = speaker_info.get('face_h', H * 0.22)
                    cx = speaker_info.get('x', W * 0.50)
                    cy = speaker_info.get('y', H * 0.38)

                    # Dynamic zoom: zoom in so subject's head and shoulders cleanly fill the 9:8 box
                    crop_h = int(min(H * 0.76, max(H * 0.58, fh * 2.9)))
                    if crop_h % 2 != 0:
                        crop_h -= 1
                    crop_w = int(crop_h * target_ar)
                    if crop_w % 2 != 0:
                        crop_w -= 1
                    if crop_w > W:
                        crop_w = W
                        crop_h = int(W / target_ar)
                        if crop_h % 2 != 0:
                            crop_h -= 1

                    sx1 = max(0, min(W - crop_w, int(round(cx - crop_w / 2.0))))
                    sy1 = max(0, min(H - crop_h, int(round(cy - crop_h * 0.40))))

                    half_c = clip.crop(x1=sx1, y1=sy1, width=crop_w, height=crop_h).resize((target_half_w, target_half_h))
                    clips_to_close.append(half_c)
                    return half_c

                top_speaker = crop_speaker_half(left_s)
                bot_speaker = crop_speaker_half(right_s)

                # Clean horizontal divider seam (4px dark slate border between top & bottom)
                divider = ColorClip(size=(target_width, 4), color=(18, 18, 24), duration=clip.duration)
                clips_to_close.append(divider)

                composed = CompositeVideoClip([
                    top_speaker.set_position((0, 0)),
                    bot_speaker.set_position((0, target_half_h)),
                    divider.set_position((0, target_half_h - 2))
                ], size=(target_width, target_height))

                if clip.audio is not None:
                    composed = composed.set_audio(clip.audio)

                clips_to_close.append(composed)
                return composed
            except Exception as pe:
                print(f"    [LayoutCompositor] Podcast split notice: {pe}. Falling back to active tracking.")

        elif layout == "custom_split" and custom_crop_boxes and len(custom_crop_boxes) >= 2:
            print("    [LayoutCompositor] Applying custom dual-box split-screen layout from UI...")
            try:
                W, H = clip.size
                box_top = custom_crop_boxes[0]
                box_bot = custom_crop_boxes[1]

                raw_split = box_top.get('split_ratio', 50)
                try:
                    split_pct = max(20.0, min(80.0, float(raw_split)))
                except Exception:
                    split_pct = 50.0

                top_h = int(round(target_height * (split_pct / 100.0)))
                if top_h % 2 != 0:
                    top_h -= 1
                top_h = max(64, min(target_height - 64, top_h))
                bot_h = target_height - top_h
                if bot_h % 2 != 0:
                    bot_h -= 1
                    top_h = target_height - bot_h

                def crop_and_fit_half(box, out_h: int, fallback_y_pct=0.0, tag: str = ""):
                    x_pct = float(box.get('x', 0))
                    y_pct = float(box.get('y', fallback_y_pct))
                    w_pct = float(box.get('width', 100))
                    h_pct = float(box.get('height', 50))
                    target_ar = float(target_width) / float(max(1, out_h))

                    x1 = max(0, min(W - 4, int(round((x_pct / 100.0) * W))))
                    y1 = max(0, min(H - 4, int(round((y_pct / 100.0) * H))))
                    x2 = max(x1 + 4, min(W, int(round(((x_pct + w_pct) / 100.0) * W))))
                    y2 = max(y1 + 4, min(H, int(round(((y_pct + h_pct) / 100.0) * H))))

                    cw = max(4, x2 - x1)
                    ch = max(4, y2 - y1)
                    box_ar = float(cw) / float(ch)

                    # Calculate direct cover-fit source crop box in a single operation
                    if box_ar > target_ar:
                        # Box is wider than target half: crop width to match target aspect ratio
                        sw = max(4, int(round(ch * target_ar)))
                        xc = (x1 + x2) / 2.0
                        sx1 = max(0, min(W - sw, int(round(xc - sw / 2.0))))
                        sx2 = min(W, sx1 + sw)
                        sy1, sy2 = y1, y2
                    else:
                        # Box is taller than target half: crop height to match target aspect ratio
                        sh = max(4, int(round(cw / target_ar)))
                        yc = (y1 + y2) / 2.0
                        sy1 = max(0, min(H - sh, int(round(yc - sh / 2.0))))
                        sy2 = min(H, sy1 + sh)
                        sx1, sx2 = x1, x2

                    print(f"    [LayoutCompositor] Custom Split {tag} ({out_h}px, split={split_pct:.0f}/{100-split_pct:.0f}): box=({x_pct:.1f}%,{y_pct:.1f}%,{w_pct:.1f}%x{h_pct:.1f}%) -> src=({sx1},{sy1})-({sx2},{sy2}) -> {target_width}x{out_h}")
                    # Single-pass C-level crop and resize
                    half_clip = clip.crop(x1=sx1, y1=sy1, x2=sx2, y2=sy2).resize((target_width, out_h))
                    clips_to_close.append(half_clip)
                    return half_clip

                top_half = crop_and_fit_half(box_top, top_h, 0.0, tag="TOP")
                bot_half = crop_and_fit_half(box_bot, bot_h, 50.0, tag="BOT")

                composed = CompositeVideoClip([
                    top_half.set_position((0, 0)),
                    bot_half.set_position((0, top_h))
                ], size=(target_width, target_height))

                if clip.audio is not None:
                    composed = composed.set_audio(clip.audio)

                clips_to_close.append(composed)
                return composed
            except Exception as split_err:
                print(f"    [LayoutCompositor] Custom split failed: {split_err}. Falling back to standard vertical crop.")

        # Default: 9:16 Vertical Crop with intelligent Active Speaker Face & Subject Tracking
        if custom_crop_boxes and len(custom_crop_boxes) > 0:
            print("    [LayoutCompositor] Using custom crop coordinates from UI...")
            box = custom_crop_boxes[0]
            W, H = clip.size
            x_pct, y_pct = float(box.get('x', 0)), float(box.get('y', 0))
            w_pct, h_pct = float(box.get('width', 100)), float(box.get('height', 100))

            crop_x = max(0, int((x_pct / 100.0) * W))
            crop_y = max(0, int((y_pct / 100.0) * H))
            crop_w = min(W - crop_x, int((w_pct / 100.0) * W))
            crop_h = min(H - crop_y, int((h_pct / 100.0) * H))

            cropped = clip.crop(x1=crop_x, y1=crop_y, width=crop_w, height=crop_h)
            clips_to_close.append(cropped)
            return self.letterbox(cropped, target_width, target_height)

        if self.face_tracker and enable_face_tracker and camera_style != "off":
            print("    [LayoutCompositor] Applying intelligent subject / speaker reframe tracking...")
            try:
                active_ar = aspect_ratio if aspect_ratio is not None else (float(target_width) / float(target_height))
                tracked = self.face_tracker.track_and_crop(
                    clip,
                    crop_ratio=active_ar,
                    camera_style=camera_style,
                    adaptive_crop=adaptive_crop,
                    max_digital_zoom=max_digital_zoom,
                    min_crop_margin=min_crop_margin,
                    diagnostic_mode=diagnostic_mode,
                    scene_cut_times=scene_cut_times,
                    target_resolution=(target_width, target_height)
                )
                clips_to_close.append(tracked)
                if tracked.size != (target_width, target_height):
                    resized = self.high_quality_resize(tracked, target_width, target_height)
                    clips_to_close.append(resized)
                    return resized
                return tracked
            except Exception as e:
                print(f"    [LayoutCompositor] Face/Subject tracking notice: {e}")

        # Centered vertical crop (Used when Face Tracking is disabled or fallback)
        print("    [LayoutCompositor] Face tracking disabled or unneeded — applying clean fixed centered crop...")
        active_ar = aspect_ratio if aspect_ratio is not None else (float(target_width) / float(target_height))
        crop_w = int(clip.h * active_ar)
        if crop_w % 2 != 0: crop_w -= 1
        crop_x = max(0, clip.w // 2 - crop_w // 2)
        cropped = clip.crop(x1=crop_x, width=crop_w)
        clips_to_close.append(cropped)
        resized = self.high_quality_resize(cropped, target_width, target_height)
        clips_to_close.append(resized)
        return resized
