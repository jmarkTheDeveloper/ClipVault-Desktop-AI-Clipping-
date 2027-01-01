import React, { useState, useRef, useEffect, useCallback } from "react";
import { ArrowLeft, Zap, FolderCheck, Cpu, Download, Folder, Plus, FolderOpen, AlertCircle, HardDrive, ShieldCheck, Sparkles, Lock, X } from "lucide-react";
import { CreatorMaxUpgradeModal } from "../components/CreatorMaxUpgradeModal";
import { EngineSettingsModal } from "../components/clipper/EngineSettingsModal";
import type { ByokMode } from "../components/clipper/EngineSettingsModal";
import { CropEditorModal } from "../components/clipper/CropEditorModal";
import { SetupSidebar } from "../components/clipper/SetupSidebar";
import { PhonePreview } from "../components/clipper/PhonePreview";
import { SUBTITLE_PRESETS } from "../components/clipper/SubtitleStyleCard";
import { SavedClipsVault } from "../components/clipper/SavedClipsVault";
import { GalleryView } from "../components/clipper/GalleryView";
import { ClipDetailsModal } from "../components/clipper/ClipDetailsModal";
import { safeDecodeURIComponent } from "../utils/safeDecode";
import { extractYouTubeId, parseTimestampToSec, isLikedVideosUrl, cleanYouTubeUrl } from "../components/clipper/types";
import type { ViewMode, ClipMetadata, CropBox, EngineOption, CustomSegment } from "../components/clipper/types";

interface Props {
  onBack: () => void;
  onOpenEditor?: (url: string) => void;
  initialViewMode?: ViewMode;
  onStartTour?: () => void;
  onStartVaultTour?: () => void;
  onTriggerVaultWelcome?: () => void;
  activeScreen?: string;
  onGoToVault?: (clip?: ClipMetadata) => void;
  isLicensed?: boolean;
}

export const AI_ENGINES: EngineOption[] = [
  // Local Hardware AI (100% Free, On-Device, Offline)
  {
    id: "intel_ai",
    name: "Intel AI Engine",
    desc: "Core Ultra and Arc GPU and NPU via OpenVINO and QuickSync (Free & Offline)",
    category: "local-hardware",
    badge: "Hardware NPU",
    providerType: "local",
    isHardware: true
  },
  {
    id: "ryzen_ai",
    name: "AMD Ryzen AI",
    desc: "Ryzen NPU and Radeon ROCm / DirectML on-device acceleration",
    category: "local-hardware",
    badge: "Ryzen NPU",
    providerType: "local",
    isHardware: true
  },
  {
    id: "nvidia_rtx",
    name: "NVIDIA RTX AI",
    desc: "TensorRT, CUDA, and NVENC hardware acceleration",
    category: "local-hardware",
    badge: "RTX Tensor",
    providerType: "local",
    isHardware: true
  },

  // Ultra-Fast Cloud
  {
    id: "groq_lpu",
    name: "Groq LPU Engine",
    desc: "Ultra-Fast Llama 3.3 70B & Multilingual Speech AI at 500+ tok/s (Real-Time)",
    category: "ultra-fast",
    badge: "500+ t/s",
    providerType: "cloud"
  },
  {
    id: "deepseek",
    name: "DeepSeek V3 / R1",
    desc: "Deep Reasoning and High-Engagement Viral Clip Hook Analysis",
    category: "ultra-fast",
    badge: "Reasoning",
    providerType: "cloud"
  },
  {
    id: "moonlight",
    name: "Moonlight AI",
    desc: "Moonshot Kimi Long-Context Video and Narrative Clipper",
    category: "ultra-fast",
    badge: "Long Context",
    providerType: "cloud"
  },

  // Frontier Cloud LLMs
  {
    id: "openai_chatgpt",
    name: "OpenAI ChatGPT",
    desc: "GPT-4o, OpenAI Sora, & Cloud Multilingual Audio AI Engine",
    category: "frontier-llm",
    badge: "GPT-4o",
    providerType: "cloud"
  },
  {
    id: "claude_fable",
    name: "Anthropic Claude",
    desc: "Claude 3.7 and 3.5 Sonnet Viral Script and Hook Specialist",
    category: "frontier-llm",
    badge: "Claude 3.7",
    providerType: "cloud"
  },
  {
    id: "gemini_flash",
    name: "Google Gemini",
    desc: "Gemini 2.5 Flash / 2.0 Pro Multimodal Video Understanding",
    category: "frontier-llm",
    badge: "Gemini 2.5",
    providerType: "cloud"
  },
  {
    id: "qwen_ai",
    name: "Alibaba Qwen",
    desc: "Qwen 2.5 72B and Qwen-VL Video Analysis via DashScope",
    category: "frontier-llm",
    badge: "Qwen 2.5",
    providerType: "cloud"
  },

  // Video Generation and Motion
  {
    id: "higgsfield",
    name: "Higgsfield AI",
    desc: "Cinematic Camera Motion and Video Generation",
    category: "video-gen",
    badge: "Camera FX",
    providerType: "cloud"
  },
  {
    id: "seedance",
    name: "SeeDance AI",
    desc: "ByteDance Music Beat Sync and Dynamic Dance Highlights",
    category: "video-gen",
    badge: "Beat Sync",
    providerType: "cloud"
  },
];

const triggerDesktopNotification = (title: string, body: string) => {
  // 1. Play pleasant melodic completion chime (Web Audio API)
  try {
    const AudioContextClass = window.AudioContext || (window as any).webkitAudioContext;
    if (AudioContextClass) {
      const ctx = new AudioContextClass();
      const now = ctx.currentTime;
      // C5, E5, G5, C6 uplifting chime
      const freqs = [523.25, 659.25, 783.99, 1046.50];
      freqs.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.09);
        gain.gain.setValueAtTime(0, now + idx * 0.09);
        gain.gain.linearRampToValueAtTime(0.2, now + idx * 0.09 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.09 + 0.45);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.09);
        osc.stop(now + idx * 0.09 + 0.5);
      });
      // LEAK FIX: a new AudioContext was created for every completion and never closed,
      // exhausting the browser/Electron hardware-audio context budget (Chromium caps ~6).
      // Close it once the chime has finished; guarded for older engines without close().
      setTimeout(() => {
        try {
          if (typeof (ctx as any).close === "function" && ctx.state !== "closed") {
            (ctx as any).close();
          }
        } catch {}
      }, 1400);
    }
  } catch {}

  // 2. Electron Native Notification (Windows / macOS / Linux PC)
  let electronShown = false;
  try {
    if ((window as any).electronAPI?.showNotification) {
      (window as any).electronAPI.showNotification({ title, body });
      electronShown = true;
    }
  } catch {}

  // 3. Fallback to Web Notification API
  if (!electronShown && "Notification" in window) {
    if (Notification.permission === "granted") {
      new Notification(title, {
        body,
        icon: "/icon.png"
      });
    } else if (Notification.permission !== "denied") {
      Notification.requestPermission().then((permission) => {
        if (permission === "granted") {
          new Notification(title, {
            body,
            icon: "/icon.png"
          });
        }
      });
    }
  }
};

