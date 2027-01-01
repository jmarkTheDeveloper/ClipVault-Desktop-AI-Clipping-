import React, { useState, useRef, useEffect } from "react";
import { Rnd } from "react-rnd";
import {
  Sparkles,
  RefreshCw,
  Gamepad2,
  Mic,
  Film,
  ArrowUpDown,
  Play,
  Pause,
  RotateCcw,
  RotateCw,
  Clock,
  Pin,
  Flag,
} from "lucide-react";
import type { CropBox } from "./types";
import { extractYouTubeId } from "./types";

interface CropEditorModalProps {
  isOpen: boolean;
  onClose: () => void;
  activeVideoUrl: string;
  ytUrl?: string;
  cropTop: CropBox;
  setCropTop: React.Dispatch<React.SetStateAction<CropBox>>;
  cropBottom: CropBox;
  setCropBottom: React.Dispatch<React.SetStateAction<CropBox>>;
  splitRatio?: number;
  setSplitRatio?: (ratio: number) => void;
  aspectRatio?: string;
  mediaDuration?: number;
  durationMode?: string;
  setDurationMode?: (mode: string) => void;
  startTs?: string;
  setStartTs?: (ts: string) => void;
  endTs?: string;
  setEndTs?: (ts: string) => void;
  currentTime?: number;
  setCurrentTime?: (t: number) => void;
  isPlaying?: boolean;
  setIsPlaying?: React.Dispatch<React.SetStateAction<boolean>>;
  isMuted?: boolean;
  setIsMuted?: (m: boolean) => void;
}

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds < 0 || !isFinite(seconds)) return "00:00";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) {
    return `${h.toString().padStart(2, "0")}:${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
  }
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

export const CropEditorModal: React.FC<CropEditorModalProps> = ({
  isOpen,
  onClose,
  activeVideoUrl,
  ytUrl = "",
  cropTop,
  setCropTop,
  cropBottom,
  setCropBottom,
  splitRatio = 50,
  setSplitRatio,
  aspectRatio = "9:16",
  mediaDuration = 0,
  durationMode,
  setDurationMode,
  startTs = "",
  setStartTs,
  endTs = "",
  setEndTs,
  currentTime = 0,
  setCurrentTime,
  isPlaying = true,
  setIsPlaying,
  isMuted = false,
}) => {
  const youtubeId = extractYouTubeId(ytUrl);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const isDraggingRef = useRef<boolean>(false);
  const [dragTime, setDragTime] = useState<number | null>(null);
  const [isBuffering, setIsBuffering] = useState(false);
  const [sourceAr, setSourceAr] = useState<number>(16 / 9);

  // Zero-duplicate-stream 60 FPS canvas mirror: reads live decoded frames directly from PhonePreview's
  // single master <video> so Visual Crop Editor opens in 0ms with ZERO 'Buffering video...' cache lock!
  useEffect(() => {
    if (!isOpen || !activeVideoUrl) return;
    let rafId = 0;
    let running = true;

    const findMasterVideo = (): HTMLVideoElement | null => {
      const tagged = document.querySelector('video[data-master-preview="true"]') as HTMLVideoElement | null;
      if (tagged) return tagged;
      const all = Array.from(document.querySelectorAll("video")) as HTMLVideoElement[];
      return all.find((v) => v.getAttribute("data-background") !== "true") || null;
    };

    const drawLoop = () => {
      if (!running) return;
      const vid = findMasterVideo();
      const cvs = canvasRef.current;
      if (vid && cvs && vid.readyState >= 2 && vid.videoWidth > 0 && vid.videoHeight > 0) {
        const dpr = window.devicePixelRatio || 1;
        const dw = Math.round(456 * dpr);
        const dh = Math.round(256 * dpr);
        if (cvs.width !== dw || cvs.height !== dh) {
          cvs.width = dw;
          cvs.height = dh;
        }
        const ctx = cvs.getContext("2d");
        if (ctx) {
          ctx.drawImage(vid, 0, 0, vid.videoWidth, vid.videoHeight, 0, 0, dw, dh);
        }
        const detectedAr = vid.videoWidth / vid.videoHeight;
        if (isFinite(detectedAr) && detectedAr > 0.2 && detectedAr < 5) {
          setSourceAr((prev) => (Math.abs(prev - detectedAr) > 0.01 ? detectedAr : prev));
        }
        setIsBuffering((prev) => (prev ? false : prev));
      } else if (vid && vid.readyState < 2) {
        setIsBuffering((prev) => (!prev ? true : prev));
      }
      rafId = requestAnimationFrame(drawLoop);
    };

    rafId = requestAnimationFrame(drawLoop);
    return () => {
      running = false;
      cancelAnimationFrame(rafId);
    };
  }, [isOpen, activeVideoUrl]);

  // This early return MUST stay below every hook in this component. It used to sit above them,
  // which changed the hook count when the modal toggled and crashed React with
  // "Rendered fewer hooks than expected".
  if (!isOpen) return null;

  const togglePlay = () => {
    const nextState = !isPlaying;
    if (setIsPlaying) {
      setIsPlaying(nextState);
    }
    const allVideos = document.querySelectorAll("video");
    allVideos.forEach((v) => {
      if (nextState) {
        if (v.error || v.networkState === HTMLMediaElement.NETWORK_NO_SOURCE) {
          try {
            v.load();
            v.currentTime = currentTime;
          } catch {}
        }
        v.play().catch(() => {});
      } else {
        v.pause();
      }
    });
  };

  const commitSeek = (seconds: number) => {
    const maxDur = mediaDuration > 0 ? mediaDuration : 3600;
    const target = Math.max(0, Math.min(seconds, maxDur));

    // Delegate seeking to PhonePreview's single master commitSeek so isSeekingRef stays synchronized
    window.dispatchEvent(new CustomEvent("clipvault-seek-and-play", {
      detail: { time: target, autoPlay: isPlaying }
    }));
  };

  const seekTo = (seconds: number) => {
    commitSeek(seconds);
  };

  const seekDelta = (delta: number) => {
    commitSeek(currentTime + delta);
  };

  const canvasAr =
    aspectRatio === "16:9"
      ? 16 / 9
      : aspectRatio === "1:1"
      ? 1
      : aspectRatio === "4:5"
      ? 4 / 5
      : aspectRatio === "original"
      ? sourceAr
      : 9 / 16;

  // Exact mirror of backend layout_compositor.py cover-crop math on the 456x256 stage
  const getExportSafeRect = (box: CropBox, panelHeightPct: number) => {
    const pct = Math.max(20, Math.min(80, panelHeightPct));
    const targetAr = canvasAr / (pct / 100);
    const cw = Math.max(4, box.width || 4);
    const ch = Math.max(4, box.height || 4);
    const boxAr = ((cw / 456) * sourceAr) / (ch / 256);
    if (boxAr > targetAr) {
      const keepW = (ch / 256) * (targetAr / sourceAr) * 456;
      const insetX = Math.max(0, (cw - keepW) / 2);
      return { left: insetX, top: 0, width: Math.min(cw, keepW), height: ch, isCropped: insetX > 2.5 };
    } else {
      const keepH = (cw / 456) * (sourceAr / targetAr) * 256;
      const insetY = Math.max(0, (ch - keepH) / 2);
      return { left: 0, top: insetY, width: cw, height: Math.min(ch, keepH), isCropped: insetY > 2.5 };
    }
  };

  const snapBoxToRatio = (box: CropBox, panelHeightPct: number): CropBox => {
    const safe = getExportSafeRect(box, panelHeightPct);
    const nx = Math.max(0, Math.min(456 - safe.width, box.x + safe.left));
    const ny = Math.max(0, Math.min(256 - safe.height, box.y + safe.top));
    return {
      x: Math.round(nx),
      y: Math.round(ny),
      width: Math.max(24, Math.round(safe.width)),
      height: Math.max(24, Math.round(safe.height)),
    };
  };

  const snapBoxesToExportRatio = () => {
    setCropTop((prev) => snapBoxToRatio(prev, splitRatio));
    setCropBottom((prev) => snapBoxToRatio(prev, 100 - splitRatio));
  };

  // Preset Handlers (auto-matched to current splitRatio so zero hidden margins clutter the stage)
  const applyPresetMatched = (topBox: CropBox, botBox: CropBox) => {
    setCropTop(snapBoxToRatio(topBox, splitRatio));
    setCropBottom(snapBoxToRatio(botBox, 100 - splitRatio));
  };

  const applyTinyWebcamPreset = () => {
    applyPresetMatched(
      { x: 10, y: 120, width: 140, height: 110 },
      { x: 0, y: 0, width: 456, height: 256 }
    );
  };

  const applyStreamerPreset = () => {
    applyPresetMatched(
      { x: 10, y: 12, width: 150, height: 115 },
      { x: 0, y: 0, width: 456, height: 256 }
    );
  };

  const applyPodcastPreset = () => {
    applyPresetMatched(
      { x: 0, y: 0, width: 228, height: 256 },
      { x: 228, y: 0, width: 228, height: 256 }
    );
  };

  const applyCinematicPreset = () => {
    applyPresetMatched(
      { x: 0, y: 20, width: 456, height: 180 },
      { x: 128, y: 136, width: 200, height: 120 }
    );
  };

  const applyStandard5050 = () => {
    applyPresetMatched(
      { x: 0, y: 0, width: 456, height: 128 },
      { x: 0, y: 128, width: 456, height: 128 }
    );
  };

  const swapCrops = () => {
    const temp = { ...cropTop };
    setCropTop({ ...cropBottom });
    setCropBottom(temp);
  };

  const topSafe = getExportSafeRect(cropTop, splitRatio);
  const botSafe = getExportSafeRect(cropBottom, 100 - splitRatio);

  return (
    <div className="w-full flex-1 flex flex-col space-y-3.5 animate-fadeIn select-none">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-white font-bold text-base flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-emerald-400" /> Visual Crop Editor
          </h3>
          <p className="text-gray-400 text-xs mt-0.5">
            Position the glowing crop boxes over the camera and gameplay scenes.
          </p>
        </div>
        <button
          onClick={onClose}
          className="px-4 py-1.5 rounded-xl text-xs font-bold bg-emerald-400 text-black hover:brightness-110 transition-all shadow-[0_0_15px_rgba(251,191,36,0.3)] cursor-pointer"
        >
          Done Cropping
        </button>
      </div>

      {/* AI Smart Crop Presets */}
      <div className="space-y-1.5 bg-white/[0.03] border border-white/10 rounded-2xl p-2.5">
        <div className="flex items-center justify-between px-1">
          <span className="text-[10px] font-extrabold text-emerald-400 uppercase tracking-wider flex items-center gap-1.5">
            <Sparkles className="w-3 h-3" /> 1-Click Pro Crop Presets
          </span>
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={snapBoxesToExportRatio}
              title="Trim excess margins so both boxes match your exact 9:16 split output"
              className="text-[10px] text-emerald-400 hover:text-emerald-300 flex items-center gap-1 font-bold cursor-pointer"
            >
              Match 9:16 Ratio
            </button>
            <button
              type="button"
              onClick={swapCrops}
              className="text-[10px] text-gray-400 hover:text-emerald-400 flex items-center gap-1 font-bold cursor-pointer"
            >
              <ArrowUpDown className="w-3 h-3" /> Swap Boxes
            </button>
          </div>
        </div>
        <div className="grid grid-cols-5 gap-1.5">
          <button
            type="button"
            onClick={applyTinyWebcamPreset}
            className="px-1 py-1.5 rounded-xl bg-emerald-400/15 hover:bg-emerald-400/30 border border-emerald-400/40 text-emerald-300 font-black text-[10px] flex flex-col items-center gap-1 transition-all cursor-pointer shadow-sm"
          >
            <Gamepad2 className="w-3.5 h-3.5 text-emerald-400" />
            <span>Tiny Box</span>
          </button>
          <button
            type="button"
            onClick={applyStreamerPreset}
            className="px-1 py-1.5 rounded-xl bg-white/5 hover:bg-emerald-400/20 border border-white/10 hover:border-emerald-400/50 text-white font-bold text-[10px] flex flex-col items-center gap-1 transition-all cursor-pointer"
          >
            <Gamepad2 className="w-3.5 h-3.5 text-emerald-400" />
            <span>Top-Left Cam</span>
          </button>
          <button
            type="button"
            onClick={applyPodcastPreset}
            className="px-1 py-1.5 rounded-xl bg-white/5 hover:bg-emerald-400/20 border border-white/10 hover:border-emerald-400/50 text-white font-bold text-[10px] flex flex-col items-center gap-1 transition-all cursor-pointer"
          >
            <Mic className="w-3.5 h-3.5 text-cyan-400" />
            <span>Podcast</span>
          </button>
          <button
            type="button"
            onClick={applyCinematicPreset}
            className="px-1 py-1.5 rounded-xl bg-white/5 hover:bg-emerald-400/20 border border-white/10 hover:border-emerald-400/50 text-white font-bold text-[10px] flex flex-col items-center gap-1 transition-all cursor-pointer"
          >
            <Film className="w-3.5 h-3.5 text-purple-400" />
            <span>Cinematic</span>
          </button>
          <button
            type="button"
            onClick={applyStandard5050}
            className="px-1 py-1.5 rounded-xl bg-white/5 hover:bg-emerald-400/20 border border-white/10 hover:border-emerald-400/50 text-white font-bold text-[10px] flex flex-col items-center gap-1 transition-all cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5 text-emerald-400" />
            <span>Full 50/50</span>
          </button>
        </div>
      </div>

      {/* Adjustable Split-Screen Visibility Ratio (Top vs Bottom) */}
      {setSplitRatio && (
        <div className="w-[456px] mx-auto p-2.5 rounded-xl bg-white/[0.03] border border-white/10 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-bold text-emerald-400 uppercase tracking-wider">
              Split Visibility Ratio
            </span>
            <span className="text-[11px] font-mono font-bold text-white">
              Top {Math.round(splitRatio)}% / Bottom {Math.round(100 - splitRatio)}%
            </span>
          </div>
          <input
            type="range"
            min="25"
            max="75"
            step="1"
            value={splitRatio}
            onChange={(e) => setSplitRatio(parseInt(e.target.value, 10))}
            className="w-full accent-emerald-400 h-1.5 bg-black/60 rounded-lg cursor-pointer"
          />
          <div className="grid grid-cols-4 gap-1.5">
            {[
              { label: "30 / 70", val: 30, title: "More Gameplay (Bottom)" },
              { label: "40 / 60", val: 40, title: "Balanced Gaming" },
              { label: "50 / 50", val: 50, title: "Equal Split" },
              { label: "65 / 35", val: 65, title: "More Facecam (Top)" },
            ].map((p) => (
              <button
                key={p.val}
                type="button"
                title={p.title}
                onClick={() => setSplitRatio(p.val)}
                className={`py-1 rounded-lg text-[10px] font-bold border transition-all cursor-pointer ${
                  Math.round(splitRatio) === p.val
                    ? "bg-emerald-500/20 border-emerald-400 text-emerald-300"
                    : "bg-white/5 border-white/10 text-gray-300 hover:bg-white/10 hover:text-white"
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* 456x256 Fixed Canvas Stage for Precise Crop Coordinates */}
      <div className="relative w-[456px] h-[256px] bg-[#111] rounded-2xl overflow-hidden shadow-2xl border border-white/10 ring-2 ring-white/5 mx-auto select-none">
        {activeVideoUrl ? (
          <div className="w-full h-full relative">
            <canvas
              ref={canvasRef}
              className="w-full h-full block pointer-events-none"
            />
            {isBuffering && (
              <div className="absolute inset-0 bg-black/50 backdrop-blur-[1px] flex items-center justify-center pointer-events-none z-30">
                <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-black/80 border border-emerald-400/50 text-emerald-300 text-xs font-bold shadow-lg animate-pulse">
                  <RefreshCw className="w-3.5 h-3.5 animate-spin text-emerald-400" />
                  <span>Buffering video...</span>
                </div>
              </div>
            )}
          </div>
        ) : youtubeId ? (
          <img
            src={`https://img.youtube.com/vi/${youtubeId}/hqdefault.jpg`}
            alt="Crop Editor YouTube Preview"
            className="w-full h-full object-cover pointer-events-none select-none"
          />
        ) : (
          <div className="w-full h-full flex items-center justify-center text-xs text-gray-500 font-bold">
            No Video Loaded
          </div>
        )}

        {/* TOP CROP BOX (EMERALD) */}
        <Rnd
          position={{ x: cropTop.x, y: cropTop.y }}
          size={{ width: cropTop.width, height: cropTop.height }}
          onDrag={(e, d) => setCropTop((prev) => ({ ...prev, x: d.x, y: d.y }))}
          onDragStop={(e, d) => setCropTop((prev) => ({ ...prev, x: Math.round(d.x), y: Math.round(d.y) }))}
          onResize={(e, dir, ref, delta, position) => {
            setCropTop({
              width: parseFloat(ref.style.width),
              height: parseFloat(ref.style.height),
              x: position.x,
              y: position.y,
            });
          }}
          onResizeStop={(e, dir, ref, delta, position) => {
            setCropTop({
              width: Math.round(parseFloat(ref.style.width)),
              height: Math.round(parseFloat(ref.style.height)),
              x: Math.round(position.x),
              y: Math.round(position.y),
            });
          }}
          bounds="parent"
          className="group cursor-move z-20"
        >
          <div className="absolute inset-0 border-2 border-emerald-400 bg-emerald-400/10 shadow-[0_0_20px_rgba(52,211,153,0.35)]">
            {topSafe.isCropped && (
              <div className="absolute inset-0 overflow-hidden pointer-events-none">
                <div
                  className="absolute border border-dashed border-emerald-200/90"
                  style={{
                    left: `${topSafe.left}px`,
                    top: `${topSafe.top}px`,
                    width: `${topSafe.width}px`,
                    height: `${topSafe.height}px`,
                  }}
                />
              </div>
            )}
            <span
              className={`absolute left-0 z-20 text-[9px] font-black text-emerald-300 bg-black/90 border border-emerald-400/40 px-1.5 py-0.5 rounded w-max uppercase tracking-wider pointer-events-none ${
                cropTop.y >= 18 ? "-top-[18px]" : "top-0.5 left-0.5"
              }`}
            >
              TOP ({Math.round(splitRatio)}%) · {Math.round(cropTop.width)}x{Math.round(cropTop.height)}
            </span>
          </div>
        </Rnd>

        {/* BOTTOM CROP BOX (CYAN) */}
        <Rnd
          position={{ x: cropBottom.x, y: cropBottom.y }}
          size={{ width: cropBottom.width, height: cropBottom.height }}
          onDrag={(e, d) => setCropBottom((prev) => ({ ...prev, x: d.x, y: d.y }))}
          onDragStop={(e, d) => setCropBottom((prev) => ({ ...prev, x: Math.round(d.x), y: Math.round(d.y) }))}
          onResize={(e, dir, ref, delta, position) => {
            setCropBottom({
              width: parseFloat(ref.style.width),
              height: parseFloat(ref.style.height),
              x: position.x,
              y: position.y,
            });
          }}
          onResizeStop={(e, dir, ref, delta, position) => {
            setCropBottom({
              width: Math.round(parseFloat(ref.style.width)),
              height: Math.round(parseFloat(ref.style.height)),
              x: Math.round(position.x),
              y: Math.round(position.y),
            });
          }}
          bounds="parent"
          className="group cursor-move z-10"
        >
          <div className="absolute inset-0 border-2 border-cyan-400 bg-cyan-400/10 shadow-[0_0_20px_rgba(34,211,238,0.35)]">
            {botSafe.isCropped && (
              <div className="absolute inset-0 overflow-hidden pointer-events-none">
                <div
                  className="absolute border border-dashed border-cyan-200/70"
                  style={{
                    left: `${botSafe.left}px`,
                    top: `${botSafe.top}px`,
                    width: `${botSafe.width}px`,
                    height: `${botSafe.height}px`,
                  }}
                />
              </div>
            )}
            <span
              className={`absolute left-0 z-20 text-[9px] font-black text-cyan-300 bg-black/90 border border-cyan-400/40 px-1.5 py-0.5 rounded w-max uppercase tracking-wider pointer-events-none ${
                cropBottom.y >= 18 ? "-top-[18px]" : "top-1 left-1"
              }`}
            >
              BOTTOM ({Math.round(100 - splitRatio)}%) · {Math.round(cropBottom.width)}x{Math.round(cropBottom.height)}
            </span>
          </div>
        </Rnd>
      </div>

      {/* Live Export Safe-Frame Indicator */}
      <div className="w-[456px] mx-auto flex items-center justify-between px-2.5 py-1.5 rounded-xl bg-white/[0.03] border border-white/10 text-[10px]">
        {topSafe.isCropped || botSafe.isCropped ? (
          <>
            <span className="text-gray-300">
              <span className="text-white font-bold">Dashed inner guide</span> = exact {aspectRatio} exported frame. Click Snap to match boxes.
            </span>
            <button
              type="button"
              onClick={snapBoxesToExportRatio}
              className="ml-2 shrink-0 px-2 py-0.5 rounded-md bg-emerald-500/20 border border-emerald-400/50 text-emerald-300 font-bold hover:bg-emerald-500/30 cursor-pointer"
            >
              Snap
            </button>
          </>
        ) : (
          <span className="text-emerald-400 font-semibold">
            Exact {aspectRatio} match — 100% of both boxes will appear in the exported clip.
          </span>
        )}
      </div>

      {/* Synchronized Playback Dock for Precise Scene Scrubbing */}
      <div className="w-[456px] mx-auto p-2.5 rounded-xl bg-[#121212] border border-white/10 space-y-2">
        <div className="flex items-center justify-between text-[11px] font-mono text-gray-300 font-bold">
          <span className="text-emerald-400 flex items-center gap-1">
            <Clock className="w-3 h-3 text-emerald-400" /> {formatTime(dragTime ?? currentTime)}
          </span>
          <span className="text-gray-400">
            {mediaDuration > 0 ? formatTime(mediaDuration) : "--:--"}
          </span>
        </div>

        <input
          type="range"
          min="0"
          max={mediaDuration || 100}
          step="0.5"
          value={dragTime ?? currentTime}
          onPointerDown={() => { isDraggingRef.current = true; }}
          onChange={(e) => {
            const val = parseFloat(e.target.value);
            if (isDraggingRef.current) {
              setDragTime(val);
            } else {
              setDragTime(null);
              commitSeek(val);
            }
          }}
          onPointerUp={(e) => {
            const val = parseFloat(e.currentTarget.value);
            isDraggingRef.current = false;
            setDragTime(null);
            commitSeek(val);
          }}
          onPointerCancel={() => {
            isDraggingRef.current = false;
            setDragTime(null);
          }}
          onKeyUp={(e) => {
            setDragTime(null);
            commitSeek(parseFloat(e.currentTarget.value));
          }}
          className="w-full accent-emerald-400 h-1.5 bg-black/60 rounded-lg cursor-pointer"
        />

        <div className="flex items-center justify-center gap-2 pt-0.5">
          <button
            type="button"
            onClick={() => seekDelta(-10)}
            className="w-7 h-7 rounded-lg bg-white/5 hover:bg-white/15 text-gray-300 hover:text-white flex items-center justify-center transition-colors cursor-pointer shrink-0"
            title="Rewind 10 seconds"
          >
            <RotateCcw className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            onClick={togglePlay}
            className="w-[84px] h-7 rounded-xl bg-emerald-400 text-black font-extrabold text-xs flex items-center justify-center gap-1.5 hover:bg-emerald-300 transition-all shadow-md cursor-pointer shrink-0"
          >
            {isPlaying ? <Pause className="w-3.5 h-3.5 fill-black" /> : <Play className="w-3.5 h-3.5 fill-black ml-0.5" />}
            <span>{isPlaying ? "Pause" : "Play"}</span>
          </button>

          <button
            type="button"
            onClick={() => seekDelta(10)}
            className="w-7 h-7 rounded-lg bg-white/5 hover:bg-white/15 text-gray-300 hover:text-white flex items-center justify-center transition-colors cursor-pointer shrink-0"
            title="Forward 10 seconds"
          >
            <RotateCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Clip Timestamp Bounds in Crop Editor */}
      {(setStartTs || setEndTs) && (
        <div className="w-[456px] mx-auto p-2.5 rounded-xl bg-white/[0.03] border border-white/10 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-bold text-emerald-400 uppercase tracking-wider">Clip Timestamp Bounds</span>
            {(startTs || endTs) && (
              <button
                type="button"
                onClick={() => {
                  if (setStartTs) setStartTs("");
                  if (setEndTs) setEndTs("");
                }}
                className="text-[9px] text-red-400 hover:text-red-300 font-bold transition-colors cursor-pointer"
              >
                Reset Bounds
              </button>
            )}
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <label className="text-[10px] font-bold text-gray-300 block">Start Timestamp</label>
                {setStartTs && (
                  <button
                    type="button"
                    onClick={() => {
                      setStartTs(formatTime(currentTime));
                      if (setDurationMode) setDurationMode("custom");
                    }}
                    className="text-[9px] text-emerald-400 hover:underline font-bold cursor-pointer"
                  >
                    Pin Current
                  </button>
                )}
              </div>
              <input
                type="text"
                value={startTs}
                onChange={(e) => {
                  if (setStartTs) setStartTs(e.target.value);
                  if (setDurationMode) setDurationMode("custom");
                }}
                placeholder="0:00"
                className="w-full rounded-lg px-2.5 py-1.5 text-xs font-bold text-white bg-black/40 border border-white/10 outline-none focus:border-emerald-400 transition-colors"
              />
            </div>
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <label className="text-[10px] font-bold text-gray-300 block">End Timestamp</label>
                {setEndTs && (
                  <button
                    type="button"
                    onClick={() => {
                      setEndTs(formatTime(currentTime));
                      if (setDurationMode) setDurationMode("custom");
                    }}
                    className="text-[9px] text-cyan-400 hover:underline font-bold cursor-pointer"
                  >
                    Pin Current
                  </button>
                )}
              </div>
              <input
                type="text"
                value={endTs}
                onChange={(e) => {
                  if (setEndTs) setEndTs(e.target.value);
                  if (setDurationMode) setDurationMode("custom");
                }}
                placeholder={mediaDuration && mediaDuration > 0 ? formatTime(mediaDuration) : "e.g. 1:45"}
                className="w-full rounded-lg px-2.5 py-1.5 text-xs font-bold text-white bg-black/40 border border-white/10 outline-none focus:border-emerald-400 transition-colors"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
