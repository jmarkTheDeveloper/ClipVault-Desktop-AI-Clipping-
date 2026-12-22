"""
VideoProcessor Service - Master Pipeline Coordinator.
Coordinates transcription, AI highlight selection, targeted slice range downloading,
layout composition, typography, and hardware-accelerated video rendering.
"""
import os
import sys
import gc
import json
import time
import random
import multiprocessing
import subprocess
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional
import builtins

os.environ["PYTHONIOENCODING"] = "utf-8"

if hasattr(sys.stdout, 'reconfigure'):
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
if hasattr(sys.stderr, 'reconfigure'):
    try: sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

import re

def sanitize_windows_filename(name: str, fallback: str = "video") -> str:
    if not name:
        return fallback
    raw_str = str(name).strip(' \t\r\n"\'')
    cleaned = re.sub(r'[\x00-\x1f\\/:*?"<>|\r\n\t]', '', raw_str)
    cleaned = cleaned.strip('. ')
    cleaned = "".join(c for c in cleaned if c.isprintable()).strip()
    reserved = {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}
    if cleaned.upper() in reserved:
        cleaned = f"{cleaned}_clip"
    if len(cleaned) > 50:
        cleaned = cleaned[:50].rstrip('. ')
    return cleaned if cleaned else fallback

_original_builtin_print = builtins.print
def _safe_system_print(*args, **kwargs):
    try:
        _original_builtin_print(*args, **kwargs)
    except Exception:
        try:
            cleaned = [str(a).encode('ascii', errors='backslashreplace').decode('ascii') for a in args]
            _original_builtin_print(*cleaned, **kwargs)
        except Exception:
            pass
builtins.print = _safe_system_print

import cv2
import numpy as np
import imageio_ffmpeg
from moviepy.editor import VideoFileClip, AudioFileClip, CompositeVideoClip, ColorClip

from config import OUTPUT_DIR, TEMP_DIR, BACKGROUNDS_DIR, GEMINI_API_KEY
from services.youtube_downloader_yt_dlp import YouTubeDownloader
from services.whisper_transcriber import WhisperSingleton
from services.ai_selector import AISelector
from services.caption_maker import CaptionMaker
from services.face_tracker import FaceTracker
from services.color_grader import ColorGrader
from services.layout_compositor import LayoutCompositor
from services.recap_generator import RecapGenerator
from services.scene_detector import SceneDetector
from services.source_analyzer import SourceAnalyzer
from services.quality_engine import QualityEngine

# Commercial license gate: every render entry point below calls require_render_license().
try:
    from services.license_service import require_render_license
except Exception as _license_import_error:  # pragma: no cover - import guard only
    require_render_license = None

from services.super_resolution import SuperResolutionEngine
from utils.helpers import cleanup_task_temp_dir, cleanup_temp_files, make_task_temp_dir


# ==============================================================================
# BUGFIX: MoviePy Windows Subprocess Deadlock Patch
# When ffmpeg writes to stderr (e.g. warnings, logs), and the Windows OS pipe 
# buffer (64KB) fills up, ffmpeg will freeze. MoviePy's proc.wait() then hangs forever.
# We fix this by monkey-patching the init methods to drain stderr in the background.
# ==============================================================================
import threading
from moviepy.video.io.ffmpeg_writer import FFMPEG_VideoWriter
_old_video_init = FFMPEG_VideoWriter.__init__

def _patched_video_init(self, *args, **kwargs):
    _old_video_init(self, *args, **kwargs)
    if hasattr(self, 'proc') and self.proc and self.proc.stderr:
        def drain():
            try:
                for _ in self.proc.stderr: pass
            except Exception: pass
        threading.Thread(target=drain, daemon=True).start()

FFMPEG_VideoWriter.__init__ = _patched_video_init

# Also patch the audio writer function to prevent audio pipe deadlocks
import moviepy.audio.io.ffmpeg_audiowriter as moviepy_audio_writer
_old_audio_writer = moviepy_audio_writer.ffmpeg_audiowrite

def _patched_audio_writer(*args, **kwargs):
    # If the user has verbose=False, or didn't specify, we override logger to None
    # which makes moviepy pass stdout/stderr to DEVNULL, avoiding the pipe completely.
    kwargs['logger'] = None
    return _old_audio_writer(*args, **kwargs)

moviepy_audio_writer.ffmpeg_audiowrite = _patched_audio_writer
# ==============================================================================