export const AiClipperScreen: React.FC<Props> = ({ 
  onBack, 
  initialViewMode = "setup", 
  onStartTour,
  onStartVaultTour,
  onTriggerVaultWelcome,
  activeScreen,
  onGoToVault,
  isLicensed = true,
}) => {
  // Navigation & View States
  const [viewMode, setViewMode] = useState<ViewMode>(initialViewMode);

  // Security License Guard: prevent unlicensed access to Pro Manual Studio
  useEffect(() => {
    if (isLicensed === false && activeScreen === "ai-clipper") {
      onBack();
    }
  }, [isLicensed, activeScreen, onBack]);

  // Pro Manual Studio Credit Tracking ($11 Pro: 3 clips/wk, $15 Max: unlimited)
  const [studioCredits, setStudioCredits] = useState<{
    plan: string;
    is_max: boolean;
    allowed: boolean;
    unlimited: boolean;
    clips_used: number;
    max_weekly_clips: number;
    remaining: number;
    resets_in_days: number;
    resets_at: string;
    message: string;
  } | null>(null);
  const [showCreatorMaxModal, setShowCreatorMaxModal] = useState<boolean>(false);

  const [simulatedTier, setSimulatedTier] = useState<string | null>(() => {
    try {
      return localStorage.getItem("clipvault_dev_simulated_tier");
    } catch {
      return null;
    }
  });

  useEffect(() => {
    const handleTierChange = (e: any) => {
      try {
        const val = e?.detail !== undefined ? e.detail : localStorage.getItem("clipvault_dev_simulated_tier");
        setSimulatedTier(val);
      } catch {}
    };
    window.addEventListener("clipvault-dev-tier-changed", handleTierChange);
    window.addEventListener("storage", handleTierChange);
    return () => {
      window.removeEventListener("clipvault-dev-tier-changed", handleTierChange);
      window.removeEventListener("storage", handleTierChange);
    };
  }, []);

  const effectiveStudioCredits = simulatedTier === "max"
    ? { is_max: true, unlimited: true, remaining: 999, allowed: true, plan: "max", clips_used: 0, max_weekly_clips: 999, resets_in_days: 0, resets_at: "", message: "Unlimited" }
    : simulatedTier === "pro"
    ? { is_max: false, unlimited: false, remaining: 3, allowed: true, plan: "pro", clips_used: 0, max_weekly_clips: 3, resets_in_days: 7, resets_at: "in 7 days", message: "3 weekly credits" }
    : studioCredits;

  const isEffectivelyMax = Boolean(effectiveStudioCredits?.is_max || simulatedTier === "max");

  const refreshCredits = useCallback(() => {
    fetch("http://127.0.0.1:8000/api/license/manual_studio_credits")
      .then((r) => r.json())
      .then((data) => {
        if (data && typeof data === "object") {
          setStudioCredits(data);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    refreshCredits();
  }, [refreshCredits]);

  // Always keep the latest requested view in a ref: the visibility effect below reads it
  // when the screen is re-entered (a ref avoids re-subscribing the observer on every prop change).
  const initialViewModeRef = useRef<ViewMode>(initialViewMode);
  initialViewModeRef.current = initialViewMode;

  // Prop-value sync: still needed when the parent changes the requested view while visible.
  useEffect(() => {
    if (initialViewMode) setViewMode(initialViewMode);
  }, [initialViewMode]);

  // RE-ENTRY FIX: the parent keeps this screen permanently mounted and only toggles the
  // wrapper's `display`, so re-selecting "AI Clipper" re-supplies the SAME prop value
  // (e.g. "setup") and the effect above never fires — the user was dropped back into the
  // Vault instead of Setup. The only reliable "screen was entered" signal the parent gives
  // us is the wrapper becoming visible again, so we watch our own layout box: while the
  // screen is hidden our container has zero size, and it becomes non-zero on re-entry.
  const screenContainerRef = useRef<HTMLDivElement | null>(null);
  const wasHiddenRef = useRef(false);
  const viewModeRef = useRef<ViewMode>(viewMode);
  viewModeRef.current = viewMode;
  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const el = screenContainerRef.current;
    if (!el) return;

    // Establish the visibility baseline synchronously (don't reset on the first callback)
    wasHiddenRef.current = el.offsetWidth === 0 || el.offsetHeight === 0;

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const box = entry.contentRect;
      const hidden = box.width === 0 || box.height === 0;
      if (wasHiddenRef.current && !hidden) {
        // Screen (re)entered -> reliably land on the view the parent asked for
        const requested = initialViewModeRef.current || "setup";
        if (viewModeRef.current !== requested) setViewMode(requested);
      }
      wasHiddenRef.current = hidden;
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Request Desktop Notification Permissions for Background Alerts
  useEffect(() => {
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
  }, []);

  // Auto-Fetch Clips on Vault View
  useEffect(() => {
    if (viewMode === "vault") {
      loadVaultClips(false);
    }
  }, [viewMode]);

  const [showKeySettings, setShowKeySettings] = useState(false);
  const [showRateLimitModal, setShowRateLimitModal] = useState(false);
  const [selectedEngine, setSelectedEngine] = useState(() => localStorage.getItem("clipvault_selected_engine") || "gemini_flash");
  const [byokMode, setByokMode] = useState<ByokMode>(() => {
    const saved = localStorage.getItem("clipvault_byok_mode");
    if (saved === "local" || saved === "custom" || saved === "developer") return saved as ByokMode;
    return "custom";
  });

  // API Keys with LocalStorage Persistence
  const [anthropicKey, setAnthropicKey] = useState(() => localStorage.getItem("clipvault_anthropic_key") || "");
  const [higgsfieldKey, setHiggsfieldKey] = useState(() => localStorage.getItem("clipvault_higgsfield_key") || "");
  const [seeDanceKey, setSeeDanceKey] = useState(() => localStorage.getItem("clipvault_seedance_key") || "");
  const [openAiKey, setOpenAiKey] = useState(() => localStorage.getItem("clipvault_openai_key") || "");
  const [geminiKey, setGeminiKey] = useState(() => localStorage.getItem("clipvault_gemini_key") || "");
  const [groqKey, setGroqKey] = useState(() => localStorage.getItem("clipvault_groq_key") || "");
  const [deepseekKey, setDeepseekKey] = useState(() => localStorage.getItem("clipvault_deepseek_key") || "");
  const [moonlightKey, setMoonlightKey] = useState(() => localStorage.getItem("clipvault_moonlight_key") || "");
  const [qwenKey, setQwenKey] = useState(() => localStorage.getItem("clipvault_qwen_key") || "");
  const [customBaseUrl, setCustomBaseUrl] = useState(() => localStorage.getItem("clipvault_custom_base_url") || "");

  // Active Engine & API Key Pre-Flight Detection
  const getActiveEngineApiKey = (engineId: string = selectedEngine) => {
    switch (engineId) {
      case "openai_chatgpt":
        return openAiKey.trim() || localStorage.getItem("clipvault_openai_key")?.trim() || "";
      case "claude_fable":
        return anthropicKey.trim() || localStorage.getItem("clipvault_anthropic_key")?.trim() || "";
      case "gemini_flash":
        return geminiKey.trim() || localStorage.getItem("clipvault_gemini_key")?.trim() || "";
      case "groq_lpu":
        return groqKey.trim() || localStorage.getItem("clipvault_groq_key")?.trim() || "";
      case "deepseek":
        return deepseekKey.trim() || localStorage.getItem("clipvault_deepseek_key")?.trim() || "";
      case "moonlight":
        return moonlightKey.trim() || localStorage.getItem("clipvault_moonlight_key")?.trim() || "";
      case "qwen_ai":
      case "qwen":
        return qwenKey.trim() || localStorage.getItem("clipvault_qwen_key")?.trim() || "";
      case "higgsfield":
        return higgsfieldKey.trim() || localStorage.getItem("clipvault_higgsfield_key")?.trim() || "";
      case "seedance":
        return seeDanceKey.trim() || localStorage.getItem("clipvault_seedance_key")?.trim() || "";
      default:
        return "";
    }
  };

  const activeEngineObj = AI_ENGINES.find((e) => e.id === selectedEngine);
  const isCloudEngine = activeEngineObj?.providerType === "cloud" || byokMode === "custom";
  const activeEngineKey = getActiveEngineApiKey(selectedEngine);
  const isKeyMissingForActiveEngine = isCloudEngine && !activeEngineKey;
  const activeEngineName = activeEngineObj?.name || "Cloud AI";

  // Update localStorage when keys/engines change
  useEffect(() => {
    localStorage.setItem("clipvault_selected_engine", selectedEngine);
  }, [selectedEngine]);

  useEffect(() => {
    localStorage.setItem("clipvault_byok_mode", byokMode);
  }, [byokMode]);

  const isVaultLoadedRef = useRef(false);

  // 1. Initial on-device persistent vault load & auto hardware scan
  useEffect(() => {
    fetch("http://127.0.0.1:8000/api/vault_keys")
      .then((r) => r.json())
      .then((data) => {
        if (data.success && data.keys) {
          const k = data.keys;
          if (k.gemini) { setGeminiKey(k.gemini); localStorage.setItem("clipvault_gemini_key", k.gemini); }
          if (k.openai) { setOpenAiKey(k.openai); localStorage.setItem("clipvault_openai_key", k.openai); }
          if (k.anthropic) { setAnthropicKey(k.anthropic); localStorage.setItem("clipvault_anthropic_key", k.anthropic); }
          if (k.groq) { setGroqKey(k.groq); localStorage.setItem("clipvault_groq_key", k.groq); }
          if (k.deepseek) { setDeepseekKey(k.deepseek); localStorage.setItem("clipvault_deepseek_key", k.deepseek); }
          if (k.moonlight) { setMoonlightKey(k.moonlight); localStorage.setItem("clipvault_moonlight_key", k.moonlight); }
          if (k.qwen) { setQwenKey(k.qwen); localStorage.setItem("clipvault_qwen_key", k.qwen); }
          if (k.higgsfield) { setHiggsfieldKey(k.higgsfield); localStorage.setItem("clipvault_higgsfield_key", k.higgsfield); }
          if (k.seedance) { setSeeDanceKey(k.seedance); localStorage.setItem("clipvault_seedance_key", k.seedance); }
          if (k.custom_base_url) { setCustomBaseUrl(k.custom_base_url); localStorage.setItem("clipvault_custom_base_url", k.custom_base_url); }
        }
        isVaultLoadedRef.current = true;
      })
      .catch(() => {
        isVaultLoadedRef.current = true;
      });

    // Automatically detect Intel Core Ultra CPU, Arc GPU, and AI Boost NPU on startup
    fetch("http://127.0.0.1:8000/api/hardware_scan")
      .then((r) => r.json())
      .then((data) => {
        if (data && data.engine_id) {
          localStorage.setItem("clipvault_hardware_scan", JSON.stringify(data));
        }
      })
      .catch(() => {});
  }, []);

  // 2. Save keys ONLY after initial load and only with non-empty values
  useEffect(() => {
    if (!isVaultLoadedRef.current) return;

    localStorage.setItem("clipvault_anthropic_key", anthropicKey);
    localStorage.setItem("clipvault_higgsfield_key", higgsfieldKey);
    localStorage.setItem("clipvault_seedance_key", seeDanceKey);
    localStorage.setItem("clipvault_openai_key", openAiKey);
    localStorage.setItem("clipvault_gemini_key", geminiKey);
    localStorage.setItem("clipvault_groq_key", groqKey);
    localStorage.setItem("clipvault_deepseek_key", deepseekKey);
    localStorage.setItem("clipvault_moonlight_key", moonlightKey);
    localStorage.setItem("clipvault_qwen_key", qwenKey);
    localStorage.setItem("clipvault_custom_base_url", customBaseUrl);

    // Save to hidden local file on disk
    const keysPayload: Record<string, string> = {};
    if (geminiKey) keysPayload.gemini = geminiKey;
    if (openAiKey) keysPayload.openai = openAiKey;
    if (anthropicKey) keysPayload.anthropic = anthropicKey;
    if (groqKey) keysPayload.groq = groqKey;
    if (deepseekKey) keysPayload.deepseek = deepseekKey;
    if (moonlightKey) keysPayload.moonlight = moonlightKey;
    if (qwenKey) keysPayload.qwen = qwenKey;
    if (higgsfieldKey) keysPayload.higgsfield = higgsfieldKey;
    if (seeDanceKey) keysPayload.seedance = seeDanceKey;
    if (customBaseUrl) keysPayload.custom_base_url = customBaseUrl;

    if (Object.keys(keysPayload).length > 0) {
      fetch("http://127.0.0.1:8000/api/save_vault_keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keys: keysPayload })
      }).catch(() => {});
    }
  }, [anthropicKey, higgsfieldKey, seeDanceKey, openAiKey, geminiKey, groqKey, deepseekKey, moonlightKey, qwenKey, customBaseUrl]);

  // Clean session reset: Clear all leftover clipping settings, URLs, and state from past sessions
  useEffect(() => {
    try {
      const keysToPurge = [
        "clipvault_input_type", "clipvault_yt_url", "clipvault_local_path",
        "clipvault_quality", "clipvault_layout", "clipvault_camera_style",
        "clipvault_duration_mode", "clipvault_num_clips", "clipvault_target_duration",
        "clipvault_topic_prompt", "clipvault_custom_folder_name", "clipvault_export_file_name",
        "clipvault_transcription_language", "clipvault_auto_broll", "clipvault_add_bg_music",
        "clipvault_bg_music_vol", "clipvault_auto_sfx", "clipvault_add_captions",
        "clipvault_caption_y_pct", "clipvault_selected_effect_id", "clipvault_avoid_copyright",
        "clipvault_start_ts", "clipvault_end_ts", "clipvault_crop_top", "clipvault_crop_bottom"
      ];
      keysToPurge.forEach((k) => localStorage.removeItem(k));
    } catch {}
  }, []);

  // Input & Media (Always starts 100% clean and fresh in default state)
  const [inputType, setInputType] = useState<"youtube" | "local">("youtube");
  const [ytUrl, setYtUrl] = useState("");
  const [localFilePath, setLocalFilePath] = useState("");
  const [activeVideoUrl, setActiveVideoUrl] = useState("");
  const [activeAudioUrl, setActiveAudioUrl] = useState("");
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [mediaDuration, setMediaDuration] = useState<number>(0);

  // Processing Parameters (Clean studio defaults initialized from preferences)
  const [quality, setQualityState] = useState(() => {
    try {
      return localStorage.getItem("clipvault_def_res") || "1080p";
    } catch {
      return "1080p";
    }
  });
  const [exportResolution, setExportResolutionState] = useState(() => {
    try {
      return localStorage.getItem("clipvault_def_res") || "1080p";
    } catch {
      return "1080p";
    }
  });

  // Reactive synchronization across Settings, 1-Click Clipper, and Pro Studio
  useEffect(() => {
    const handleResSync = (e?: any) => {
      try {
        const newRes = (e && e.detail) ? e.detail : localStorage.getItem("clipvault_def_res") || "1080p";
        setQualityState(newRes);
        setExportResolutionState(newRes);
      } catch {}
    };

    handleResSync();
    window.addEventListener("clipvault-resolution-changed", handleResSync);
    window.addEventListener("storage", handleResSync);
    window.addEventListener("focus", handleResSync);
    return () => {
      window.removeEventListener("clipvault-resolution-changed", handleResSync);
      window.removeEventListener("storage", handleResSync);
      window.removeEventListener("focus", handleResSync);
    };
  }, []);

  // Re-sync immediately when screen becomes active or visible
  useEffect(() => {
    if (activeScreen === "ai-clipper" || activeScreen === "saved-vault") {
      try {
        const stored = localStorage.getItem("clipvault_def_res") || "1080p";
        setQualityState(stored);
        setExportResolutionState(stored);
      } catch {}
    }
  }, [activeScreen]);

  const setQuality = (q: string) => {
    setQualityState(q);
    try {
      localStorage.setItem("clipvault_def_res", q);
    } catch {}
    window.dispatchEvent(new CustomEvent("clipvault-resolution-changed", { detail: q }));
  };

  const setExportResolution = (r: string) => {
    setExportResolutionState(r);
    try {
      localStorage.setItem("clipvault_def_res", r);
    } catch {}
    window.dispatchEvent(new CustomEvent("clipvault-resolution-changed", { detail: r }));
  };
  const [aspectRatio, setAspectRatio] = useState("9:16");
  const [maxDigitalZoom, setMaxDigitalZoom] = useState(1.35);
  const [minCropMargin, setMinCropMargin] = useState(0.30);
  const [adaptiveCrop, setAdaptiveCrop] = useState(true);
  const [enableSuperResolution, setEnableSuperResolution] = useState(false);
  const [layout, setLayout] = useState("vertical_crop");
  const [cameraStyle, setCameraStyle] = useState<"instant" | "snappy" | "smooth" | "off">("instant");
  const [enableFaceTracker, setEnableFaceTracker] = useState<boolean>(true);
  const [durationMode, setDurationMode] = useState("auto");
  const [numClips, setNumClips] = useState<number | string>(3);
  const [targetDuration, setTargetDuration] = useState<number | string>(30);
  const [topicPrompt, setTopicPrompt] = useState("");
  const [customOutputDir, setCustomOutputDir] = useState("");
  const [customFolderName, setCustomFolderName] = useState("Default");
  const [exportFileName, setExportFileName] = useState("");
  const [transcriptionLanguage, setTranscriptionLanguage] = useState("auto");
  const [autoBroll, setAutoBroll] = useState(false);
  const [addBgMusic, setAddBgMusic] = useState(false);
  const [bgMusicVol, setBgMusicVol] = useState(0.1);
  const [autoSfx, setAutoSfx] = useState(true);
  const [addCaptions, setAddCaptions] = useState(true);
  const [captionYPct, setCaptionYPct] = useState(70);
  const [selectedEffectId, setSelectedEffectId] = useState("capcut_yellow");
  const [hoveredEffectId, setHoveredEffectId] = useState<string | null>(null);
  const [avoidCopyright, setAvoidCopyright] = useState(false);
  const [startTs, setStartTs] = useState("");
  const [endTs, setEndTs] = useState("");
  const [customSegments, setCustomSegments] = useState<CustomSegment[]>([
    { id: "1", start: "0:00", end: "" }
  ]);
  const [activeSegmentId, setActiveSegmentId] = useState<string>("1");

  // Crop Editor State
  const [cropModalOpen, setCropModalOpen] = useState<"none" | "top" | "bottom">("none");
  const [cropTop, setCropTop] = useState<CropBox>({ x: 12, y: 120, width: 124, height: 110 });
  const [cropBottom, setCropBottom] = useState<CropBox>({ x: 84, y: 0, width: 288, height: 256 });
  const [splitRatio, setSplitRatio] = useState<number>(50);

  // Progress & Execution
  const [running, setRunning] = useState(false);
  const [statusText, setStatusText] = useState("");
  const [progress, setProgress] = useState(0);
  const [done, setDone] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [previewError, setPreviewError] = useState("");

  // Silent auto-recovery: auto-clear initializing notice when ClipVault AI Engine is ready
  useEffect(() => {
    if (!errorMsg || !errorMsg.includes("initializing")) return;
    const timer = setInterval(async () => {
      try {
        const res = await fetch("http://127.0.0.1:8000/api/health");
        if (res.ok) {
          setErrorMsg("");
        }
      } catch {}
    }, 2500);
    return () => clearInterval(timer);
  }, [errorMsg]);
  const [generatedClips, setGeneratedClips] = useState<any[]>([]);
  const [activeClipIndex, setActiveClipIndex] = useState(0);
  const [lastOutputFolder, setLastOutputFolder] = useState("");

  // Phone Preview & Crop Editor Shared Playback State
  const [isPlaying, setIsPlaying] = useState(true);
  const [currentTime, setCurrentTime] = useState(0);
  const [isMuted, setIsMuted] = useState(false);
  const [isDraggingCaption, setIsDraggingCaption] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  // Play selected timestamp segment in the video player
  const handlePlaySegment = (seg: CustomSegment) => {
    setActiveSegmentId(seg.id);
    const startSec = parseTimestampToSec(seg.start || "0:00");
    setCurrentTime(startSec);
    setIsPlaying(true);

    // Broadcast synchronized seek & play event for PhonePreview
    window.dispatchEvent(
      new CustomEvent("clipvault-seek-and-play", {
        detail: { time: startSec, autoPlay: true, segmentId: seg.id },
      })
    );

    // Direct DOM seek & play fallback
    const allVideos = document.querySelectorAll("video");
    allVideos.forEach((vid) => {
      try {
        vid.currentTime = startSec;
        vid.play().catch(() => {});
      } catch {}
    });
  };

  // Broadcast background clipping progress across entire application
  useEffect(() => {
    try {
      window.dispatchEvent(
        new CustomEvent("clipvault-task-update", {
          detail: {
            running,
            statusText,
            progress,
            done,
            clipCount: generatedClips.length,
          },
        })
      );
    } catch {}
  }, [running, statusText, progress, done, generatedClips.length]);

  // Ask ClipVault Assistant State & One-Click Trigger
  const [isAskStudioOpen, setIsAskStudioOpen] = useState(false);
  const [autoAskQuery, setAutoAskQuery] = useState("");

  const handleTriggerAiAutoFind = () => {
    setDurationMode("custom");
    setAutoAskQuery("Find moments worth clipping & auto-add to custom segments");
    setIsAskStudioOpen(true);
  };

  // Saved Clips Vault State
  const [vaultClips, setVaultClips] = useState<ClipMetadata[]>([]);
  const [vaultFolders, setVaultFolders] = useState<string[]>(["Shorts Viral", "Movies", "Stream Highlights"]);
  const [vaultLoading, setVaultLoading] = useState(false);
  const [vaultError, setVaultError] = useState<string | null>(null);
  const [vaultSearch, setVaultSearch] = useState("");
  const [vaultSelectedFolder, setVaultSelectedFolder] = useState("all");
  const [selectedClipPaths, setSelectedClipPaths] = useState<string[]>([]);
  const [draggedClipPath, setDraggedClipPath] = useState<string | null>(null);
  const [previewVaultClip, setPreviewVaultClip] = useState<ClipMetadata | null>(null);
  const [moveModalClips, setMoveModalClips] = useState<string[] | null>(null);
  const [showNewFolderModal, setShowNewFolderModal] = useState(false);
  const [newFolderNameInput, setNewFolderNameInput] = useState("");
  const [newFolderParent, setNewFolderParent] = useState<string>("root");
  const [exportNotice, setExportNotice] = useState("");
  const newFolderInputRef = useRef<HTMLInputElement | null>(null);

  // Strictly pause PhonePreview video whenever viewing generated clips, inside vault, or navigating away from ai-clipper
  useEffect(() => {
    if (viewMode !== "setup" || (activeScreen && activeScreen !== "ai-clipper") || previewVaultClip) {
      setIsPlaying(false);
      if (videoRef.current) {
        try { videoRef.current.pause(); } catch {}
      }
    }
  }, [viewMode, activeScreen, previewVaultClip]);

  // Dynamic Saved Vault bump & celebratory animation state
  const [vaultBumping, setVaultBumping] = useState(false);
  const [newClipsAddedCount, setNewClipsAddedCount] = useState<number | null>(null);
  const prevVaultCountRef = useRef<number | null>(null);

  useEffect(() => {
    if (prevVaultCountRef.current !== null && vaultClips.length > prevVaultCountRef.current) {
      const diff = vaultClips.length - prevVaultCountRef.current;
      setNewClipsAddedCount(diff);
      setVaultBumping(true);
      const timer = setTimeout(() => {
        setVaultBumping(false);
        setNewClipsAddedCount(null);
      }, 4500);
      return () => clearTimeout(timer);
    }
    prevVaultCountRef.current = vaultClips.length;
  }, [vaultClips.length]);

  useEffect(() => {
    if (showNewFolderModal) {
      const timer = setTimeout(() => {
        if (newFolderInputRef.current) {
          newFolderInputRef.current.focus();
        }
      }, 50);
      return () => clearTimeout(timer);
    }
  }, [showNewFolderModal]);

  // Satisfying Gameplay & Background Assets
  const [gameplayBgVideo, setGameplayBgVideo] = useState("");
  const [bgMusicFile, setBgMusicFile] = useState("");
  const [backgroundVideos, setBackgroundVideos] = useState<Array<{ name: string; path: string; url: string; size: number }>>([]);
  const [backgroundTracks, setBackgroundTracks] = useState<Array<{ name: string; path: string; url: string; size: number }>>([]);

  // Gallery Multi-Select
  const [gallerySelectedClips, setGallerySelectedClips] = useState<number[]>([]);
  const [galleryTargetFolder, setGalleryTargetFolder] = useState("");
  const [galleryRandomFolder, setGalleryRandomFolder] = useState("Random & Unsorted");
  const [isSortingGallery, setIsSortingGallery] = useState(false);

  const pollIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const currentTaskIdRef = useRef<string | null>(null);
  // Run-lifecycle tracking: a run generation invalidates every late response (POST or poll),
  // the abort controller kills the in-flight POST on cancel, and pollInFlightRef stops polls
  // from stacking so an older response can never move the progress bar backwards.
  const runGenerationRef = useRef(0);
  const processAbortRef = useRef<AbortController | null>(null);
  const pollInFlightRef = useRef(false);
  // YouTube preview retry chain + stale-attempt tracking (declared here so the mount
  // effect's cleanup below can always tear them down)
  const previewRetryTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const previewAbortRef = useRef<AbortController | null>(null);
  const previewRequestSeqRef = useRef(0);

  // Load Saved Clips Vault with automatic startup retry poller.
  // The retry chain used a bare, untracked setTimeout: it could not be cancelled, so up to
  // ~36s of spinner remained queued and stale responses could overwrite newer state.
  // It is now cancellable + deduplicated (starting a new chain cancels the old one).
  const vaultRetryTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const vaultLoadGenerationRef = useRef(0);
  const vaultFetchAbortRef = useRef<AbortController | null>(null);

  const cancelVaultRetryChain = () => {
    vaultLoadGenerationRef.current += 1;
    if (vaultRetryTimeoutRef.current) {
      clearTimeout(vaultRetryTimeoutRef.current);
      vaultRetryTimeoutRef.current = null;
    }
    if (vaultFetchAbortRef.current) {
      try { vaultFetchAbortRef.current.abort(); } catch {}
      vaultFetchAbortRef.current = null;
    }
  };

  const loadVaultClips = async (silent = false, retries = 6) => {
    // Deduplicate: a new call invalidates + cancels any chain already in flight, then owns
    // the new generation. Only a NEW external call bumps the generation — internal retries
    // stay inside the same chain and keep using this id.
    cancelVaultRetryChain();
    const chainId = vaultLoadGenerationRef.current;

    const fetchOnce = async (remainingAttempts: number): Promise<void> => {
      if (chainId !== vaultLoadGenerationRef.current) return; // a newer chain took over
      if (!silent) { setVaultLoading(true); setVaultError(null); }
      try {
        const controller = new AbortController();
        vaultFetchAbortRef.current = controller;
        const timeoutId = setTimeout(() => controller.abort(), 5000); // 5s max wait
        const res = await fetch("http://127.0.0.1:8000/api/saved_clips", { signal: controller.signal });
        clearTimeout(timeoutId);
        // A newer chain superseded this one -> drop the stale response entirely
        if (chainId !== vaultLoadGenerationRef.current) return;
        if (vaultFetchAbortRef.current === controller) vaultFetchAbortRef.current = null;
        if (res.ok) {
          const data = await res.json();
          if (chainId !== vaultLoadGenerationRef.current) return;
          setVaultClips(data.clips || []);
          const standardFolders = ["Shorts Viral", "Movies", "Stream Highlights"];
          const fetchedFolders = (data.folders || []).filter((f: string) => f && f !== "Default" && f !== "Main Library" && f !== "all" && f !== "root");
          const combined = Array.from(new Set([...standardFolders, ...fetchedFolders]));
          setVaultFolders(combined);
          if (data.storage_dir || data.output_dir) setLastOutputFolder(data.storage_dir || data.output_dir);
          setVaultError(null);
          setVaultLoading(false);
          return;
        }
        throw new Error(`HTTP ${res.status}`);
      } catch (err) {
        if (chainId !== vaultLoadGenerationRef.current) return;
        if (remainingAttempts > 0) {
          vaultRetryTimeoutRef.current = setTimeout(() => {
            vaultRetryTimeoutRef.current = null;
            fetchOnce(remainingAttempts - 1);
          }, 1000);
        } else {
          setVaultLoading(false);
          if (!silent) {
            setVaultError("Cannot connect to ClipVault engine. Make sure the backend is running.");
          }
        }
      }
    };

    await fetchOnce(retries);
  };

  const loadBackgroundAssets = async () => {
    try {
      const [resBg, resMus] = await Promise.all([
        fetch("http://127.0.0.1:8000/api/background_videos").then((r) => r.json()).catch(() => ({ videos: [] })),
        fetch("http://127.0.0.1:8000/api/background_music").then((r) => r.json()).catch(() => ({ tracks: [] })),
      ]);
      if (resBg.videos && resBg.videos.length > 0) {
        setBackgroundVideos(resBg.videos);
        if (!gameplayBgVideo) {
          setGameplayBgVideo(resBg.videos[0].path || resBg.videos[0].url);
        }
      }
      if (resMus.tracks && resMus.tracks.length > 0) {
        setBackgroundTracks(resMus.tracks);
      }
    } catch (err) {
      console.warn("Could not load background assets:", err);
    }
  };

  const handleUploadBackgroundVideo = async (file: File) => {
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await fetch("http://127.0.0.1:8000/api/upload_background_video", {
        method: "POST",
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (data.success) {
        setGameplayBgVideo(data.url || data.path);
        setExportNotice(`Imported secondary B-roll video: "${data.name}"`);
        setTimeout(() => setExportNotice(""), 5000);
        loadBackgroundAssets();
      } else {
        alert(data.error || "Failed to upload secondary video");
      }
    } catch (err) {
      console.error("Error uploading secondary video:", err);
    }
  };

  const handleUploadBackgroundMusic = async (file: File) => {
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await fetch("http://127.0.0.1:8000/api/upload_background_music", {
        method: "POST",
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (data.success) {
        setBgMusicFile(data.url || data.path);
        setExportNotice(`Imported soundtrack track: "${data.name}"`);
        setTimeout(() => setExportNotice(""), 5000);
        loadBackgroundAssets();
      } else {
        alert(data.error || "Failed to upload soundtrack");
      }
    } catch (err) {
      console.error("Error uploading soundtrack:", err);
    }
  };

  useEffect(() => {
    loadVaultClips();
    loadBackgroundAssets();
    return () => {
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
      // Tear down the vault retry chain and any YouTube preview retry so nothing fires post-unmount
      cancelVaultRetryChain();
      if (previewRetryTimeoutRef.current) {
        clearTimeout(previewRetryTimeoutRef.current);
        previewRetryTimeoutRef.current = null;
      }
      if (previewAbortRef.current) {
        try { previewAbortRef.current.abort(); } catch {}
        previewAbortRef.current = null;
      }
    };
  }, []);

  // Re-sync vault clips whenever this screen becomes active or visible
  useEffect(() => {
    if (activeScreen === "ai-clipper") {
      loadVaultClips(true);
    }
  }, [activeScreen]);

  // Global vault sync listener: update badge count whenever vault clips change or app regains focus
  useEffect(() => {
    const handleVaultSync = () => {
      loadVaultClips(true);
    };
    window.addEventListener("clipvault:vault-updated", handleVaultSync);
    window.addEventListener("focus", handleVaultSync);
    return () => {
      window.removeEventListener("clipvault:vault-updated", handleVaultSync);
      window.removeEventListener("focus", handleVaultSync);
    };
  }, []);

  // Automatically fetch YouTube stream preview when user types or pastes YouTube link.
  // The retry chain is tracked (cancellable) and every attempt is abortable so a slow older
  // request can never overwrite the preview for a newer URL.
  const fetchYouTubePreview = async (urlToFetch: string, retries = 4, forceRefresh = false) => {
    // Supersede any older attempt (in-flight request + queued retry) immediately
    previewRequestSeqRef.current += 1;
    const seq = previewRequestSeqRef.current;
    const isStale = () => seq !== previewRequestSeqRef.current;
    if (previewRetryTimeoutRef.current) {
      clearTimeout(previewRetryTimeoutRef.current);
      previewRetryTimeoutRef.current = null;
    }
    if (previewAbortRef.current) {
      try { previewAbortRef.current.abort(); } catch {}
      previewAbortRef.current = null;
    }

    if (isLikedVideosUrl(urlToFetch)) {
      setActiveVideoUrl("");
      setActiveAudioUrl("");
      const likedErr = "Liked Videos Playlist Link Detected: This link was copied from your private YouTube 'Liked videos' playlist (list=LL). YouTube blocks automated tools from accessing private playlists. Please use the direct video link instead.";
      setPreviewError(likedErr);
      setErrorMsg(likedErr);
      setLoadingPreview(false);
      return;
    }

    const videoId = extractYouTubeId(urlToFetch);
    if (!videoId) {
      setActiveVideoUrl("");
      setActiveAudioUrl("");
      setPreviewError("");
      setLoadingPreview(false);
      return;
    }

    setLoadingPreview(true);
    setPreviewError("");
    try {
      const controller = new AbortController();
      previewAbortRef.current = controller;
      const timeoutId = setTimeout(() => controller.abort(), 15000); // hung resolver can't wedge the preview
      const refreshParam = forceRefresh ? "&refresh=true" : "";
      const res = await fetch(`http://127.0.0.1:8000/api/video_info?url=${encodeURIComponent(urlToFetch)}${refreshParam}`, {
        signal: controller.signal,
      });
      clearTimeout(timeoutId);
      if (isStale()) return; // a newer URL/attempt already owns the preview state
      if (previewAbortRef.current === controller) previewAbortRef.current = null;
      if (res.ok) {
        const data = await res.json();
        if (isStale()) return;
        if (data.success && (data.stream_url || data.url)) {
          setActiveVideoUrl(data.stream_url || data.url);
          setActiveAudioUrl(data.audio_stream_url || "");
          setPreviewError("");
          setErrorMsg("");
        } else {
          setActiveVideoUrl("");
          setActiveAudioUrl("");
          const err = data.error || `This YouTube video (v=${videoId}) is unavailable, private, or has a typo in the URL. Please verify the video link!`;
          setPreviewError(err);
          setErrorMsg(err);
        }
        if (data.duration && !isNaN(data.duration) && data.duration > 0) {
          setMediaDuration(data.duration);
        }
        setLoadingPreview(false);
      } else {
        setActiveVideoUrl("");
        setActiveAudioUrl("");
        setPreviewError("Unable to fetch YouTube preview. Please verify your video link.");
        setLoadingPreview(false);
      }
    } catch (err) {
      if (isStale()) return;
      if (previewAbortRef.current) previewAbortRef.current = null;
      // If backend is still initializing on app launch, silently auto-retry!
      if (retries > 0) {
        previewRetryTimeoutRef.current = setTimeout(() => {
          previewRetryTimeoutRef.current = null;
          if (isStale()) return;
          fetchYouTubePreview(urlToFetch, retries - 1, forceRefresh);
        }, 1200);
        return;
      }
      console.error("YouTube preview stream note:", err);
      setActiveVideoUrl("");
      setActiveAudioUrl("");
      setPreviewError("ClipVault engine is still initializing. Please wait a moment or click Retry Stream.");
      setLoadingPreview(false);
    }
  };

  useEffect(() => {
    setErrorMsg("");
    setPreviewError("");
    if (inputType !== "youtube") {
      setActiveAudioUrl("");
      if (localFilePath) {
        const localUrl = `http://127.0.0.1:8000/stream?path=${encodeURIComponent(localFilePath)}`;
        setActiveVideoUrl(localUrl);
        setPreviewError("");
      }
      return;
    }

    const videoId = extractYouTubeId(ytUrl);
    if (!videoId) {
      setActiveVideoUrl("");
      setActiveAudioUrl("");
      setPreviewError("");
      return;
    }

    let isMounted = true;
    const timer = setTimeout(() => {
      if (isMounted) {
        fetchYouTubePreview(ytUrl);
      }
    }, 100);

    return () => {
      isMounted = false;
      clearTimeout(timer);
    };
  }, [ytUrl, inputType, localFilePath]);

  // External URL sync event listener (e.g., from PhonePreview clean link button)
  useEffect(() => {
    const handleExternalUrl = (e: Event) => {
      const customEvent = e as CustomEvent<string>;
      if (customEvent.detail) {
        setYtUrl(customEvent.detail);
      }
    };
    window.addEventListener("clipvault-set-yt-url", handleExternalUrl);
    return () => window.removeEventListener("clipvault-set-yt-url", handleExternalUrl);
  }, []);

  // Run AI Clipper Pipeline
  const runClipper = async () => {
    setErrorMsg("");

    // Step 1: Detect if the active engine shown in the header requires an API key and verify it
    if (isKeyMissingForActiveEngine) {
      const missingKeyWarning = `Oops! You have not yet put any API key for ${activeEngineName}. Please enter your API key to proceed.`;
      setErrorMsg(missingKeyWarning);
      setExportNotice(`Key Required: ${activeEngineName}`);
      setTimeout(() => setExportNotice(""), 6000);
      setShowKeySettings(true);
      return;
    }

    // Step 2: Validate video input source
    const activeUrl = inputType === "youtube" ? ytUrl : localFilePath;
    if (!activeUrl) {
      setErrorMsg("Please provide a valid YouTube URL or select a local video file.");
      return;
    }

    // Step 3: Validate against private liked videos playlist URLs
    if (inputType === "youtube" && isLikedVideosUrl(ytUrl)) {
      const likedErr = "Liked Videos Playlist Link Detected: This link was copied from your private YouTube 'Liked videos' playlist (list=LL). YouTube blocks automated tools from accessing private playlists. Please click 'Clean Link' or use the direct video link instead.";
      setErrorMsg(likedErr);
      setExportNotice("Private playlist link cannot be processed.");
      setTimeout(() => setExportNotice(""), 8000);
      return;
    }

    setErrorMsg("");
    setRunning(true);
    setProgress(5);
    setStatusText("Initializing AI Clipper Engine...");
    setDone(false);

    // Start a fresh run generation and kill any leftover poller / in-flight POST from a
    // previous run, so a cancelled run can never re-arm polling.
    runGenerationRef.current += 1;
    const runGeneration = runGenerationRef.current;
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    pollInFlightRef.current = false;
    if (processAbortRef.current) {
      try { processAbortRef.current.abort(); } catch {}
      processAbortRef.current = null;
    }
    // A late response belongs to a cancelled/superseded run if either guard no longer matches
    const isStaleRun = () => runGeneration !== runGenerationRef.current;

    try {
      // STRICT VALIDATION & REJECTION: For Dual-Layer Split, a secondary/B-roll video MUST be imported/selected
      if (layout === "gameplay_bg") {
        if (!gameplayBgVideo || gameplayBgVideo.trim() === "") {
          const rejectMsg = "Rejection: No secondary video found! For 'Dual-Layer Split', you must import or select a secondary B-roll/background video before compiling.";
          setErrorMsg(rejectMsg);
          setExportNotice(rejectMsg);
          setTimeout(() => setExportNotice(""), 8000);
          setRunning(false);
          alert(rejectMsg);
          return;
        }
      }

      // Parse custom timestamps ONLY if duration mode is custom
      let customRange: number[] | null = null;
      let customRanges: number[][] | null = null;
      let calculatedTargetDuration = durationMode === "auto" ? (parseInt(targetDuration.toString()) || 30) : -1;

      if (durationMode === "custom") {
        const parseSecs = (str: string) => {
          if (!str) return null;
          const trimmed = str.trim();
          if (!trimmed) return null;
          if (!trimmed.includes(":")) {
            const num = parseFloat(trimmed);
            return isNaN(num) || num < 0 ? null : num;
          }
          const p = trimmed.split(":").map(Number);
          if (p.some(isNaN)) return null;
          const p0 = p[0] ?? 0;
          const p1 = p[1] ?? 0;
          const p2 = p[2] ?? 0;
          if (p.length === 2) return p0 * 60 + p1;
          if (p.length === 3) return p0 * 3600 + p1 * 60 + p2;
          return null;
        };

        const validRanges: number[][] = [];
        for (let i = 0; i < customSegments.length; i++) {
          const seg = customSegments[i];
          if (!seg) continue;
          const s = parseSecs(seg.start || (i === 0 ? startTs : ""));
          const e = parseSecs(seg.end || (i === 0 ? endTs : ""));

          if (s === null || e === null) {
            setErrorMsg(`Please enter both Start and End timestamps for Clip #${i + 1} (e.g. 0:15 and 1:45).`);
            setRunning(false);
            return;
          }
          if (e <= s) {
            setErrorMsg(`Clip #${i + 1}: End timestamp (${seg.end || endTs}) must be greater than Start timestamp (${seg.start || startTs}).`);
            setRunning(false);
            return;
          }
          validRanges.push([s, e]);
        }

        if (validRanges.length === 0) {
          setErrorMsg("Please define at least one valid timestamp segment.");
          setRunning(false);
          return;
        }

        customRanges = validRanges;
        customRange = validRanges[0] || null;
        if (validRanges[0]) {
          const firstRange = validRanges[0];
          calculatedTargetDuration = Math.max(1, Math.round((firstRange[1] ?? 0) - (firstRange[0] ?? 0)));
        }
      }

      // 0. Manual Studio Weekly Credit Verification ($11 Creator Pro: 3 clips/wk, $15 Max: unlimited)
      if (!isEffectivelyMax) {
        try {
          const creditRes = await fetch("http://127.0.0.1:8000/api/license/manual_studio_credits");
          if (creditRes.ok) {
            const creditData = await creditRes.json();
            if (creditData && !creditData.is_max && !creditData.allowed) {
              setStudioCredits(creditData);
              setShowCreatorMaxModal(true);
              setRunning(false);
              return;
            }
          }
        } catch {}
      }

      // 1. Trigger process (with a hard abort timeout so a hung engine can't freeze the UI at 5%)
      const processController = new AbortController();
      processAbortRef.current = processController;
      const processTimeoutId = setTimeout(() => processController.abort(), 30000);
      let startRes: Response;
      try {
        startRes = await fetch("http://127.0.0.1:8000/api/process", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: processController.signal,
          body: JSON.stringify({
            url: activeUrl,
            num_clips: durationMode === "custom" ? (customRanges ? customRanges.length : 1) : (parseInt(numClips.toString()) || 1),
            target_duration: calculatedTargetDuration,
            custom_range: customRange,
            custom_ranges: customRanges,
            topic: topicPrompt || null,
            quality,
            export_resolution: exportResolution || quality,
            aspect_ratio: aspectRatio,
            max_digital_zoom: maxDigitalZoom,
            min_crop_margin: minCropMargin,
            adaptive_crop: adaptiveCrop,
            enable_super_resolution: enableSuperResolution,
            diagnostic_mode: false,
            layout,
            camera_style: enableFaceTracker ? cameraStyle : "off",
            enable_face_tracker: enableFaceTracker,
            add_captions: addCaptions,
            caption_style: selectedEffectId,
            caption_y_pct: captionYPct / 100.0,
            add_bg_music: addBgMusic,
            bg_music_vol: bgMusicVol,
            bg_music_file: bgMusicFile || null,
            gameplay_bg_video: gameplayBgVideo || null,
            auto_sfx: autoSfx,
            yt_bypass: avoidCopyright,
            custom_folder_name: customFolderName || "Default",
            custom_file_name: exportFileName || null,
            output_dir: customOutputDir || null,
            transcription_language: transcriptionLanguage,
            api_key: isCloudEngine ? (activeEngineKey || null) : null,
            ai_engine: selectedEngine,
            custom_crop_boxes: layout === "custom_split" ? [
              { x: (cropTop.x / 456) * 100, y: (cropTop.y / 256) * 100, width: (cropTop.width / 456) * 100, height: (cropTop.height / 256) * 100, split_ratio: splitRatio },
              { x: (cropBottom.x / 456) * 100, y: (cropBottom.y / 256) * 100, width: (cropBottom.width / 456) * 100, height: (cropBottom.height / 256) * 100 }
            ] : null,
          }),
        });
      } finally {
        clearTimeout(processTimeoutId);
      }
      if (processAbortRef.current === processController) processAbortRef.current = null;

      // A run that was cancelled (or superseded) while the POST was in flight must not
      // touch state or start polling. This is the "cancel doesn't stop the chain" fix.
      if (isStaleRun()) return;

      if (!startRes.ok) {
        let errMsg = "Failed to start clipping task.";
        try {
          const errData = await startRes.json();
          errMsg = errData.detail || errData.message || errMsg;
        } catch {
          try {
            const errText = await startRes.text();
            errMsg = errText || errMsg;
          } catch {}
        }
        throw new Error(errMsg);
      }

      const { task_id } = await startRes.json();
      if (isStaleRun()) return;
      currentTaskIdRef.current = task_id;

      // Deduct 1 credit for Pro Manual Studio
      void fetch("http://127.0.0.1:8000/api/license/use_manual_studio_credit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_name: activeUrl || "manual_studio_clip" }),
      })
        .then((r) => r.json())
        .then((d) => {
          if (d && d.credits) setStudioCredits(d.credits);
        })
        .catch(() => {});

      // 2. Poll progress
      let consecutiveErrors = 0;
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
      pollInFlightRef.current = false;
      pollIntervalRef.current = setInterval(async () => {
        // In-flight guard: only one poll at a time, so responses cannot stack and let an
        // older response drag `progress` backwards.
        if (pollInFlightRef.current) return;
        // Stale-run / stale-task guard
        if (isStaleRun() || currentTaskIdRef.current !== task_id) return;
        pollInFlightRef.current = true;

        // Hard per-poll abort timeout so a hung engine can never wedge the UI at 5%
        const pollController = new AbortController();
        const pollTimeoutId = setTimeout(() => pollController.abort(), 10000);
        try {
          const pollRes = await fetch(`http://127.0.0.1:8000/api/progress/${task_id}`, {
            signal: pollController.signal,
          });
          clearTimeout(pollTimeoutId);
          // Ignore anything that arrived after a cancel / new run / different task
          if (isStaleRun() || currentTaskIdRef.current !== task_id) return;

          if (!pollRes.ok) {
            consecutiveErrors++;
            if (consecutiveErrors >= 3) {
              if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
              pollIntervalRef.current = null;
              setRunning(false);
              setStatusText("Task interrupted or server was restarted.");
              setProgress(0);
              setErrorMsg("The clipping task is no longer running on the server. Please start a new session.");
            }
            return;
          }
          consecutiveErrors = 0;
          const data = await pollRes.json();
          if (isStaleRun() || currentTaskIdRef.current !== task_id) return;
          if (data.status) {
            setStatusText(data.status);
            if (typeof data.status === "string" && data.status.startsWith("Finalized Clip")) {
              loadVaultClips(true);
            }
          }
          // Never let a late/older poll value move the bar backwards
          if (typeof data.progress === "number") setProgress(data.progress);

          if (data.completed) {
            if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
            currentTaskIdRef.current = null;
            setRunning(false);
            setDone(true);
            setIsPlaying(false);
            if (videoRef.current) {
              try { videoRef.current.pause(); } catch {}
            }
            const compiledClips = data.clips || [];
            setGeneratedClips(compiledClips);
            if (data.output_dir) setLastOutputFolder(data.output_dir);
            loadVaultClips(false);

            const firstClip = compiledClips[0];
            let formattedFirstClip: ClipMetadata | null = null;
            if (firstClip) {
              const rawDisk = typeof firstClip === "string" ? firstClip : (firstClip.path || "");
              const rawFilename = typeof firstClip === "string" ? firstClip : (firstClip.filename || firstClip.path || "Clip.mp4");
              const cleanFilename = (rawFilename.split(/[\\/]/).pop() || "Clip.mp4").split("?")[0];
              const cleanPath = rawDisk.replace(/^local:\/\/\/?/i, "");
              const streamUrl = cleanPath
                ? `http://127.0.0.1:8000/stream?path=${encodeURIComponent(cleanPath)}`
                : (firstClip.url || "");
              
              formattedFirstClip = {
                filename: cleanFilename,
                path: rawDisk,
                url: streamUrl,
                title: (typeof firstClip === "object" && firstClip.title) ? firstClip.title : `${data.title || "Viral Clip"} #1`,
                description: (typeof firstClip === "object" && firstClip.description) ? firstClip.description : "",
                duration: (typeof firstClip === "object" && typeof firstClip.duration === "number") ? firstClip.duration : 30,
                virality_score: (typeof firstClip === "object" && typeof firstClip.virality_score === "number") ? firstClip.virality_score : 95,
                sub_scores: (typeof firstClip === "object" && firstClip.sub_scores) ? firstClip.sub_scores : { hook: 96, flow: 94, value: 97, trend: 95 },
                folder: (!customFolderName || customFolderName === "Default" || customFolderName === "Main Library") ? "Default" : customFolderName,
                size_mb: (typeof firstClip === "object" && typeof firstClip.size_mb === "number") ? firstClip.size_mb : 0,
                created_at: Date.now() / 1000,
                thumbnail_url: (typeof firstClip === "object" && firstClip.thumbnail_url) ? firstClip.thumbnail_url : "",
              };
            }

            // Real-time broadcast: Immediately sync clips into Saved Clips Vault and update global task state
            window.dispatchEvent(
              new CustomEvent("clipvault-clips-updated", {
                detail: {
                  clips: compiledClips,
                  latestClip: formattedFirstClip,
                  source: "ai-clipper",
                  autoPlay: true,
                },
              })
            );
            window.dispatchEvent(
              new CustomEvent("clipvault-task-update", {
                detail: {
                  running: false,
                  done: true,
                  progress: 100,
                  statusText: "Clips successfully generated!",
                  clipCount: compiledClips.length || 1,
                },
              })
            );

            if (onGoToVault) {
              onGoToVault(formattedFirstClip || undefined);
            } else {
              if (formattedFirstClip) {
                setPreviewVaultClip(formattedFirstClip);
              }
              setViewMode("vault");
            }
            const clipCount = compiledClips.length || 1;
            triggerDesktopNotification(
              "Video Processing Complete",
              `Generated ${clipCount} clip(s) ready in ClipVault!`
            );
          } else if (data.cancelled) {
            if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
            currentTaskIdRef.current = null;
            setRunning(false);
            setStatusText(data.status || "Processing stopped.");
            setProgress(0);
            loadVaultClips();
            if (data.error) setErrorMsg(data.error);
          } else if (data.error) {
            if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
            currentTaskIdRef.current = null;
            setRunning(false);
            const errLower = (data.error || "").toLowerCase();
            if (data.is_rate_limit || errLower.includes("limit") || errLower.includes("quota") || errLower.includes("429")) {
              setShowRateLimitModal(true);
            }
            setErrorMsg(data.error);
          }
        } catch (err: any) {
          clearTimeout(pollTimeoutId);
          // transient poll error / abort timeout: keep polling unless the run is gone
          if (err?.name === "AbortError" && !isStaleRun()) {
            consecutiveErrors++;
          }
        } finally {
          pollInFlightRef.current = false;
        }
      }, 1000);
    } catch (err: any) {
      if (pollIntervalRef.current) clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
      if (isStaleRun()) return; // cancelled mid-flight: don't overwrite the cancel state
      setRunning(false);
      let msg = err.message || "An unexpected error occurred.";
      if (err?.name === "AbortError") {
        msg = "The ClipVault engine did not respond in time. Please try again in a moment.";
      } else if (msg.includes("Failed to fetch") || msg.includes("NetworkError") || msg.includes("network")) {
        msg = "ClipVault Multi-Lingual AI Engine is initializing. Please try again in a moment.";
      }
      const msgLower = msg.toLowerCase();
      if (msgLower.includes("limit") || msgLower.includes("quota") || msgLower.includes("429")) {
        setShowRateLimitModal(true);
      }
      setErrorMsg(msg);
    }
  };

  const cancelClipper = () => {
    // Invalidate the run generation FIRST: any late POST/poll response from this run is now stale
    runGenerationRef.current += 1;
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    pollInFlightRef.current = false;
    // Abort the in-flight POST so it cannot resolve and re-arm a new polling interval
    if (processAbortRef.current) {
      try { processAbortRef.current.abort(); } catch {}
      processAbortRef.current = null;
    }
    // Instantly update UI so user is never locked or frozen
    setRunning(false);
    setStatusText("Processing cancelled by user.");
    setProgress(0);

    const taskId = currentTaskIdRef.current;
    currentTaskIdRef.current = null;
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 2500);
      fetch(`http://127.0.0.1:8000/api/cancel`, { method: "POST", signal: controller.signal })
        .catch(() => {})
        .finally(() => clearTimeout(timeout));
      if (taskId) {
        fetch(`http://127.0.0.1:8000/api/cancel/${taskId}`, { method: "POST" }).catch(() => {});
      }
    } catch (err) {
      console.error("Failed to cancel clipping task:", err);
    }
    // Load vault silently without locking the UI with a full-screen spinner
    loadVaultClips(true);
  };

  const openOutputFolder = async (specificFolder?: string) => {
    try {
      let target = specificFolder || lastOutputFolder || customOutputDir || "";
      if (target === "all" || target === "Default" || target === "Main Library" || target === "root") {
        target = lastOutputFolder || "";
      }
      if (target && !target.includes(":") && !target.startsWith("/") && lastOutputFolder) {
        target = `${lastOutputFolder}/${target}`;
      }
      let electronOpened = false;
      if ((window as any).electronAPI?.openPath) {
        electronOpened = await (window as any).electronAPI.openPath(target);
      }
      if (!electronOpened) {
        await fetch("http://127.0.0.1:8000/api/open_folder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ folder_path: target }),
        });
      }
      setExportNotice("Opened folder in Explorer!");
      setTimeout(() => setExportNotice(""), 3000);
    } catch (err) {
      console.error("Failed to open output folder:", err);
    }
  };

  const chooseCustomDirectory = async () => {
    try {
      if ((window as any).electronAPI?.selectDirectory) {
        const selected = await (window as any).electronAPI.selectDirectory(customOutputDir);
        if (selected) {
          setCustomOutputDir(selected);
          setLastOutputFolder(selected);
          try {
            localStorage.setItem("clipvault_custom_output_dir", selected);
          } catch {}
          loadVaultClips();
        }
      }
    } catch (err) {
      console.error("Failed to select directory:", err);
    }
  };

  const deleteVaultClip = async (filePath: string) => {
    if (!filePath) return;
    const decodedPath = safeDecodeURIComponent(filePath);
    const cleanName = decodedPath.split(/[/\\]/).pop() || decodedPath;
    const cleanStem = cleanName.replace(/\.[^/.]+$/, "");

    // 1. Immediately disconnect any HTML5 video elements in the DOM to release OS file locks
    if (typeof document !== "undefined") {
      document.querySelectorAll("video").forEach((v) => {
        try {
          const s = safeDecodeURIComponent(v.currentSrc || v.src || "");
          if (s.includes(cleanName) || s.includes(cleanStem)) {
            v.pause();
            v.removeAttribute("src");
            v.load();
          }
        } catch {}
      });
    }

    // 2. Clear preview modal immediately if viewing this clip
    setPreviewVaultClip((cur) => {
      if (!cur) return null;
      const curPath = safeDecodeURIComponent(String(cur.path || ""));
      const curName = safeDecodeURIComponent(String(cur.filename || ""));
      return (curPath === decodedPath || curName === cleanName || curPath.includes(cleanName)) ? null : cur;
    });

    // 3. Optimistically remove from both vaultClips and generatedClips immediately
    setVaultClips((prev) =>
      prev.filter((c) => {
        if (!c) return false;
        const cPath = safeDecodeURIComponent(String(c.path || ""));
        const cName = safeDecodeURIComponent(String(c.filename || ""));
        if (cPath === decodedPath || cName === cleanName || cPath.endsWith(cleanName)) {
          return false;
        }
        return true;
      })
    );
    setGeneratedClips((prev) =>
      prev.filter((c) => {
        if (!c) return false;
        const p = safeDecodeURIComponent(typeof c === "object" ? String(c.path || c.url || "") : String(c || ""));
        return p !== decodedPath && !p.endsWith(cleanName);
      })
    );
    setSelectedClipPaths((prev) => prev.filter((p) => safeDecodeURIComponent(p) !== decodedPath));

    // 4. Send delete request to backend
    try {
      const res = await fetch("http://127.0.0.1:8000/api/delete_clip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: decodedPath, file_path: decodedPath, filename: cleanName }),
      });
      const data = await res.json().catch(() => ({}));
      if (data.success && (data.deleted_count === undefined || data.deleted_count > 0)) {
        setExportNotice("Clip deleted permanently!");
        setTimeout(() => setExportNotice(""), 3000);
        setTimeout(() => loadVaultClips(true), 150);
      } else {
        setExportNotice(data.error || "Failed to delete clip");
        setTimeout(() => setExportNotice(""), 3000);
      }
    } catch (err) {
      console.error("Failed to delete clip:", err);
    }
  };

  const deleteVaultClips = async (filePaths: string[]) => {
    if (!filePaths || filePaths.length === 0) return;
    const decodedPaths = filePaths.map((fp) => safeDecodeURIComponent(fp));
    const names = decodedPaths.map((fp) => fp.split(/[/\\]/).pop() || fp);

    // 1. Immediately disconnect any HTML5 video elements in the DOM to release OS file locks
    if (typeof document !== "undefined") {
      document.querySelectorAll("video").forEach((v) => {
        try {
          const s = safeDecodeURIComponent(v.currentSrc || v.src || "");
          if (names.some((n) => s.includes(n))) {
            v.pause();
            v.removeAttribute("src");
            v.load();
          }
        } catch {}
      });
    }

    setPreviewVaultClip(null);

    // 2. Optimistic filter
    setVaultClips((prev) =>
      prev.filter((c) => {
        if (!c) return false;
        const cPath = safeDecodeURIComponent(String(c.path || ""));
        const cName = safeDecodeURIComponent(String(c.filename || ""));
        return !decodedPaths.includes(cPath) && !names.includes(cName) && !names.some((n) => cPath.endsWith(n));
      })
    );
    setGeneratedClips((prev) =>
      prev.filter((c) => {
        if (!c) return false;
        const p = safeDecodeURIComponent(typeof c === "object" ? String(c.path || c.url || "") : String(c || ""));
        return !decodedPaths.includes(p) && !names.some((n) => p.endsWith(n));
      })
    );
    setSelectedClipPaths([]);

    try {
      const res = await fetch("http://127.0.0.1:8000/api/delete_clip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: decodedPaths }),
      });
      const data = await res.json().catch(() => ({}));
      if (data.success && (data.deleted_count === undefined || data.deleted_count > 0)) {
        setExportNotice(`${data.deleted_count || decodedPaths.length} clip(s) deleted permanently!`);
        setTimeout(() => setExportNotice(""), 3000);
        setTimeout(() => loadVaultClips(true), 150);
      } else {
        setExportNotice(data.error || "Failed to batch delete clips");
        setTimeout(() => setExportNotice(""), 3000);
      }
    } catch (err) {
      console.error("Failed to batch delete clips:", err);
    }
  };

  const handleMoveClips = async (clipPaths: string[], targetFolder: string) => {
    if (!clipPaths || clipPaths.length === 0) return;
    const cleanTarget = (targetFolder === "all" || targetFolder === "root" || targetFolder === "Default" || targetFolder === "Main Library") ? "Default" : targetFolder;
    const names = clipPaths.map((p) => p.split(/[/\\]/).pop() || p);

    // Optimistically update clip folder so it instantly leaves the source directory view
    setVaultClips((prev) =>
      prev.map((c) => {
        if (!c) return c;
        const cPath = String(c.path || "");
        const cName = String(c.filename || "");
        if (clipPaths.includes(cPath) || names.includes(cName)) {
          return { ...c, folder: cleanTarget };
        }
        return c;
      })
    );

    try {
      const res = await fetch("http://127.0.0.1:8000/api/move_clips", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_paths: clipPaths, target_folder: cleanTarget }),
      });
      if (res.ok) {
        setMoveModalClips(null);
        setSelectedClipPaths([]);
        setExportNotice(`Moved ${clipPaths.length} clip(s) to "${cleanTarget === "Default" ? "Default (Root)" : cleanTarget}"`);
        setTimeout(() => setExportNotice(""), 3500);
        loadVaultClips(true); // Silent sync
      }
    } catch (err) {
      console.error("Failed to move clips:", err);
    }
  };

  const openNewSubfolderModal = (parentFolder: string = "root") => {
    setNewFolderParent(parentFolder);
    setNewFolderNameInput("");
    setShowNewFolderModal(true);
  };

  const handleDeleteFolder = async (folderName: string) => {
    if (!folderName || folderName === "all" || folderName === "Default" || folderName === "Main Library") return;
    setVaultFolders((prev) => prev.filter((f) => f !== folderName && !f.startsWith(`${folderName}/`)));
    if (vaultSelectedFolder === folderName || vaultSelectedFolder.startsWith(`${folderName}/`)) {
      setVaultSelectedFolder("all");
    }
    try {
      const res = await fetch("http://127.0.0.1:8000/api/delete_folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder_name: folderName }),
      });
      const data = await res.json().catch(() => ({}));
      if (data.success) {
        setExportNotice(`Folder "${folderName}" deleted.`);
        setTimeout(() => setExportNotice(""), 3000);
        loadVaultClips(true);
      }
    } catch (err) {
      console.error("Failed to delete folder:", err);
    }
  };

  const handleCreateFolder = async () => {
    if (!newFolderNameInput.trim()) return;
    try {
      const res = await fetch("http://127.0.0.1:8000/api/create_folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          folder_name: newFolderNameInput.trim(),
          parent_folder: newFolderParent !== "root" ? newFolderParent : "",
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (data.success) {
        setShowNewFolderModal(false);
        const createdName = data.folder_name || data.folder || newFolderNameInput.trim();
        setVaultFolders((prev) => Array.from(new Set([...prev, createdName])));
        setVaultSelectedFolder(createdName);
        setNewFolderNameInput("");
        setNewFolderParent("root");
        setExportNotice(`Folder "${createdName}" created successfully!`);
        setTimeout(() => setExportNotice(""), 3000);
        loadVaultClips(true);
      }
    } catch (err) {
      console.error("Failed to create folder:", err);
    }
  };

  const handleRenameFolder = async (oldFolder: string, newName: string) => {
    if (!oldFolder || !newName.trim()) return;
    try {
      const res = await fetch("http://127.0.0.1:8000/api/rename_folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ old_folder: oldFolder, new_name: newName.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (data.success) {
        setExportNotice(`Renamed folder to "${data.new_folder}".`);
        setTimeout(() => setExportNotice(""), 3000);
        if (vaultSelectedFolder === oldFolder) {
          setVaultSelectedFolder(data.new_folder);
        }
        loadVaultClips(true);
      } else {
        alert(data.error || "Failed to rename folder");
      }
    } catch (err) {
      console.error("Failed to rename folder:", err);
    }
  };

  const handleImportClips = async (files: FileList, targetFolder: string) => {
    if (!files || files.length === 0) return;
    let count = 0;
    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      if (!file || !file.name.match(/\.(mp4|mov|webm|mkv)$/i)) continue;
      const formData = new FormData();
      formData.append("file", file);
      formData.append("target_folder", targetFolder || "Default");
      try {
        const res = await fetch("http://127.0.0.1:8000/api/import_clip", {
          method: "POST",
          body: formData,
        });
        if (res.ok) count++;
      } catch (err) {
        console.error("Failed to import file:", err);
      }
    }
    if (count > 0) {
      setExportNotice(`Imported ${count} video(s) into ${targetFolder || "Default"}!`);
      setTimeout(() => setExportNotice(""), 3000);
      loadVaultClips(true);
    }
  };

  const handleDuplicateClip = async (filePath: string) => {
    if (!filePath) return;
    try {
      const res = await fetch("http://127.0.0.1:8000/api/duplicate_clip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_path: filePath, path: filePath }),
      });
      const data = await res.json().catch(() => ({}));
      if (data.success) {
        setExportNotice(`Duplicated "${data.filename}" successfully!`);
        setTimeout(() => setExportNotice(""), 3000);
        loadVaultClips(true);
      } else {
        alert(data.error || "Failed to duplicate clip");
      }
    } catch (err) {
      console.error("Failed to duplicate clip:", err);
    }
  };

  const handleSortGeneratedClips = async () => {
    setIsSortingGallery(true);
    try {
      const checkedPaths = gallerySelectedClips.map((i) => generatedClips[i]?.path || generatedClips[i]).filter(Boolean);
      const uncheckPaths = generatedClips
        .filter((_, i) => !gallerySelectedClips.includes(i))
        .map((c) => c?.path || c)
        .filter(Boolean);

      const targetPrimary = galleryTargetFolder.trim() || customFolderName.trim() || "Highlights";
      const targetRandom = galleryRandomFolder.trim() || "Random & Unsorted";

      if (checkedPaths.length > 0) {
        await handleMoveClips(checkedPaths, targetPrimary);
      }
      if (uncheckPaths.length > 0) {
        await handleMoveClips(uncheckPaths, targetRandom);
      }
      setExportNotice(`Clips organized into "${targetPrimary}" and "${targetRandom}"!`);
      setTimeout(() => setExportNotice(""), 5000);
      loadVaultClips();
    } catch (err) {
      console.error("Failed to sort gallery:", err);
    } finally {
      setIsSortingGallery(false);
    }
  };

  // Caption Drag Handler
  const startCaptionDrag = (e: React.MouseEvent) => {
    e.preventDefault();
    setIsDraggingCaption(true);
    const startY = e.clientY;
    const startPct = captionYPct;

    const onMouseMove = (moveEvt: MouseEvent) => {
      const deltaY = moveEvt.clientY - startY;
      const newPct = Math.max(10, Math.min(90, Math.round(startPct + deltaY / 5.5)));
      setCaptionYPct(newPct);
    };

    const onMouseUp = () => {
      setIsDraggingCaption(false);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  return (
    <div ref={screenContainerRef} className="h-screen w-screen flex flex-col font-['Inter',sans-serif] overflow-hidden bg-[#050505] select-none">
      {/* Background Glow */}
      <div
        className="pointer-events-none fixed inset-0 z-0"
        style={{
          background: "radial-gradient(ellipse 50% 40% at 50% 0%, rgba(0,255,102,0.07) 0%, transparent 70%)",
        }}
      />

      {/* Header Bar */}
      <header
        className="relative z-10 flex items-center justify-between pl-8 pt-2 h-14 flex-shrink-0 border-b border-white/10 bg-[#080c14] backdrop-blur-xl"
        style={{ paddingRight: "150px" }}
      >
        <div className="flex items-center gap-4">
          <button
            onClick={onBack}
            className="flex items-center gap-2 text-sm text-gray-400 hover:text-white transition-colors cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" /> Back
          </button>
          <div className="w-px h-5 bg-white/10" />
          <div className="flex items-center gap-2.5">
            <span className="text-white font-bold text-base">ClipVault Pro</span>
            <span className="text-[10px] font-extrabold px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/25 tracking-wide">
              PRO
            </span>
          </div>

          {/* Standalone Saved Vault Shortcut (Decoupled from Studio tabs) with dynamic bump animation */}
          <div className="relative">
            <button
              type="button"
              onClick={() => {
                if (onGoToVault) {
                  onGoToVault();
                } else {
                  setViewMode("vault");
                  loadVaultClips(true);
                }
              }}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-bold transition-all duration-300 cursor-pointer ml-2 shadow-sm ${
                vaultBumping
                  ? "bg-emerald-500/25 border-emerald-400 text-emerald-300 ring-2 ring-emerald-400/80 shadow-[0_0_25px_rgba(52,211,153,0.6)] scale-105"
                  : "bg-white/5 hover:bg-emerald-500/15 text-gray-300 hover:text-emerald-400 border-white/10 hover:border-emerald-500/30"
              }`}
              title="Open Dedicated Saved Clips Vault"
            >
              <FolderCheck className={`w-3.5 h-3.5 ${vaultBumping ? "text-emerald-300 animate-bounce" : "text-emerald-400"}`} />
              <span>Saved Vault</span>
              {vaultClips.length > 0 && (
                <span
                  className={`text-[10px] px-2 py-0.5 rounded-full font-black transition-all ${
                    vaultBumping
                      ? "bg-emerald-400 text-black scale-125 shadow-md animate-pulse"
                      : "bg-white/10 text-gray-300"
                  }`}
                >
                  {vaultClips.length}
                </span>
              )}
            </button>

            {/* Flying Celebratory Notification Badge */}
            {vaultBumping && newClipsAddedCount && (
              <div className="absolute -top-7 right-0 z-20 flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emerald-400 text-black text-[11px] font-black shadow-[0_4px_15px_rgba(52,211,153,0.6)] animate-bounce pointer-events-none whitespace-nowrap">
                <Sparkles className="w-3 h-3 fill-black text-black" />
                <span>+{newClipsAddedCount} New!</span>
              </div>
            )}
          </div>
        </div>

        {/* Pro Manual Studio Credit Status & Engine */}
        <div className="flex items-center gap-3">
          {/* Pro Manual Studio Credit Status / Upgrade Badge (Only shown when on limited credit plan, removed for Creator Max) */}
          {!isEffectivelyMax && effectiveStudioCredits && (
            <button
              type="button"
              onClick={() => setShowCreatorMaxModal(true)}
              className={`flex items-center gap-2 px-3 py-1.5 rounded-xl border text-xs font-bold transition-all cursor-pointer ${
                effectiveStudioCredits.remaining > 0
                  ? "bg-white/5 border-emerald-500/30 text-white hover:border-emerald-500"
                  : "bg-amber-500/10 border-amber-500/40 text-amber-300 hover:bg-amber-500/20"
              }`}
            >
              <Sparkles className="w-3.5 h-3.5 text-emerald-400" />
              <span>
                {`Pro Editor: ${effectiveStudioCredits.remaining}/3 Weekly Clips`}
              </span>
              <span className="text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-white/10 text-zinc-300">
                {effectiveStudioCredits.remaining > 0 ? "Upgrade" : `Resets in ${effectiveStudioCredits.resets_in_days}d`}
              </span>
            </button>
          )}

          <button
            id="tour-step-3-engine"
            type="button"
            onClick={() => setShowKeySettings(!showKeySettings)}
            className={`flex items-center gap-2 px-3.5 py-1.5 rounded-xl border text-xs text-white transition-all cursor-pointer shadow-md ${
              isKeyMissingForActiveEngine
                ? "bg-emerald-500/15 border-emerald-400 hover:bg-emerald-500/25 shadow-emerald-400/10"
                : "bg-white/5 hover:bg-white/10 border-emerald-400/30"
            }`}
          >
            <Cpu className="w-3.5 h-3.5 text-emerald-400" />
            <span className="font-bold text-gray-300">Engine:</span>
            <span className="text-emerald-400 font-bold">
              {(AI_ENGINES.find((e) => e.id === selectedEngine) || AI_ENGINES[0])?.name || "AI Engine"}
            </span>
            <span className={`text-[9px] px-1.5 py-0.5 rounded-md font-extrabold uppercase ${
              byokMode === "local" 
                ? "bg-white/10 text-gray-300 border border-white/20"
                : isKeyMissingForActiveEngine
                ? "bg-emerald-400/20 text-emerald-300 border border-emerald-400/40 animate-pulse"
                : "bg-emerald-400 text-black shadow-sm"
            }`}>
              {byokMode === "local" ? "Local GPU / QSV" : isKeyMissingForActiveEngine ? "Key Missing (API)" : "Cloud AI (API)"}
            </span>
          </button>
        </div>
      </header>

      {/* BYOK Settings Modal */}
      <EngineSettingsModal
        isOpen={showKeySettings}
        onClose={() => setShowKeySettings(false)}
        engines={AI_ENGINES}
        selectedEngine={selectedEngine}
        onSelectEngine={setSelectedEngine}
        byokMode={byokMode}
        setByokMode={setByokMode}
        anthropicKey={anthropicKey}
        setAnthropicKey={setAnthropicKey}
        higgsfieldKey={higgsfieldKey}
        setHiggsfieldKey={setHiggsfieldKey}
        seeDanceKey={seeDanceKey}
        setSeeDanceKey={setSeeDanceKey}
        openAiKey={openAiKey}
        setOpenAiKey={setOpenAiKey}
        geminiKey={geminiKey}
        setGeminiKey={setGeminiKey}
        groqKey={groqKey}
        setGroqKey={setGroqKey}
        deepseekKey={deepseekKey}
        setDeepseekKey={setDeepseekKey}
        moonlightKey={moonlightKey}
        setMoonlightKey={setMoonlightKey}
        qwenKey={qwenKey}
        setQwenKey={setQwenKey}
        customBaseUrl={customBaseUrl}
        setCustomBaseUrl={setCustomBaseUrl}
      />

      {/* Clean API Key Limit Security Modal */}
      {showRateLimitModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-md animate-fadeIn">
          <div className="relative w-full max-w-[480px] rounded-3xl bg-[#0d0d0f] border border-emerald-400/30 shadow-[0_0_50px_rgba(0,255,102,0.15)] overflow-hidden p-6 space-y-4 text-left">
            <div className="flex items-center gap-3">
              <div className="p-3 rounded-2xl bg-emerald-400/10 border border-emerald-400/20 text-emerald-400">
                <AlertCircle className="w-6 h-6" />
              </div>
              <div>
                <h3 className="text-white font-bold text-sm">
                  API Key Rate Limit Reached
                </h3>
                <p className="text-[11px] text-gray-400">
                  Protected AI Provider Quota Notification
                </p>
              </div>
            </div>

            <div className="p-3.5 rounded-2xl bg-white/[0.03] border border-white/5 space-y-1.5 text-xs text-gray-300 leading-relaxed">
              <p className="font-semibold text-emerald-300">
                Oh no! Your API key is at its limit already.
              </p>
              <p className="text-[11px] text-gray-400">
                Your source code, system environment, and private credentials remain completely secure and hidden. You can immediately switch to your computer&apos;s free on-device hardware or update your API key in settings.
              </p>
            </div>

            <div className="space-y-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  setByokMode("local");
                  setSelectedEngine("intel_ai");
                  setShowRateLimitModal(false);
                  setErrorMsg("");
                }}
                className="w-full py-2.5 px-4 rounded-xl bg-emerald-400 text-black font-bold text-xs hover:bg-emerald-300 transition-all cursor-pointer shadow-md flex items-center justify-center gap-2"
              >
                <HardDrive className="w-4 h-4" />
                <span>Switch to Free Local GPU / NPU Mode</span>
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowRateLimitModal(false);
                  setShowKeySettings(true);
                }}
                className="w-full py-2 px-4 rounded-xl bg-white/10 hover:bg-white/15 text-white font-bold text-xs transition-all cursor-pointer border border-white/10 flex items-center justify-center gap-2"
              >
                <Cpu className="w-3.5 h-3.5 text-emerald-400" />
                <span>Update API Key in Settings</span>
              </button>

              <button
                type="button"
                onClick={() => setShowRateLimitModal(false)}
                className="w-full py-1.5 text-center text-xs text-gray-500 hover:text-gray-300 transition-all cursor-pointer"
              >
                Dismiss
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main View Area */}
      <div className="flex-1 flex overflow-hidden relative">
        {viewMode === "setup" && (
          <>
            {cropModalOpen !== "none" ? (
              <div className="w-[520px] flex-shrink-0 border-r border-white/5 overflow-y-auto px-8 py-6 bg-[#070707] flex flex-col">
                <CropEditorModal
                  isOpen={true}
                  onClose={() => setCropModalOpen("none")}
                  activeVideoUrl={activeVideoUrl}
                  ytUrl={ytUrl}
                  cropTop={cropTop}
                  setCropTop={setCropTop}
                  cropBottom={cropBottom}
                  setCropBottom={setCropBottom}
                  splitRatio={splitRatio}
                  setSplitRatio={setSplitRatio}
                  aspectRatio={aspectRatio}
                  mediaDuration={mediaDuration}
                  durationMode={durationMode}
                  setDurationMode={setDurationMode}
                  startTs={startTs}
                  setStartTs={setStartTs}
                  endTs={endTs}
                  setEndTs={setEndTs}
                  currentTime={currentTime}
                  setCurrentTime={setCurrentTime}
                  isPlaying={isPlaying}
                  setIsPlaying={setIsPlaying}
                  isMuted={isMuted}
                  setIsMuted={setIsMuted}
                />
              </div>
            ) : (
              <SetupSidebar
                inputType={inputType}
                setInputType={setInputType}
                ytUrl={ytUrl}
                setYtUrl={setYtUrl}
                localFilePath={localFilePath}
                setLocalFilePath={setLocalFilePath}
                setActiveVideoUrl={setActiveVideoUrl}
                mediaDuration={mediaDuration}
                quality={quality}
                setQuality={setQuality}
                exportResolution={exportResolution}
                setExportResolution={setExportResolution}
                aspectRatio={aspectRatio}
                setAspectRatio={setAspectRatio}
                maxDigitalZoom={maxDigitalZoom}
                setMaxDigitalZoom={setMaxDigitalZoom}
                adaptiveCrop={adaptiveCrop}
                setAdaptiveCrop={setAdaptiveCrop}
                enableSuperResolution={enableSuperResolution}
                setEnableSuperResolution={setEnableSuperResolution}
                layout={layout}
                setLayout={setLayout}
                setCropModalOpen={setCropModalOpen}
                cameraStyle={cameraStyle}
                setCameraStyle={setCameraStyle}
                enableFaceTracker={enableFaceTracker}
                setEnableFaceTracker={setEnableFaceTracker}
                durationMode={durationMode}
                setDurationMode={setDurationMode}
                numClips={numClips}
                setNumClips={setNumClips}
                targetDuration={targetDuration}
                setTargetDuration={setTargetDuration}
                topicPrompt={topicPrompt}
                setTopicPrompt={setTopicPrompt}
                customOutputDir={customOutputDir}
                setCustomOutputDir={setCustomOutputDir}
                chooseCustomDirectory={chooseCustomDirectory}
                customFolderName={customFolderName}
                setCustomFolderName={setCustomFolderName}
                vaultFolders={vaultFolders}
                exportFileName={exportFileName}
                setExportFileName={setExportFileName}
                transcriptionLanguage={transcriptionLanguage}
                setTranscriptionLanguage={setTranscriptionLanguage}
                autoBroll={autoBroll}
                setAutoBroll={setAutoBroll}
                addBgMusic={addBgMusic}
                setAddBgMusic={setAddBgMusic}
                bgMusicVol={bgMusicVol}
                setBgMusicVol={setBgMusicVol}
                autoSfx={autoSfx}
                setAutoSfx={setAutoSfx}
                addCaptions={addCaptions}
                setAddCaptions={setAddCaptions}
                captionYPct={captionYPct}
                setCaptionYPct={setCaptionYPct}
                selectedEffectId={selectedEffectId}
                setSelectedEffectId={setSelectedEffectId}
                onHoverEffectId={setHoveredEffectId}
                avoidCopyright={avoidCopyright}
                setAvoidCopyright={setAvoidCopyright}
                customSegments={customSegments}
                setCustomSegments={setCustomSegments}
                activeSegmentId={activeSegmentId}
                setActiveSegmentId={setActiveSegmentId}
                startTs={startTs}
                setStartTs={setStartTs}
                endTs={endTs}
                setEndTs={setEndTs}
                running={running}
                statusText={statusText}
                progress={progress}
                runClipper={runClipper}
                done={done}
                errorMsg={errorMsg}
                generatedClips={generatedClips}
                setViewMode={setViewMode}
                onCancel={cancelClipper}
                gameplayBgVideo={gameplayBgVideo}
                setGameplayBgVideo={setGameplayBgVideo}
                backgroundVideos={backgroundVideos}
                onUploadBackgroundVideo={handleUploadBackgroundVideo}
                bgMusicFile={bgMusicFile}
                setBgMusicFile={setBgMusicFile}
                backgroundTracks={backgroundTracks}
                onUploadBackgroundMusic={handleUploadBackgroundMusic}
                isKeyMissingForActiveEngine={isKeyMissingForActiveEngine}
                activeEngineName={activeEngineName}
                onOpenEngineSettings={() => setShowKeySettings(true)}
                onClearError={() => setErrorMsg("")}
                onPlaySegment={handlePlaySegment}
                isPlaying={isPlaying}
                onTogglePlay={() => setIsPlaying((prev) => !prev)}
                onTriggerAiAutoFind={handleTriggerAiAutoFind}
              />
            )}

            <PhonePreview
              activeVideoUrl={activeVideoUrl}
              activeAudioUrl={activeAudioUrl}
              ytUrl={ytUrl}
              localFilePath={localFilePath}
              loadingPreview={loadingPreview}
              previewError={previewError}
              onRetryPreview={() => fetchYouTubePreview(ytUrl, 4, true)}
              isProcessing={running}
              progress={progress}
              layout={layout}
              aspectRatio={aspectRatio}
              isMuted={isMuted}
              setIsMuted={setIsMuted}
              videoRef={videoRef}
              addCaptions={addCaptions}
              captionYPct={captionYPct}
              isDraggingCaption={isDraggingCaption}
              startCaptionDrag={startCaptionDrag}
              selectedEffectId={hoveredEffectId || selectedEffectId}
              isPreviewingEffect={Boolean(hoveredEffectId)}
              hoveredEffectName={
                SUBTITLE_PRESETS.find((p) => p.id === (hoveredEffectId || selectedEffectId))?.name || ""
              }
              cropTop={cropTop}
              cropBottom={cropBottom}
              splitRatio={splitRatio}
              setSplitRatio={setSplitRatio}
              mediaDuration={mediaDuration}
              durationMode={durationMode}
              setDurationMode={setDurationMode}
              customSegments={customSegments}
              setCustomSegments={setCustomSegments}
              activeSegmentId={activeSegmentId}
              setActiveSegmentId={setActiveSegmentId}
              startTs={startTs}
              setStartTs={setStartTs}
              endTs={endTs}
              setEndTs={setEndTs}
              currentTime={currentTime}
              setCurrentTime={setCurrentTime}
              isPlaying={isPlaying}
              setIsPlaying={setIsPlaying}
              isCropEditorOpen={cropModalOpen !== "none"}
              onCancel={cancelClipper}
              gameplayBgVideo={gameplayBgVideo}
              onPlaySegment={handlePlaySegment}
              onOpenEngineSettings={() => setShowKeySettings(true)}
              activeEngineKey={activeEngineKey}
              isKeyMissingForActiveEngine={isKeyMissingForActiveEngine}
              selectedEngine={selectedEngine}
              activeEngineName={activeEngineName}
              isAskStudioOpen={isAskStudioOpen}
              setIsAskStudioOpen={setIsAskStudioOpen}
              autoAskQuery={autoAskQuery}
              setAutoAskQuery={setAutoAskQuery}
            />
          </>
        )}

        {viewMode === "gallery" && (
          <GalleryView
            generatedClips={generatedClips}
            onBackToEditor={() => setViewMode("setup")}
            openOutputFolder={openOutputFolder}
            lastOutputFolder={lastOutputFolder}
            exportNotice={exportNotice}
            setExportNotice={setExportNotice}
            gallerySelectedClips={gallerySelectedClips}
            setGallerySelectedClips={setGallerySelectedClips}
            galleryTargetFolder={galleryTargetFolder}
            setGalleryTargetFolder={setGalleryTargetFolder}
            galleryRandomFolder={galleryRandomFolder}
            setGalleryRandomFolder={setGalleryRandomFolder}
            customFolderName={customFolderName}
            handleSortGeneratedClips={handleSortGeneratedClips}
            isSortingGallery={isSortingGallery}
            onSelectClip={(idx) => {
              setActiveClipIndex(idx);
              setViewMode("details");
            }}
            onDeleteClip={(path, idx) => {
              setGeneratedClips((prev) => prev.filter((_, i) => i !== idx));
              if (path) deleteVaultClip(path);
            }}
          />
        )}

        {viewMode === "vault" && (
          <SavedClipsVault
            vaultClips={vaultClips}
            vaultFolders={vaultFolders}
            vaultLoading={vaultLoading}
            vaultError={vaultError}
            vaultSearch={vaultSearch}
            setVaultSearch={setVaultSearch}
            vaultSelectedFolder={vaultSelectedFolder}
            setVaultSelectedFolder={setVaultSelectedFolder}
            selectedClipPaths={selectedClipPaths}
            setSelectedClipPaths={setSelectedClipPaths}
            draggedClipPath={draggedClipPath}
            setDraggedClipPath={setDraggedClipPath}
            onDropOnFolder={(e, folder) => {
              e.preventDefault();
              const rawData = e.dataTransfer.getData("text/plain") || draggedClipPath;
              if (!rawData) return;
              try {
                const parsed = JSON.parse(rawData);
                if (Array.isArray(parsed)) {
                  handleMoveClips(parsed, folder);
                  setSelectedClipPaths([]);
                  return;
                }
              } catch {}
              if (selectedClipPaths.includes(rawData) && selectedClipPaths.length > 1) {
                handleMoveClips(selectedClipPaths, folder);
                setSelectedClipPaths([]);
              } else {
                handleMoveClips([rawData], folder);
              }
            }}
            setShowNewFolderModal={setShowNewFolderModal}
            openOutputFolder={openOutputFolder}
            chooseCustomDirectory={chooseCustomDirectory}
            customOutputDir={customOutputDir}
            lastOutputFolder={lastOutputFolder}
            exportNotice={exportNotice}
            setExportNotice={setExportNotice}
            setMoveModalClips={setMoveModalClips}
            deleteVaultClip={deleteVaultClip}
            deleteVaultClips={deleteVaultClips}
            deleteFolder={handleDeleteFolder}
            openNewSubfolderModal={openNewSubfolderModal}
            onRenameFolder={handleRenameFolder}
            onImportClips={handleImportClips}
            onDuplicateClip={handleDuplicateClip}
            setPreviewVaultClip={setPreviewVaultClip}
            onBackToEditor={() => setViewMode("setup")}
            onStartVaultTour={onStartVaultTour}
            onRefresh={() => loadVaultClips(false)}
          />
        )}

        {viewMode === "details" && generatedClips[activeClipIndex] && (
          <ClipDetailsModal
            clip={
              typeof generatedClips[activeClipIndex] === "object"
                ? generatedClips[activeClipIndex]
                : {
                    filename: `clip_${activeClipIndex + 1}.mp4`,
                    path: generatedClips[activeClipIndex],
                    url: generatedClips[activeClipIndex],
                    title: `Viral Clip ${activeClipIndex + 1}`,
                    description: "High-engagement short video generated with ClipVault.",
                    virality_score: 98,
                    created_at: Date.now(),
                    size_mb: 12,
                    folder: (!customFolderName || customFolderName === "Default" || customFolderName === "Main Library") ? "Default" : customFolderName,
                  }
            }
            onClose={() => setViewMode("vault")}
            onClipUpdated={(updated) => {
              const updatedGenerated = [...generatedClips];
              updatedGenerated[activeClipIndex] = updated;
              setGeneratedClips(updatedGenerated);
              loadVaultClips(false);
            }}
          />
        )}
      </div>

      {/* Vault Preview Modal */}
      {previewVaultClip && (
        <ClipDetailsModal
          clip={previewVaultClip}
          onClose={() => setPreviewVaultClip(null)}
          onDelete={deleteVaultClip}
          onMove={(path) => setMoveModalClips([path])}
          onClipUpdated={(updated) => {
            setPreviewVaultClip(updated);
            loadVaultClips(false);
          }}
        />
      )}

      {/* Move Clips Folder Modal */}
      {moveModalClips && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fadeIn"
          onClick={() => setMoveModalClips(null)}
        >
          <div
            className="bg-[#141414] border border-emerald-400/30 rounded-3xl p-6 max-w-md w-full shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-white font-bold text-sm flex items-center gap-2">
                <Folder className="w-5 h-5 text-emerald-400" /> Move {moveModalClips.length} Clip(s) To:
              </h3>
              <button onClick={() => setMoveModalClips(null)} className="text-gray-400 hover:text-white cursor-pointer p-1 rounded-lg hover:bg-white/10 transition-colors">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex flex-col gap-2 max-h-60 overflow-y-auto pr-1">
              <button
                onClick={() => handleMoveClips(moveModalClips, "Default")}
                className="w-full text-left px-4 py-3 rounded-xl bg-white/5 hover:bg-emerald-400/20 border border-white/10 hover:border-emerald-400/50 text-white font-bold text-xs flex items-center justify-between transition-all cursor-pointer group"
              >
                <span className="flex items-center gap-2">
                  <Folder className="w-4 h-4 text-emerald-400" /> Default (Root Folder)
                </span>
                <span className="text-[10px] text-gray-500 group-hover:text-emerald-300">Move Here →</span>
              </button>
              {vaultFolders.map((folder) => (
                <button
                  key={folder}
                  onClick={() => handleMoveClips(moveModalClips, folder)}
                  className="w-full text-left px-4 py-3 rounded-xl bg-white/5 hover:bg-emerald-400/20 border border-white/10 hover:border-emerald-400/50 text-white font-bold text-xs flex items-center justify-between transition-all cursor-pointer group"
                >
                  <span className="flex items-center gap-2">
                    <FolderOpen className="w-4 h-4 text-emerald-400" /> {folder}
                  </span>
                  <span className="text-[10px] text-gray-500 group-hover:text-emerald-300">Move Here →</span>
                </button>
              ))}
            </div>
            <div className="pt-2 border-t border-white/10 flex justify-between items-center">
              <button
                onClick={() => {
                  setMoveModalClips(null);
                  setShowNewFolderModal(true);
                }}
                className="text-xs text-emerald-400 hover:underline font-bold flex items-center gap-1 cursor-pointer"
              >
                <Plus className="w-3 h-3" /> Create new folder first
              </button>
              <button
                onClick={() => setMoveModalClips(null)}
                className="px-4 py-2 rounded-xl text-xs font-bold text-gray-400 hover:text-white cursor-pointer"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {/* New Folder Modal */}
      {showNewFolderModal && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-fadeIn"
          onClick={() => setShowNewFolderModal(false)}
        >
          <div
            className="bg-[#141414] border border-emerald-400/40 rounded-3xl p-6 max-w-md w-full shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-white font-bold text-base flex items-center gap-2">
                <Folder className="w-5 h-5 text-emerald-400" />{" "}
                {newFolderParent && newFolderParent !== "root"
                  ? `New Subfolder in "${newFolderParent}"`
                  : "Create New Folder"}
              </h3>
              <button onClick={() => setShowNewFolderModal(false)} className="text-gray-400 hover:text-white cursor-pointer p-1 rounded-lg hover:bg-white/10 transition-colors">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div>
              <label className="text-[11px] font-bold text-gray-400 mb-1 block">Folder Location:</label>
              <select
                value={newFolderParent}
                onChange={(e) => setNewFolderParent(e.target.value)}
                className="w-full rounded-xl px-4 py-2.5 text-xs text-white bg-black/60 border border-white/15 outline-none focus:border-emerald-400 cursor-pointer"
              >
                <option value="root">Root / Top Level</option>
                {vaultFolders.map((f) => (
                  <option key={f} value={f}>
                    Inside: {f}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="text-[11px] font-bold text-gray-400 mb-1 block">Folder Name:</label>
              <input
                ref={newFolderInputRef}
                type="text"
                autoFocus
                value={newFolderNameInput}
                onChange={(e) => setNewFolderNameInput(e.target.value)}
                onKeyDown={(e) => {
                  e.stopPropagation();
                  if (e.key === "Enter") handleCreateFolder();
                }}
                placeholder="e.g. Movies, Shorts Viral, Stream Highlights..."
                className="w-full rounded-xl px-4 py-2.5 text-xs text-white bg-black/60 border border-white/20 outline-none focus:border-emerald-400 focus:ring-1 focus:ring-emerald-400/50 cursor-text select-text pointer-events-auto shadow-inner"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setShowNewFolderModal(false)}
                className="px-4 py-2 rounded-xl text-xs font-bold text-gray-400 hover:text-white cursor-pointer"
              >
                Cancel
              </button>
              <button
                onClick={handleCreateFolder}
                className="px-5 py-2 rounded-xl text-xs font-black bg-emerald-400 text-black hover:bg-emerald-300 transition-all shadow-md cursor-pointer"
              >
                Create Folder
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Creator Max Studio Upgrade Modal */}
      <CreatorMaxUpgradeModal
        isOpen={showCreatorMaxModal}
        onClose={() => setShowCreatorMaxModal(false)}
        onSwitchToAutoClipper={() => {
          setShowCreatorMaxModal(false);
          onBack();
        }}
        resetsInDays={studioCredits?.resets_in_days || 7}
        resetsAt={studioCredits?.resets_at || ""}
      />
    </div>
  );
};