class VideoProcessor:
    """
    Master video processing pipeline that orchestrates AI clipping from end to end.
    """
    def __init__(self, api_key: Optional[str] = None, ai_engine: str = "openai_sora", caption_style: str = "capcut_yellow", **kwargs):
        self.api_key = api_key
        self.ai_engine = ai_engine
        # Per-task temp directory: this task removes only its own files, so a concurrent
        # render (or another task finishing) can no longer wipe intermediates mid-encode.
        self.temp_dir = make_task_temp_dir(kwargs.get("task_id"))
        self.downloader = YouTubeDownloader(self.temp_dir)
        self.transcriber = WhisperSingleton()
        self.ai_selector = AISelector(api_key or GEMINI_API_KEY, provider=ai_engine)
        self.caption_maker = CaptionMaker(selected_style=caption_style)
        self.face_tracker = FaceTracker()
        self.color_grader = ColorGrader()
        self.layout_compositor = LayoutCompositor(self.face_tracker)
        self.recap_generator = RecapGenerator(self.ai_selector)
        self.scene_detector = SceneDetector()
        self.source_analyzer = SourceAnalyzer()
        self.quality_engine = QualityEngine()
        self.super_res_engine = SuperResolutionEngine()

    @staticmethod
    def detect_hardware_encoder():
        """Detects available hardware video encoders (NVIDIA NVENC, Intel QSV, AMD AMF) or falls back to CPU."""
        # Reserve at least 2 full cores for OS, Electron UI, and video decoding to prevent playback stutter
        total_cpus = multiprocessing.cpu_count() or 4
        thread_count = max(2, min(8, total_cpus - 2))
        try:
            import torch
            if torch.cuda.is_available():
                print("    [Hardware Acceleration]: NVIDIA NVENC (h264_nvenc)...")
                return 'h264_nvenc', 'p4', ['-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-cq', '21', '-rc', 'vbr', '-b:v', '6M', '-maxrate', '9M'], thread_count
        except Exception:
            pass

        try:
            ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
            # Every probe needs a timeout: a wedged ffmpeg/PowerShell would otherwise block this
            # worker thread for the rest of the render with no way out.
            enc_res = subprocess.run([ffmpeg_exe, '-encoders'], capture_output=True, text=True,
                                     check=False, timeout=20)
            if 'h264_qsv' in enc_res.stdout:
                test_res = subprocess.run([
                    ffmpeg_exe, '-f', 'lavfi', '-i', 'nullsrc=s=64x64:d=0.1',
                    '-c:v', 'h264_qsv', '-f', 'null', '-'
                ], capture_output=True, text=True, check=False, timeout=20)
                if test_res.returncode == 0:
                    print("    [Hardware Acceleration]: Intel Arc QuickSync (h264_qsv)...")
                    return 'h264_qsv', 'veryfast', ['-pix_fmt', 'nv12', '-global_quality', '21', '-b:v', '6M', '-maxrate', '9M', '-movflags', '+faststart'], thread_count
        except Exception:
            pass

        try:
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
            output = subprocess.check_output(
                ['powershell', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', 'Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name'],
                text=True, timeout=25, creationflags=flags
            )
            if 'AMD' in output or 'Radeon' in output:
                print("    [Hardware Acceleration]: AMD AMF (h264_amf)...")
                return 'h264_amf', 'quality', ['-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-rc', 'vbr_peak', '-b:v', '6M', '-maxrate', '9M'], thread_count
        except Exception:
            pass

        print(f"    [Hardware Acceleration]: Multi-threaded CPU encoder (libx264, {thread_count} threads)...")
        return 'libx264', 'veryfast', ['-pix_fmt', 'yuv420p', '-threads', str(thread_count), '-crf', '21', '-b:v', '6M', '-maxrate', '9M', '-bufsize', '12M', '-movflags', '+faststart'], thread_count

    def process_video(
        self,
        url: str,
        num_clips: int = 1,
        target_duration: int = -1,
        topic: Optional[str] = None,
        layout: str = "vertical_crop",
        split_screen: bool = False,
        movie_recap: bool = False,
        quality: str = "720p",
        yt_bypass: bool = False,
        tts_voice: str = "en-US-ChristopherNeural",
        tts_pitch: str = "-20Hz",
        tts_rate: str = "+0%",
        custom_range: Optional[List[float]] = None,
        custom_ranges: Optional[List[List[float]]] = None,
        add_bg_music: Optional[bool] = False,
        add_captions: Optional[bool] = True,
        hook_text: Optional[str] = None,
        transcription_language: Optional[str] = "auto",
        lyrc_promo: Optional[bool] = False,
        custom_range_filter: Optional[List[float]] = None,
        filter_profile: Optional[str] = 'default',
        apply_exposure_flashes: Optional[bool] = False,
        apply_streamer_shake: Optional[bool] = False,
        facecam_pos: Optional[str] = 'top_left',
        custom_file_name: Optional[str] = None,
        custom_folder_name: Optional[str] = None,
        output_dir: Optional[str] = None,
        auto_sfx: Optional[bool] = False,
        bg_music_vol: Optional[float] = 0.1,
        custom_crop_boxes: Optional[Any] = None,
        caption_style: str = "capcut_yellow",
        caption_y_pct: Optional[float] = 0.70,
        camera_style: str = "smooth",
        enable_face_tracker: bool = True,
        gameplay_bg_video: Optional[str] = None,
        bg_music_file: Optional[str] = None,
        aspect_ratio: str = "9:16",
        export_resolution: Optional[str] = None,
        max_digital_zoom: float = 1.35,
        min_crop_margin: float = 0.30,
        adaptive_crop: bool = True,
        enable_super_resolution: bool = False,
        diagnostic_mode: bool = False,
        progress_callback: Optional[Any] = None,
        cancel_event: Optional[Any] = None,
        **kwargs: Any
    ) -> Tuple[List[str], str, str]:
        """
        Main entry point for processing and generating viral video clips.
        """
        # Ensure download quality matches export resolution profile
        if export_resolution:
            quality = str(export_resolution)

        self.temp_dir.mkdir(parents=True, exist_ok=True)

        # ── Commercial license gate (enforce mode blocks render without a valid license)
        if require_render_license is not None:
            is_manual_studio = bool(custom_ranges or custom_range or custom_range_filter)
            is_free_eligible = not is_manual_studio
            eff_res = export_resolution or quality or "1080p"
            require_render_license(is_free_1click=is_free_eligible, resolution=eff_res)

        # Ensure backend process retains normal priority so local video playback (/stream)
        # and Electron UI responsiveness never stutter or drop frames during background rendering.
        try:
            import psutil
            p = psutil.Process()
            if hasattr(psutil, "NORMAL_PRIORITY_CLASS") and p.nice() != psutil.NORMAL_PRIORITY_CLASS:
                p.nice(psutil.NORMAL_PRIORITY_CLASS)
        except Exception:
            pass

        active_range = None if (custom_ranges and len(custom_ranges) > 1) else (custom_range if custom_range else custom_range_filter)
        active_range_offset = 0.0
        use_smart_slicing = False
        video_path = None
        audio_path = None

        if os.path.isfile(url):
            if progress_callback: progress_callback("Loading local video file...", 5)
            video_path = Path(url)
            title = video_path.stem
            try:
                with VideoFileClip(str(video_path)) as clip:
                    duration = clip.duration
            except Exception:
                duration = 0.0
            print(f" Loaded local file: {title} ({duration:.1f}s)")
        else:
            if active_range:
                if progress_callback: progress_callback("Downloading targeted video range...", 5)
                video_path, audio_path, title, duration = self.downloader.download(
                    url, quality=quality, custom_range=active_range
                )
                r_start, r_end = active_range
                active_range_offset = float(r_start)
                if custom_range:
                    custom_range = [0.0, max(1.0, float(r_end) - float(r_start))]
                if custom_range_filter:
                    custom_range_filter = [0.0, max(1.0, float(r_end) - float(r_start))]
                if custom_ranges:
                    custom_ranges = [
                        [max(0.0, float(cr[0]) - float(r_start)), max(1.0, min(float(r_end) - float(r_start), float(cr[1]) - float(r_start)))]
                        for cr in custom_ranges if cr and len(cr) >= 2
                    ]
            else:
                if progress_callback: progress_callback("Analyzing stream metadata...", 5)
                info = self.downloader.get_video_info(url)
                title = info.get('title', 'YouTube Video')
                duration = float(info.get('duration', 0.0))
                use_smart_slicing = True
                print(f" Smart Slicing Pipeline active for: '{title}' ({duration:.1f}s / {duration/3600:.2f} hrs)")

        lang_hint = transcription_language if transcription_language and transcription_language != "auto" else None
        words, transcript, segments = [], "", []

        # Only transcribe if captions are needed OR if AI needs to auto-select clips from transcript
        needs_transcription = add_captions or (custom_range is None and target_duration != -1)

        if not needs_transcription:
            print("⏩ Custom clip range specified with AI Captions disabled. Skipping transcription (Instant 0.0s)!")
        elif not os.path.isfile(url):
            if progress_callback:
                if add_captions:
                    progress_callback("Analyzing speech & dialogue for AI captions...", 12)
                else:
                    progress_callback("Analyzing video dialogue with AI to find viral moments...", 12)
            subs = self.downloader.get_native_subtitles(url, language=lang_hint or "en")
            if subs:
                words, transcript, segments = subs
                print(f" Loaded instant dialogue transcript in 0.5s ({len(words)} words)!")
            else:
                if use_smart_slicing:
                    if progress_callback: progress_callback("Reading audio track for AI moment analysis...", 15)
                    audio_path, title, duration = self.downloader.download_audio_only(url)
                transcribe_path = audio_path if audio_path else video_path
                if transcribe_path:
                    if progress_callback: progress_callback("Transcribing dialogue for viral hook detection...", 20)
                    words, transcript, segments = self.transcriber.transcribe(
                        str(transcribe_path), language=lang_hint, progress_callback=progress_callback,
                        api_key=self.api_key, ai_engine=self.ai_engine
                    )
        else:
            raw_vstem = Path(video_path).stem if video_path else "video"
            clean_vstem = sanitize_windows_filename(raw_vstem, fallback="video")
            cache_path = (TEMP_DIR / f"{clean_vstem}_whisper.json").resolve()
            if cache_path.exists():
                try:
                    with open(cache_path, 'r', encoding='utf-8') as f_cache:
                        c_data = json.load(f_cache)
                        words, transcript, segments = c_data.get('words', []), c_data.get('transcript', ''), c_data.get('segments', [])
                except Exception:
                    pass
            if not words:
                if progress_callback: progress_callback("Transcribing dialogue for viral hook detection...", 20)
                transcribe_path = audio_path if audio_path else video_path
                words, transcript, segments = self.transcriber.transcribe(
                    str(transcribe_path), language=lang_hint, progress_callback=progress_callback,
                    api_key=self.api_key, ai_engine=self.ai_engine
                )
                try:
                    with open(cache_path, 'w', encoding='utf-8') as f_cache:
                        json.dump({'words': words, 'transcript': transcript, 'segments': segments}, f_cache, ensure_ascii=False, indent=2)
                except Exception:
                    pass

        print(f" Transcription complete: {len(segments)} segments, {len(words)} words")

        # Select viral clips
        if custom_ranges and len(custom_ranges) > 0:
            clip_specs = []
            for idx, cr in enumerate(custom_ranges):
                if not cr or len(cr) < 2:
                    continue
                start_t = max(0.0, float(cr[0]))
                end_t = min(duration, float(cr[1])) if float(cr[1]) > 0 else duration
                if end_t <= start_t and duration > start_t:
                    end_t = duration
                if end_t > start_t:
                    orig_start = start_t + active_range_offset
                    orig_end = end_t + active_range_offset
                    start_min = int(orig_start // 60)
                    start_sec_rem = int(orig_start % 60)
                    end_min = int(orig_end // 60)
                    end_sec_rem = int(orig_end % 60)
                    time_label = f"{start_min}:{start_sec_rem:02d} - {end_min}:{end_sec_rem:02d}"
                    clip_specs.append({
                        'start': start_t,
                        'end': end_t,
                        'source_start': orig_start,
                        'source_end': orig_end,
                        'title': f'{title} - Clip {idx + 1} ({time_label})',
                        'virality_score': 100,
                        'content_title': f"{title} - Part {idx + 1} ",
                        'content_description': f"Part {idx + 1} ({time_label}) from '{title}'! #viral #shorts #clips"
                    })
        elif custom_range is not None:
            start_t = max(0.0, float(custom_range[0]))
            end_t = min(duration, float(custom_range[1])) if float(custom_range[1]) > 0 else duration
            if end_t <= start_t and duration > start_t:
                end_t = duration
            if end_t > start_t:
                orig_start = start_t + active_range_offset
                orig_end = end_t + active_range_offset
                start_min = int(orig_start // 60)
                start_sec_rem = int(orig_start % 60)
                end_min = int(orig_end // 60)
                end_sec_rem = int(orig_end % 60)
                time_label = f"{start_min}:{start_sec_rem:02d} - {end_min}:{end_sec_rem:02d}"
                clip_specs = [{
                    'start': start_t,
                    'end': end_t,
                    'source_start': orig_start,
                    'source_end': orig_end,
                    'title': f'{title} Highlight ({time_label})',
                    'virality_score': 100,
                    'content_title': f"{title} Highlight",
                    'content_description': f"Highlight clip ({time_label}) from '{title}'! #viral #clips"
                }]
        elif target_duration == -1:
            clip_specs = [{
                'start': 0.0,
                'end': duration,
                'source_start': active_range_offset,
                'source_end': duration + active_range_offset,
                'title': 'Full Story Highlight',
                'virality_score': 100,
                'content_title': f"{title} Highlight",
                'content_description': f"Full story highlight of '{title}'! #viral #clips"
            }]
        else:
            if progress_callback: progress_callback("Selecting viral highlights with AI...", 40)
            valid_vid_path = str(video_path) if video_path and Path(video_path).exists() else None

            # Extract YouTube 'Most Replayed' crowd-retention heatmap, topic chapters,
            # top viewer-timestamped viral comments, and a fast preview stream URL for visual inspection!
            video_heatmap = None
            video_chapters = None
            comment_peaks = []
            preview_stream_url = None
            storyboard_spec = None
            hls_audio_url = None
            if not os.path.isfile(url):
                try:
                    yt_info = info if 'info' in locals() and isinstance(info, dict) else self.downloader.get_video_info(url)
                    if isinstance(yt_info, dict):
                        video_heatmap = yt_info.get('heatmap')
                        video_chapters = yt_info.get('chapters')
                        preview_stream_url = self.downloader.pick_fast_preview_stream_url(yt_info)
                        storyboard_spec = self.downloader.pick_storyboard_spec(yt_info)
                        hls_audio_url = self.downloader.pick_fast_hls_audio_url(yt_info)
                        if video_heatmap:
                            print(f"    [VideoProcessor] Loaded YouTube 'Most Replayed' crowd-retention heatmap ({len(video_heatmap)} data points).")
                        if video_chapters:
                            print(f"    [VideoProcessor] Loaded YouTube topic chapters ({len(video_chapters)} chapters).")
                except Exception:
                    pass
                try:
                    if progress_callback: progress_callback("Scanning top audience comments for viral timestamps...", 35)
                    comment_peaks = self.downloader.get_viral_comment_timestamps(url, video_duration=duration, max_comments=80)
                except Exception:
                    pass

            # Intelligent Proportional Virality Scaling:
            # If num_clips is None or <= 0, automatically calculate optimal clip yield based on video duration
            target_n = num_clips
            if target_n is None or target_n <= 0:
                # 1 viral moment per ~180s (3 mins), with minimum 4 and maximum 25
                target_n = max(4, min(25, round(duration / 180)))
                print(f" [Auto Virality]: Video length {duration:.1f}s ({duration/60:.1f}m) -> Auto-discovering top {target_n} viral moments across full video.")

            # Gather previously rejected/deleted or already-generated clip ranges for this video
            # so re-running AI Clipper NEVER repeats the same clips!
            excluded_ranges = []
            try:
                cur_vid_id = self.downloader.get_video_id(url) if not os.path.isfile(url) else ""
                cur_title_norm = (title or "").strip().lower()
                cur_url_norm = (url or "").strip()

                def _matches_current_video(rec_url: str, rec_title: str) -> bool:
                    r_url = (rec_url or "").strip()
                    r_title = (rec_title or "").strip().lower()
                    if cur_vid_id and r_url and cur_vid_id in r_url:
                        return True
                    if cur_url_norm and r_url and cur_url_norm == r_url:
                        return True
                    if cur_title_norm and r_title and cur_title_norm == r_title:
                        return True
                    return False

                # 1. Previously deleted/rejected ranges
                rej_file = OUTPUT_DIR / "metadata" / ".rejected_ranges.json"
                if rej_file.exists():
                    with open(rej_file, 'r', encoding='utf-8') as f_rej:
                        rej_list = json.load(f_rej)
                    if isinstance(rej_list, list):
                        for item in rej_list:
                            if isinstance(item, dict) and _matches_current_video(item.get('source_url', ''), item.get('source_title', '')):
                                st_r = float(item.get('start', 0) or 0)
                                et_r = float(item.get('end', 0) or 0)
                                if et_r > st_r:
                                    excluded_ranges.append((st_r, et_r))

                # 2. Currently existing clips in vault for this video
                for meta_f in OUTPUT_DIR.rglob("*_metadata.json"):
                    try:
                        with open(meta_f, 'r', encoding='utf-8') as fm:
                            mdata = json.load(fm)
                        if isinstance(mdata, dict) and _matches_current_video(mdata.get('source_url', ''), mdata.get('source_title', '')):
                            st_m = float(mdata.get('start', 0) or 0)
                            et_m = float(mdata.get('end', 0) or 0)
                            if et_m > st_m:
                                excluded_ranges.append((st_m, et_m))
                    except Exception:
                        pass

                if excluded_ranges:
                    print(f"    [VideoProcessor] Excluding {len(excluded_ranges)} previously generated/deleted timestamp range(s) so new clips are 100% fresh.")
            except Exception as ex_err:
                print(f"    [VideoProcessor] Excluded ranges check notice: {ex_err}")

            clip_specs = self.ai_selector.select_clips(
                segments,
                duration,
                target_n,
                target_duration,
                topic=topic,
                video_path=valid_vid_path,
                heatmap=video_heatmap,
                chapters=video_chapters,
                video_title=title,
                excluded_ranges=excluded_ranges,
                comment_peaks=comment_peaks,
                stream_url=preview_stream_url,
                storyboard_spec=storyboard_spec,
                hls_audio_url=hls_audio_url,
            )

        if not clip_specs:
            raise ValueError("Could not select any viral clips from this video.")

        # Always guarantee clips are strictly ordered chronologically by video timeline
        clip_specs.sort(key=lambda x: x.get('start', 0.0))

        # Align clip cut points to natural visual shot boundaries
        if video_path and Path(video_path).exists() and not (custom_range or custom_ranges) and target_duration != -1:
            print("    [VideoProcessor] Aligning clip cut boundaries to visual camera transitions...")
            for spec in clip_specs:
                orig_s, orig_e = spec['start'], spec['end']
                new_s, new_e = self.scene_detector.align_clip_boundaries(orig_s, orig_e, video_path=str(video_path), tolerance=0.75)
                # Speech-safe boundary protection: only expand outward to camera cuts, never truncate spoken words
                spec['start'] = min(orig_s, new_s)
                spec['end'] = max(orig_e, new_e)
                spec['duration'] = spec['end'] - spec['start']

        # Determine target export directory safely ("Default" / "Main Library" / "root" -> root directory, not subfolder)
        ROOT_FOLDER_ALIASES = {"default", "default (root)", "default (root folder)", "main library", "root", "all", "."}
        clean_folder_req = str(custom_folder_name).strip() if custom_folder_name else ""
        is_root_folder = (not clean_folder_req) or (clean_folder_req.lower() in ROOT_FOLDER_ALIASES)

        target_dir = OUTPUT_DIR.resolve()
        if output_dir:
            try:
                raw_out = str(output_dir).strip(' \t\r\n"\'')
                if raw_out:
                    base_dir = Path(raw_out).resolve()
                    if not is_root_folder:
                        clean_f = sanitize_windows_filename(clean_folder_req, fallback="")
                        target_dir = (base_dir / clean_f).resolve() if clean_f else base_dir
                    else:
                        target_dir = base_dir
            except Exception:
                target_dir = OUTPUT_DIR.resolve()
        elif not is_root_folder:
            clean_f = sanitize_windows_filename(clean_folder_req, fallback="")
            target_dir = (OUTPUT_DIR / clean_f).resolve() if clean_f else OUTPUT_DIR.resolve()

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            target_dir = OUTPUT_DIR.resolve()
            target_dir.mkdir(parents=True, exist_ok=True)

        if caption_style in self.caption_maker.styles:
            self.caption_maker.selected_style = caption_style

        # Automatic Source Analysis using PyAV / FFprobe
        source_meta = None
        if video_path and Path(video_path).exists():
            try:
                source_meta = self.source_analyzer.analyze(str(video_path))
            except Exception as e:
                print(f"    [VideoProcessor] Source analysis note: {e}")

        src_w = source_meta["width"] if source_meta else 1920
        src_h = source_meta["height"] if source_meta else 1080
        src_fps = source_meta["fps"] if source_meta else 30.0

        # Calculate requested aspect ratio
        ar_str = str(aspect_ratio or "9:16").lower().strip()
        if ar_str in ("original", "source"):
            active_ar = float(src_w) / float(src_h)
        elif ar_str in ("16:9", "landscape"):
            active_ar = 16.0 / 9.0
        elif ar_str in ("1:1", "square"):
            active_ar = 1.0
        elif ar_str in ("4:5", "portrait_4_5"):
            active_ar = 4.0 / 5.0
        elif ":" in ar_str:
            parts = ar_str.split(":")
            try: active_ar = float(parts[0]) / float(parts[1])
            except Exception: active_ar = 9.0 / 16.0
        else:
            active_ar = 9.0 / 16.0

        # Calculate canvas dimensions and final export dimensions based on export resolution and aspect ratio
        res_str = str(export_resolution or quality or "1080p").lower().strip()
        is_8k_export = "8k" in res_str or "4320" in res_str
        is_4k_export = ("4k" in res_str or "2160" in res_str) and not is_8k_export
        is_1440p_export = ("1440" in res_str or "2k" in res_str) and not (is_4k_export or is_8k_export)
        is_720p_export = "720" in res_str

        def _calc_dims(long_edge: int, ar: float):
            if abs(ar - 1.0) < 0.01:
                short_edge = int(round(long_edge * 9.0 / 16.0))
                w, h = short_edge, short_edge
            elif ar < 1.0:
                h = long_edge
                w = int(round(long_edge * ar))
            else:
                w = long_edge
                h = int(round(long_edge / ar))
            if w % 2 != 0: w -= 1
            if h % 2 != 0: h -= 1
            return w, h

        # 1. Determine final output file dimensions (final_w x final_h)
        # Note: H.264 Level 6.2 hardware silicon (Intel Arc QSV, NVIDIA NVENC, AMD AMF, and Windows/mobile hardware decoders)
        # supports up to 3840x2160 / 2160x3840 (4096px max dimension). Keeping 8K Ultra Cinema at the 2160x3840 hardware
        # ceiling with an uncompressed-grade 45 Mbps Cinema Master bitrate allows hardware GPU encoding (~10x faster, <400MB RAM)
        # instead of 7.6 GB RAM software libx264 swap-thrashing.
        if is_8k_export or is_4k_export:
            final_w, final_h = _calc_dims(3840, active_ar)
        elif is_1440p_export:
            final_w, final_h = _calc_dims(2560, active_ar)
        elif is_720p_export:
            final_w, final_h = _calc_dims(1280, active_ar)
        elif res_str in ("original", "source"):
            if abs(active_ar - (src_w / float(src_h))) < 0.01:
                final_w, final_h = src_w, src_h
            elif active_ar < 1.0:
                final_h = min(3840, max(1920, src_h))
                final_w = int(round(final_h * active_ar))
            else:
                final_w = min(3840, max(1920, src_w))
                final_h = int(round(final_w / active_ar))
            if final_w % 2 != 0: final_w -= 1
            if final_h % 2 != 0: final_h -= 1
        else:
            # 1080p FHD
            final_w, final_h = _calc_dims(1920, active_ar)

        # 2. Determine Master Compositing Canvas (target_w x target_h)
        # Compositing at 1440p QHD (1440x2560) for 1440p/4K/8K exports preserves full native 4K vertical crop
        # resolution (1215x2160) without downscaling to 1080p, while keeping Python->FFmpeg rawvideo pipe fast.
        if is_8k_export or is_4k_export or is_1440p_export:
            if use_smart_slicing or src_h >= 1080 or src_w >= 1920:
                target_w, target_h = _calc_dims(2560, active_ar)
            else:
                target_w, target_h = _calc_dims(1920, active_ar)
        elif is_720p_export:
            target_w, target_h = final_w, final_h
        else:
            target_w, target_h = _calc_dims(1920, active_ar)

        print(f"    [VideoProcessor] Master Compositing Canvas: {target_w}x{target_h} -> Final Output: {final_w}x{final_h} (Aspect: {active_ar:.3f}, Export Profile: {res_str})")

        # Build fast multi-threaded FFmpeg C-level Lanczos scaling + broadcast luma detail sharpening
        vf_filters = []
        if (target_w, target_h) != (final_w, final_h):
            vf_filters.append(f"scale={final_w}:{final_h}:flags=lanczos,unsharp=5:5:0.70:5:5:0.0")
        elif is_8k_export or is_4k_export or is_1440p_export or active_ar < 0.85:
            vf_filters.append("unsharp=5:5:0.65:5:5:0.0")

        export_scale_params = ['-vf', ",".join(vf_filters)] if vf_filters else []

        output_files = []
        best_codec, best_preset, ffmpeg_params, thread_count = self.detect_hardware_encoder()
        safe_cpu_threads = str(min(8, max(2, thread_count)))
        if is_8k_export:
            # 8K Ultra Cinema Master Profile (45 Mbps peak / QP 15 hardware-accelerated master)
            if best_codec == 'h264_qsv':
                ffmpeg_params = ['-pix_fmt', 'nv12', '-b:v', '40M', '-maxrate', '55M', '-bufsize', '80M', '-global_quality', '15', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_nvenc':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '40M', '-maxrate', '55M', '-bufsize', '80M', '-cq', '15', '-rc', 'vbr', '-preset', 'p4', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_amf':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '40M', '-maxrate', '55M', '-bufsize', '80M', '-rc', 'cqp', '-qp_i', '15', '-qp_p', '15', '-quality', 'quality', '-movflags', '+faststart', *export_scale_params]
            else:
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-threads', safe_cpu_threads, '-rc-lookahead', '12', '-crf', '15', '-maxrate', '50M', '-bufsize', '75M', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]
        elif is_4k_export:
            if best_codec == 'h264_qsv':
                ffmpeg_params = ['-pix_fmt', 'nv12', '-b:v', '28M', '-maxrate', '40M', '-bufsize', '60M', '-global_quality', '17', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_nvenc':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '28M', '-maxrate', '40M', '-bufsize', '60M', '-cq', '17', '-rc', 'vbr', '-preset', 'p4', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_amf':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '28M', '-maxrate', '40M', '-bufsize', '60M', '-rc', 'cqp', '-qp_i', '17', '-qp_p', '17', '-quality', 'quality', '-movflags', '+faststart', *export_scale_params]
            else:
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-threads', safe_cpu_threads, '-rc-lookahead', '12', '-crf', '16', '-maxrate', '40M', '-bufsize', '60M', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]
        elif is_1440p_export:
            if best_codec == 'h264_qsv':
                ffmpeg_params = ['-pix_fmt', 'nv12', '-b:v', '14M', '-maxrate', '20M', '-bufsize', '28M', '-global_quality', '18', '-preset', 'fast', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_nvenc':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '14M', '-maxrate', '20M', '-bufsize', '28M', '-cq', '18', '-rc', 'vbr', '-preset', 'p4', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_amf':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '14M', '-maxrate', '20M', '-bufsize', '28M', '-rc', 'cqp', '-qp_i', '18', '-qp_p', '18', '-quality', 'quality', '-movflags', '+faststart', *export_scale_params]
            else:
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-threads', safe_cpu_threads, '-rc-lookahead', '15', '-crf', '18', '-maxrate', '20M', '-bufsize', '28M', '-preset', 'veryfast', '-movflags', '+faststart', *export_scale_params]
        elif not is_720p_export:
            # 1080p FHD high-clarity profile
            if best_codec == 'h264_qsv':
                ffmpeg_params = ['-pix_fmt', 'nv12', '-b:v', '12M', '-maxrate', '16M', '-bufsize', '24M', '-global_quality', '18', '-preset', 'fast', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_nvenc':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '12M', '-maxrate', '16M', '-bufsize', '24M', '-cq', '18', '-rc', 'vbr', '-preset', 'p4', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_amf':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '12M', '-maxrate', '16M', '-bufsize', '24M', '-rc', 'cqp', '-qp_i', '18', '-qp_p', '18', '-quality', 'quality', '-movflags', '+faststart', *export_scale_params]
            else:
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-threads', safe_cpu_threads, '-rc-lookahead', '15', '-crf', '18', '-maxrate', '16M', '-bufsize', '24M', '-preset', 'veryfast', '-movflags', '+faststart', *export_scale_params]
        else:
            # 720p HD standard profile
            if best_codec == 'h264_qsv':
                ffmpeg_params = ['-pix_fmt', 'nv12', '-b:v', '6M', '-maxrate', '9M', '-bufsize', '14M', '-global_quality', '20', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_nvenc':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '6M', '-maxrate', '9M', '-bufsize', '14M', '-cq', '20', '-rc', 'vbr', '-preset', 'p4', '-movflags', '+faststart', *export_scale_params]
            elif best_codec == 'h264_amf':
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-b:v', '6M', '-maxrate', '9M', '-bufsize', '14M', '-rc', 'cqp', '-qp_i', '20', '-qp_p', '20', '-quality', 'speed', '-movflags', '+faststart', *export_scale_params]
            else:
                ffmpeg_params = ['-pix_fmt', 'yuv420p', '-threads', safe_cpu_threads, '-rc-lookahead', '15', '-crf', '20', '-maxrate', '9M', '-bufsize', '14M', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]

        print(f"\n Processing {len(clip_specs)} viral clips (Saving to: {target_dir})...")

        last_clip_error = None
        prefetch_executor = None
        prefetch_futures = {}

        if use_smart_slicing and len(clip_specs) > 1:
            from concurrent.futures import ThreadPoolExecutor
            prefetch_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="SlicePrefetch")

            def _prefetch_slice(c_idx, c_info):
                c_start = c_info['start']
                c_end = c_info['end']
                try:
                    return self.downloader.download_slice(url, c_start, c_end, quality=res_str, progress_callback=None)
                except Exception:
                    fallback_q = "4k" if is_8k_export else ("1080p" if is_4k_export else "720p")
                    return self.downloader.download_slice(url, c_start, c_end, quality=fallback_q, progress_callback=None)

            # Prime the initial 2 slices into the background prefetch pipeline
            for prime_idx in range(1, min(len(clip_specs) + 1, 3)):
                prefetch_futures[prime_idx] = prefetch_executor.submit(_prefetch_slice, prime_idx, clip_specs[prime_idx - 1])

        for i, clip_info in enumerate(clip_specs, 1):
            # Prime lookahead slice (i + 2) in background while current clip renders
            if prefetch_executor and (i + 2) <= len(clip_specs):
                ahead_idx = i + 2
                if ahead_idx not in prefetch_futures:
                    prefetch_futures[ahead_idx] = prefetch_executor.submit(_prefetch_slice, ahead_idx, clip_specs[ahead_idx - 1])
            start = clip_info['start']
            end = clip_info['end']
            title_text = clip_info.get('title', f'Clip {i}')
            virality_score = clip_info.get('virality_score', 95)
            print(f"\n Clip {i}/{len(clip_specs)}: {title_text} ({start:.1f}s - {end:.1f}s)")

            clips_to_close = []
            slice_to_cleanup = None
            try:
                clip_share = 58.0 / max(1, len(clip_specs))
                clip_base_pct = 40.0 + (i - 1) * clip_share
                if use_smart_slicing:
                    if progress_callback:
                        progress_callback(f"Preparing clip {i}/{len(clip_specs)} slice ({start:.0f}s-{end:.0f}s)...", min(98, int(clip_base_pct + 0.15 * clip_share)))
                    
                    if i in prefetch_futures:
                        try:
                            slice_to_cleanup = prefetch_futures[i].result(timeout=120)
                            print(f"    [VideoProcessor] Instant slice hit for clip {i} (pre-fetched in background)")
                        except Exception as pref_err:
                            print(f"    [VideoProcessor] Background prefetch note for clip {i} ({pref_err}). Falling back to direct download...")
                            slice_to_cleanup = None
                        finally:
                            prefetch_futures.pop(i, None)

                    if not slice_to_cleanup or not Path(slice_to_cleanup).exists():
                        try:
                            slice_to_cleanup = self.downloader.download_slice(url, start, end, quality=res_str, progress_callback=progress_callback)
                        except Exception as slice_err:
                            print(f"     Smart slice download note ({slice_err}). Attempting resilient high-res fallback for clip {i}...")
                            try:
                                fallback_q = "4k" if is_8k_export else ("1080p" if is_4k_export else "720p")
                                slice_to_cleanup = self.downloader.download_slice(url, start, end, quality=fallback_q, progress_callback=progress_callback)
                            except Exception as retry_err:
                                print(f"     [VideoProcessor] Warning: Could not download slice for clip {i} ({retry_err}). Skipping this clip.")
                                last_clip_error = str(retry_err)
                                continue

                    video = VideoFileClip(str(slice_to_cleanup))
                    clips_to_close.append(video)
                    clip = video
                else:
                    video = VideoFileClip(str(video_path))
                    clips_to_close.append(video)
                    if audio_path:
                        a_clip = AudioFileClip(str(audio_path))
                        video = video.set_audio(a_clip)
                        clips_to_close.append(a_clip)
                    start = max(0.0, min(video.duration, start))
                    end = max(start, min(video.duration, end))
                    clip = video.subclip(start, end)

                if clip.audio is not None:
                    try:
                        from moviepy.audio.fx.all import audio_normalize
                        clip = clip.set_audio(audio_normalize(clip.audio))
                    except Exception:
                        pass
                clips_to_close.append(clip)

                # High-speed visual scene cut detection to synchronize virtual camera cuts
                detected_scene_cuts = []
                try:
                    target_media_file = None
                    scan_st = 0.0
                    scan_et = clip.duration
                    if use_smart_slicing and slice_to_cleanup and Path(slice_to_cleanup).exists():
                        target_media_file = str(slice_to_cleanup)
                    elif 'video_path' in locals() and video_path and Path(video_path).exists():
                        target_media_file = str(video_path)
                        scan_st = start
                        scan_et = end

                    if target_media_file:
                        raw_cuts = self.scene_detector.detect_cuts(target_media_file, start_time=scan_st, end_time=scan_et)
                        if scan_st > 0.0:
                            detected_scene_cuts = [round(c - scan_st, 2) for c in raw_cuts if 0.0 <= (c - scan_st) <= clip.duration]
                        else:
                            detected_scene_cuts = [round(c, 2) for c in raw_cuts if 0.0 <= c <= clip.duration]
                        if detected_scene_cuts:
                            print(f"    [VideoProcessor] Visual scene detector identified {len(detected_scene_cuts)} camera cuts: {detected_scene_cuts}")
                except Exception as sc_err:
                    print(f"    [VideoProcessor] Scene detector probe notice: {sc_err}")

                # 1. Apply Layout Composition (intelligent auto-reframe, adaptive crop, multi-person framing)
                clip = self.layout_compositor.compose_layout(
                    clip, layout, target_w, target_h,
                    custom_crop_boxes=custom_crop_boxes,
                    camera_style=camera_style,
                    enable_face_tracker=enable_face_tracker,
                    clips_to_close=clips_to_close,
                    gameplay_bg_video=gameplay_bg_video,
                    adaptive_crop=adaptive_crop,
                    max_digital_zoom=max_digital_zoom,
                    min_crop_margin=min_crop_margin,
                    diagnostic_mode=diagnostic_mode,
                    aspect_ratio=active_ar,
                    scene_cut_times=detected_scene_cuts
                )

                # Optional AI Super-Resolution Enhancement
                if enable_super_resolution:
                    print(f"    [VideoProcessor] Applying AI Super-Resolution detail enhancement to {target_w}x{target_h}...")
                    def super_res_frame(frame):
                        return self.super_res_engine.upscale_frame_opencv(frame, target_w, target_h)
                    clip = clip.fl_image(super_res_frame)
                    clips_to_close.append(clip)

                # 2. Apply Color Grading LUT
                if filter_profile and filter_profile != 'default':
                    clip = self.color_grader.apply_profile(clip, filter_profile)
                    clips_to_close.append(clip)

                # Deep copy words for this clip to avoid mutating global words in-place across multiple clips
                import copy
                clip_fallback_words = copy.deepcopy(words) if words else []

                # 3. Dynamic anti-ContentID bypass (Fast C-Level Visual & Acoustic Fingerprint Disruption)
                # Uses zero-blur horizontal matrix mirror + 1.04x tempo shift without redundant Python frame re-interpolation
                if yt_bypass:
                    from moviepy.video.fx.mirror_x import mirror_x
                    from moviepy.video.fx.speedx import speedx
                    
                    # 1. Flip horizontally (C-pointer matrix inversion, zero overhead and zero pixel blur)
                    clip = mirror_x(clip)
                    # 2. Slight tempo shift (1.04x)
                    clip = speedx(clip, 1.04)
                    clips_to_close.append(clip)
                    if clip_fallback_words:
                        for w_info in clip_fallback_words:
                            w_info['start'] /= 1.04
                            w_info['end'] /= 1.04

                # 4. Add Word-by-Word Animated Typography BEFORE background music (ensures clean speech transcription)
                is_none_style = self.caption_maker.styles.get(self.caption_maker.selected_style, {}).get('no_captions', False)
                if add_captions and not is_none_style:
                    # Sliced words from pre-computed video transcript (Instant 0.001s, preserves full millisecond timing)
                    words_in_range = [
                        w for w in clip_fallback_words
                        if (start - 0.5) <= w.get('start', 0.0) <= (end + 0.5)
                    ] if clip_fallback_words else []

                    clip_words = []
                    # ONLY re-transcribe if no pre-computed words exist for the video and clip has audio
                    if not words_in_range and not clip_fallback_words and clip.audio is not None:
                        clip_audio_tmp = None
                        try:
                            clip_audio_tmp = self.temp_dir / f"clip_audio_{i}_{int(time.time()*1000)}.wav"
                            clip.audio.write_audiofile(
                                str(clip_audio_tmp),
                                fps=16000,
                                nbytes=2,
                                codec='pcm_s16le',
                                logger=None
                            )
                            c_words, _, _ = self.transcriber.transcribe(
                                str(clip_audio_tmp),
                                language=lang_hint,
                                api_key=self.api_key,
                                ai_engine=self.ai_engine
                            )
                            if c_words:
                                clip_words = c_words
                                print(f"     Direct clean clip Whisper captured {len(clip_words)} words with millisecond precision!")
                        except Exception as clip_tr_err:
                            print(f"     Direct clip transcription note: {clip_tr_err}")
                        finally:
                            if clip_audio_tmp and clip_audio_tmp.exists():
                                try: clip_audio_tmp.unlink()
                                except Exception: pass

                    # Determine final words and offset
                    if words_in_range:
                        final_words = words_in_range
                        offset_time = start
                    elif clip_words:
                        final_words = clip_words
                        offset_time = 0.0
                    else:
                        final_words = []
                        offset_time = 0.0

                    if final_words:
                        ai_hook_text = clip_info.get('hook_title', hook_text)
                        active_cap_y = caption_y_pct
                        if layout in ("podcast_split", "split_podcast") and (active_cap_y is None or active_cap_y >= 0.58 or active_cap_y <= 0.42):
                            active_cap_y = 0.50
                        elif layout in ("square_blur", "expanded_blur", "portrait_blur", "1:1_blur") and (active_cap_y is None or active_cap_y >= 0.65):
                            active_cap_y = 0.58
                        clip = self.caption_maker.add_captions(
                            clip, final_words, offset_time, layout=layout,
                            hook_text=ai_hook_text, auto_sfx=auto_sfx, caption_y_pct=active_cap_y
                        )
                        clips_to_close.append(clip)

                # 5. Background music with auto-ducking (Composited after captions are applied)
                if add_bg_music and not movie_recap:
                    from config import MUSIC_DIR, ENGINE_DIR
                    bg_track = None
                    if bg_music_file:
                        clean_bg = str(bg_music_file).replace("local:///", "").replace("local://", "").replace("file:///", "").replace("file://", "")
                        if "http://127.0.0.1:8000/music/" in clean_bg:
                            clean_bg = clean_bg.split("/music/")[-1]
                        
                        p = Path(clean_bg)
                        if p.exists():
                            bg_track = p
                        elif (MUSIC_DIR / p.name).exists():
                            bg_track = MUSIC_DIR / p.name
                        elif (ENGINE_DIR / "bg_music" / p.name).exists():
                            bg_track = ENGINE_DIR / "bg_music" / p.name

                    if not bg_track or not bg_track.exists():
                        bg_tracks = (
                            list(MUSIC_DIR.glob("*.mp3")) + list(MUSIC_DIR.glob("*.wav")) + list(MUSIC_DIR.glob("*.m4a")) +
                            list((ENGINE_DIR / "bg_music").glob("*.mp3")) + list((ENGINE_DIR / "bg_music").glob("*.wav")) +
                            list(Path("./bg_music").glob("*.mp3"))
                        )
                        if bg_tracks:
                            bg_track = random.choice(bg_tracks)

                    if bg_track and bg_track.exists():
                        try:
                            # Audible & balanced volume: 0.18-0.35 ducked under voice, 0.70 when no voice
                            base_vol = bg_music_vol if bg_music_vol > 0 else 0.25
                            target_vol = max(0.15, min(0.40, base_vol * 1.3)) if clip.audio else base_vol
                            bg_m = AudioFileClip(str(bg_track)).volumex(target_vol)
                            from moviepy.audio.fx.audio_loop import audio_loop
                            bg_m_looped = audio_loop(bg_m, duration=clip.duration)
                            clips_to_close.extend([bg_m, bg_m_looped])
                            if clip.audio:
                                from moviepy.editor import CompositeAudioClip
                                vocal_boost = clip.audio.volumex(1.20)
                                clip = clip.set_audio(CompositeAudioClip([vocal_boost, bg_m_looped]))
                            else:
                                clip = clip.set_audio(bg_m_looped)
                            print(f"     Added background music track: {bg_track.name} (Vol: {round(target_vol, 2)})")
                        except Exception as bg_err:
                            print(f"     Background music note: {bg_err}")

                # Export file
                if custom_file_name:
                    clean_custom = sanitize_windows_filename(custom_file_name, fallback="clip")
                    name_prefix = clean_custom if len(clip_specs) == 1 else f"{clean_custom}_{i}"
                    filename = f"{name_prefix}.mp4"
                else:
                    clean_highlight = sanitize_windows_filename(title_text, fallback=f"clip_{i}")[:40].rstrip('. ')
                    filename = f"{clean_highlight}.mp4"
                    if (target_dir / filename).exists():
                        filename = f"{clean_highlight}_{i}.mp4"
                output_path = (target_dir / filename).resolve()

                from proglog import ProgressBarLogger
                class MyBarLogger(ProgressBarLogger):
                    def __init__(self, p_cb, c_idx, total_c, cancel_evt=None):
                        super().__init__()
                        self.p_cb = p_cb
                        self.c_idx = c_idx
                        self.total_c = total_c
                        self.cancel_evt = cancel_evt
                        self.last_pct = -100
                        self.current_bar_title = None

                    def bars_callback(self, bar, attr, value, old_value=None):
                        if self.cancel_evt and self.cancel_evt.is_set():
                            raise InterruptedError("Rendering stopped by user")
                        if attr == 'index' and self.p_cb:
                            bar_title = self.bars[bar].get('title', '')
                            # When MoviePy moves from video to audio, it changes the bar title
                            if self.current_bar_title != bar_title:
                                self.current_bar_title = bar_title
                                self.last_pct = -100  # Reset for new phase

                            total = self.bars[bar].get('total', 1)
                            if total > 0:
                                pct = int((value / total) * 100)
                                if pct - self.last_pct >= 3 or pct == 100:
                                    self.last_pct = pct
                                    
                                    # Visual scaling: 0-80% for video, 80-99% for audio
                                    is_audio = 'chunk' in bar_title.lower() or 'audio' in bar_title.lower()
                                    sub_pct = 80 + (pct * 0.19) if is_audio else (pct * 0.8)
                                    phase_name = "Audio" if is_audio else "Video"

                                    clip_share = 58.0 / max(1, self.total_c)
                                    clip_base = 40.0 + (self.c_idx - 1) * clip_share
                                    is_audio = 'chunk' in bar_title.lower() or 'audio' in bar_title.lower()
                                    sub_share = (0.80 + (pct * 0.20)) if is_audio else (0.25 + (pct * 0.55))
                                    overall_pct = min(98, int(clip_base + (sub_share / 100.0 * clip_share * 100.0)))
                                    self.p_cb(f"Rendering {phase_name} {self.c_idx}/{self.total_c} ({pct}%)...", overall_pct)

                my_logger = MyBarLogger(progress_callback, i, len(clip_specs), cancel_event) if progress_callback else None
                # Cap social shorts rendering to 30 FPS for instant turnaround (TikTok/Shorts/Reels stream at 30 FPS)
                render_fps = min(30, int(src_fps)) if src_fps > 0 else 30

                if cancel_event and cancel_event.is_set():
                    print(" Processing cancelled by user.")
                    break

                # Fail-safe Audio Track Recovery: Guarantee audio is present before final rendering
                if clip.audio is None:
                    print("     Notice: Clip audio object was missing. Recovering original audio track from source...")
                    try:
                        if use_smart_slicing and slice_to_cleanup and slice_to_cleanup.exists():
                            src_audio = AudioFileClip(str(slice_to_cleanup))
                            clips_to_close.append(src_audio)
                            clip = clip.set_audio(src_audio)
                        elif video_path and Path(video_path).exists():
                            src_audio = AudioFileClip(str(video_path)).subclip(start, end)
                            clips_to_close.append(src_audio)
                            clip = clip.set_audio(src_audio)
                    except Exception as recovery_err:
                        print(f"     Audio recovery note: {recovery_err}")

                safe_temp_audio = str((self.temp_dir / f'temp_audio_{i}_{os.getpid()}_{int(time.time())}.m4a').resolve())

                try:
                    clip.write_videofile(
                        str(output_path),
                        codec=best_codec,
                        audio_codec='aac' if clip.audio else None,
                        audio=True if clip.audio else False,
                        preset=best_preset,
                        fps=render_fps,
                        ffmpeg_params=ffmpeg_params,
                        verbose=False,
                        logger=my_logger,
                        temp_audiofile=safe_temp_audio if clip.audio else None,
                        remove_temp=True,
                        threads=thread_count
                    )
                except Exception as hw_enc_err:
                    if best_codec != 'libx264':
                        print(f"    [VideoProcessor] Hardware encoder '{best_codec}' encountered error: {hw_enc_err}")
                        print(f"    [VideoProcessor] Automatically recovering: re-rendering with multi-threaded CPU encoder (libx264)...")
                        if output_path.exists():
                            try: output_path.unlink()
                            except Exception: pass

                        cpu_fallback_params = ['-pix_fmt', 'yuv420p', '-threads', safe_cpu_threads, '-rc-lookahead', '12', '-crf', '20', '-maxrate', '14M', '-bufsize', '20M', '-preset', 'ultrafast', '-movflags', '+faststart', *export_scale_params]
                        clip.write_videofile(
                            str(output_path),
                            codec='libx264',
                            audio_codec='aac' if clip.audio else None,
                            audio=True if clip.audio else False,
                            preset='superfast',
                            fps=render_fps,
                            ffmpeg_params=cpu_fallback_params,
                            verbose=False,
                            logger=my_logger,
                            temp_audiofile=safe_temp_audio if clip.audio else None,
                            remove_temp=True,
                            threads=int(safe_cpu_threads)
                        )
                    else:
                        raise hw_enc_err
                output_files.append(str(output_path))
                print(f"    [VideoProcessor] Saved: {filename} ({render_fps} FPS)")
                if progress_callback:
                    clip_share = 58.0 / max(1, len(clip_specs))
                    final_pct = min(98, int(40.0 + (i * clip_share)))
                    progress_callback(f"Finalized Clip {i}/{len(clip_specs)}", final_pct)

                # Save structured JSON and legacy text metadata files.
                # These paths are resolved OUTSIDE the try so the thumbnail block further down can
                # always reference them: a metadata failure used to leave `metadata_dir` unbound,
                # and the resulting NameError was swallowed, silently skipping EVERY thumbnail for
                # the whole run (the `'clean_title' in locals()` guard also leaked a previous
                # iteration's title).
                metadata_dir = (target_dir / "metadata").resolve()
                clean_title = clip_info.get('content_title', title_text)
                try:
                    metadata_dir.mkdir(parents=True, exist_ok=True)
                    clean_desc = clip_info.get('content_description', '')
                    curation_reason = clip_info.get('reason', '')
                    sub_scores = clip_info.get('sub_scores', {})
                    hook_type = clip_info.get('hook_type', 'General Highlight')

                    # 1. Structured JSON metadata for high-fidelity UI rendering
                    json_meta_path = (metadata_dir / f"{output_path.stem}_metadata.json").resolve()
                    trans_conf = clip_info.get('clarity_score') or self.transcriber.get_last_confidence()
                    clip_cat = clip_info.get('category')
                    if not clip_cat:
                        clip_cat, niche_tags = self.ai_selector.classify_clip_category(clean_title, f"{curation_reason} {clean_desc}", title)
                        if not clean_desc or "#shorts #viral #reels #clips" in clean_desc:
                            clean_desc = f"{clean_title} - Must-watch {clip_cat} highlight! {niche_tags}"
                    json_data = {
                        "title": clean_title,
                        "category": clip_cat,
                        "description": clean_desc,
                        "virality_score": int(virality_score),
                        "sub_scores": sub_scores,
                        "hook_type": hook_type,
                        "reason": curation_reason,
                        "transcription_confidence": int(trans_conf),
                        "start": float(clip_info.get('source_start', start)),
                        "end": float(clip_info.get('source_end', end)),
                        "duration": round(float(clip.duration), 2),
                        "source_title": title,
                        "source_url": url if not os.path.isfile(url) else "",
                        "clip_index": i,
                        "total_clips": len(clip_specs),
                        "created_at": time.time()
                    }
                    with open(json_meta_path, 'w', encoding='utf-8') as f_json:
                        json.dump(json_data, f_json, indent=2)

                    # 2. Legacy text metadata for clipboard & external editors
                    clean_stem = output_path.stem
                    metadata_path = (metadata_dir / f"clip_{i}_{virality_score}pts_{clean_stem}_metadata.txt").resolve()
                    with open(metadata_path, 'w', encoding='utf-8') as f_meta:
                        f_meta.write(f"Catchy Title:\n{clean_title}\n\n")
                        f_meta.write(f"Description & Hashtags:\n{clean_desc}\n\n")
                        if curation_reason:
                            f_meta.write(f"AI Curation Analysis:\n{curation_reason}\n")
                except Exception as meta_err:
                    print(f"    [VideoProcessor] Metadata save notice: {meta_err}")

                # Auto-generate viral 9:16 portrait thumbnail with Arial Black typography
                try:
                    from services.thumbnail_generator import ThumbnailGenerator
                    thumb_gen = ThumbnailGenerator(self.face_tracker)
                    thumb_target = target_dir / f"{output_path.stem}_thumbnail.jpg"
                    hook_t = clip_info.get('hook_text', '') or hook_text or ''
                    clean_t = clean_title  # always bound - resolved above, outside the metadata try
                    thumb_gen.generate_thumbnail(
                        str(output_path),
                        output_path=str(thumb_target),
                        hook_text=hook_t,
                        title=clean_t
                    )
                    # Mirror thumbnail into metadata directory
                    meta_thumb = metadata_dir / f"{output_path.stem}_thumbnail.jpg"
                    if thumb_target.exists() and not meta_thumb.exists():
                        import shutil
                        shutil.copy2(str(thumb_target), str(meta_thumb))
                except Exception as thumb_err:
                    print(f"    [VideoProcessor] Thumbnail generation note: {thumb_err}")

            except Exception as e:
                print(f"    [VideoProcessor] Error processing clip {i}: {e}")
                import traceback
                traceback.print_exc()
                last_clip_error = str(e)
                continue
            finally:
                for c in clips_to_close:
                    try:
                        c.make_frame = None
                        c.audio = None
                        c.close()
                    except Exception:
                        pass
                clips_to_close.clear()
                try:
                    if 'clip' in locals() and clip:
                        clip.make_frame = None
                        clip.audio = None
                        clip.close()
                except Exception:
                    pass
                if slice_to_cleanup and slice_to_cleanup.exists():
                    try:
                        slice_to_cleanup.unlink()
                    except Exception:
                        pass
                gc.collect()

        if prefetch_executor:
            try:
                prefetch_executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            for leftover_future in list(prefetch_futures.values()):
                try:
                    if leftover_future.done() and not leftover_future.cancelled():
                        leftover_p = leftover_future.result()
                        if leftover_p and Path(leftover_p).exists():
                            Path(leftover_p).unlink(missing_ok=True)
                except Exception:
                    pass
            prefetch_futures.clear()

        self.face_tracker.close()
        self.caption_maker.font_cache.clear()
        # Clean up any downloaded temp audio/video files inside TEMP_DIR
        for tmp_candidate in (audio_path, video_path):
            if tmp_candidate:
                try:
                    p_cand = Path(tmp_candidate).resolve()
                    if p_cand.exists() and str(TEMP_DIR.resolve()).lower() in str(p_cand).lower():
                        p_cand.unlink(missing_ok=True)
                except Exception:
                    pass
        # Only this task's temp dir is removed - never another running task's files.
        cleanup_task_temp_dir(self.temp_dir)
        try:
            from services.system_guard import SystemGuard
            SystemGuard.reclaim_memory()
        except Exception:
            pass

        # Restore normal process priority
        try:
            import psutil
            psutil.Process().nice(psutil.NORMAL_PRIORITY_CLASS)
        except Exception:
            pass

        if not output_files and clip_specs:
            err_detail = f": {last_clip_error}" if last_clip_error else ""
            raise RuntimeError(f"No clips could be successfully rendered{err_detail}. Please verify your video source and rendering settings.")

        return output_files, title, str(target_dir.resolve())

    @staticmethod
    def apply_dynamic_punch_ins(clip, words, clip_start_time=0.0, punch_scale=1.12):
        """
        Applies subtle 1.10x - 1.12x camera punch-ins on punchlines / high-energy sentences
        to maximize viewer retention and create professional visual rhythm.
        """
        if not words or clip.duration < 3.0:
            return clip

        import numpy as np
        w, h = clip.size

        from styles.caption_styles import HIGHLIGHT_KEYWORDS

        punch_windows = []
        for word in words:
            w_text = word.get('word', '').upper().strip(".,!?:;\"'()[]{}")
            if any(k.upper() in w_text for k in HIGHLIGHT_KEYWORDS):
                rel_start = max(0.0, word.get('start', 0.0) - clip_start_time)
                rel_end = min(clip.duration, max(rel_start + 1.2, word.get('end', 0.0) - clip_start_time + 0.8))
                if rel_end > rel_start and rel_start < clip.duration:
                    punch_windows.append((rel_start, rel_end))

        if not punch_windows:
            return clip

        merged = []
        for start, end in sorted(punch_windows, key=lambda x: x[0]):
            if merged and start <= merged[-1][1] + 0.3:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))

        crop_w = int(w / punch_scale)
        crop_h = int(h / punch_scale)
        if crop_w % 2 != 0: crop_w -= 1
        if crop_h % 2 != 0: crop_h -= 1
        x1 = (w - crop_w) // 2
        y1 = (h - crop_h) // 2

        def zoom_frame(gf, t):
            frame = gf(t)
            is_punch = any(start <= t <= end for start, end in merged)
            if is_punch:
                try:
                    import cv2
                    cropped = frame[y1:y1 + crop_h, x1:x1 + crop_w]
                    return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_LINEAR)
                except Exception:
                    return frame
            return frame

        return clip.fl(zoom_frame)

    def re_render_clip(self, clip_path: str, words: list, caption_style: str = "capcut_yellow", caption_y_pct: float = 0.63, dynamic_punch_in: bool = True):
        """
        Re-renders an existing clip with updated words/captions and dynamic framing
        in seconds without needing to re-download the source video!
        """
        # ── Commercial license gate (same rule as process_video)
        if require_render_license is not None:
            require_render_license()

        from moviepy.editor import VideoFileClip
        from pathlib import Path
        import time
        import os

        src_path = Path(clip_path).resolve()
        if not src_path.exists():
            raise FileNotFoundError(f"Clip not found: {clip_path}")

        video = VideoFileClip(str(src_path))
        w, h = video.size

        if caption_style in self.caption_maker.styles:
            self.caption_maker.selected_style = caption_style

        processed = video
        if dynamic_punch_in and words:
            processed = self.apply_dynamic_punch_ins(processed, words, clip_start_time=0.0)

        if words:
            processed = self.caption_maker.add_captions(
                processed,
                words=words,
                clip_start_time=0.0,
                layout="vertical_crop",
                caption_y_pct=caption_y_pct
            )

        out_stem = src_path.stem
        if not out_stem.endswith("_custom"):
            out_name = f"{out_stem}_custom.mp4"
        else:
            out_name = f"{out_stem}_{int(time.time())}.mp4"
        out_path = (src_path.parent / out_name).resolve()

        best_codec, best_preset, ffmpeg_params, thread_count = self.detect_hardware_encoder()
        safe_temp_audio = str((self.temp_dir / f're_render_audio_{os.getpid()}_{int(time.time())}.m4a').resolve())

        processed.write_videofile(
            str(out_path),
            codec=best_codec,
            preset=best_preset,
            ffmpeg_params=ffmpeg_params,
            threads=thread_count,
            audio_codec='aac',
            temp_audiofile=safe_temp_audio,
            remove_temp=True,
            logger=None
        )

        video.close()
        processed.close()

        size_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
        return {
            "status": "success",
            "path": str(out_path),
            "filename": out_path.name,
            "size_mb": size_mb
        }
