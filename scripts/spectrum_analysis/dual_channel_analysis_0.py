"""
Dual-Channel Coherent Exploration Module for Eclypse Z7 / Zmod SDR
Supports Option 1 (128-bin dual-ch snapshot) and Option 3A (60/64-bin dual-ch stream).

Views:
  - View A: 4-panel frequency overview (unchanged layout + 1 MHz X-axis ticks)
  - View B: Top-N time-domain phase stability & waterfall (unchanged + 1 MHz X-axis ticks)
  - View C: Summary table pop-up (unchanged)
  - View D: All valid above-noise-floor stations, coherence-gated phase tracks,
            trajectory clustering, pairwise similarity matrix, and 2D SVD relative bearing map
"""

from pathlib import Path
import json
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator


# =============================================================================
# CONFIGURATION PARAMETERS
# =============================================================================

JSON_DIR          = Path("/home/iberrios/Documents/learning/fpga/eclypsez7_sdr/eclypsez7_sdr/scripts/data_capture/captures/")

JSON_PATH         = JSON_DIR / "spectrum_opt3a_20261212_163131.json"              # Path("captures/spectrum_optp3a_....json"), or None to auto-pick newest
# JSON_PATH         = JSON_DIR /  "spectrum_opt3a_20261212_175916.json"
# JSON_PATH         = JSON_DIR /  "spectrum_opt3a_20261212_183302.json"

CAPTURE_DIR       = Path("captures")   # Searched when JSON_PATH is None
MAX_FRAMES        = 2_000_000            # Max frames to load (200_000 = 1.0 s @ 200 kSPS; None = load all)

FINE_FFT_SIZE     = 16                 # 1 = coarse 200 kHz bins; 16 = 12.5 kHz; 64 = 3.125 kHz RBW
REMOVE_DC         = True               # Subtract per-bin mean to suppress xfft truncation DC spike
SKIP_ZERO_FRAMES  = True               # Ignore all-zero frames (from zero-filled UDP drops)

# Views A, B, C parameters
COHERENCE_THRESH  = 0.35               # Coherence threshold for View A highlighting & View B ranking
TOP_N_STATIONS    = 6                  # Number of top coherent peaks for View B & View C
MIN_PEAK_SEP_MHZ  = 0.18               # Minimum frequency spacing between distinct stations
MANUAL_FREQS_MHZ  = []                 # Optional override list for View B/C, e.g. [94.7, 101.1]; [] = auto
TIME_AVG_MS       = 5.0                # Block integration window (ms) for phase-vs-time & waterfall
MAX_LAG_CHECK     = 3                  # Check +/- frame lags on stations to verify time alignment

# X-axis frequency tick density (Views A & B)
X_MAJOR_TICK_MHZ  = 1.0                # Major labeled tick spacing (MHz)
X_MINOR_TICK_MHZ  = 0.2                # Minor tick spacing (MHz; 0.2 MHz = 1 coarse PFB bin)

# View D parameters (all valid above-noise-floor stations & clustering)
SNR_THRESH_DB       = 6.0              # Min dB above local noise floor required on BOTH Ch1 and Ch2
INST_COH_THRESH     = 0.35             # Min 75th-percentile short-window coherence (catches rotating stations)
LOCAL_FLOOR_WIN_MHZ = 2.0              # Sliding window width (MHz) for local 25th-percentile noise floor
PHASE_SMOOTH_MS     = 25.0             # Complex cross-spectrum smoothing (ms) before unwrapping in View D
UNWRAP_COH_GATE     = 0.25             # Hold phase across deep-null slices where smoothed coherence < gate
CLUSTER_CORR_THRESH = 0.70             # Trajectory similarity threshold to merge stations into one cluster

# Hardware / Binary Layout Defaults (overridden by .json metadata when present)
DEFAULT_BIN_BW_MHZ = 0.2               # Coarse PFB bin spacing (25.6 MHz / 128)
DEFAULT_FS_BIN_HZ  = 200e3             # Output sample rate per coarse bin
N_FFT_COARSE       = 128               # FPGA PFB FFT length
CHANNEL_LAYOUT     = "per_bin"         # "per_bin": [Ch1_I, Ch1_Q, Ch2_I, Ch2_Q] per bin
SWAP_IQ            = False             # Set True if I and Q int16 words are reversed


# =============================================================================
# 1. DATA LOADING & PREPROCESSING
# =============================================================================
def find_latest_dual_json(capture_dir: Path) -> Path:
    """Return the most recently modified Option 3A or Option 1 .json sidecar."""
    candidates = sorted(
        list(capture_dir.glob("*opt3a*.json")) + list(capture_dir.glob("*opt1*.json")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        candidates = sorted(
            capture_dir.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    if not candidates:
        raise FileNotFoundError(f"No .json capture sidecars found in '{capture_dir}'.")
    return candidates[0]


def load_dual_channel_capture(
    json_path: Path,
    max_frames=None,
    channel_layout: str = "per_bin",
    swap_iq: bool = False,
):
    """Load a dual-channel .json + .iq16 capture into RF-sorted complex64 arrays."""
    json_path = Path(json_path)
    with open(json_path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    num_channels = int(meta.get("num_channels", 2))
    if num_channels != 2:
        raise ValueError(
            f"Capture '{json_path.name}' has num_channels={num_channels} "
            f"(mode={meta.get('mode')}). Dual-channel analysis requires Option 3A or Option 1."
        )

    iq_path = None
    for key in ("iq_file", "data_file", "bin_file", "output_file"):
        if key in meta and meta[key]:
            p = Path(meta[key])
            if p.exists():
                iq_path = p
                break
            if (json_path.parent / p.name).exists():
                iq_path = json_path.parent / p.name
                break
    if iq_path is None:
        iq_path = json_path.with_suffix(".iq16")
    if not iq_path.exists():
        raise FileNotFoundError(f"Matching .iq16 file not found for '{json_path}'.")

    enabled_bins = meta.get("enabled_bins")
    num_bins = int(meta.get("num_bins", len(enabled_bins) if enabled_bins else N_FFT_COARSE))
    if not enabled_bins:
        start_bin = int(meta.get("start_bin", 0))
        enabled_bins = sorted((start_bin + i) % N_FFT_COARSE for i in range(num_bins))
    enabled_bins = np.asarray(enabled_bins, dtype=np.int32)

    bin_bw_mhz = float(meta.get("bin_bw_mhz", DEFAULT_BIN_BW_MHZ))
    fs_bin_hz = float(meta.get("fs_bin_hz", meta.get("bin_sample_rate_hz", DEFAULT_FS_BIN_HZ)))
    rf_center_mhz = float(meta.get("rf_mhz", meta.get("rf_center_mhz", 97.9)))
    invert_spectrum = bool(meta.get("invert_spectrum", True))

    int16_per_frame = num_bins * 4
    total_file_frames = iq_path.stat().st_size // (int16_per_frame * 2)
    n_frames = total_file_frames if max_frames is None else min(total_file_frames, int(max_frames))
    if n_frames <= 0:
        raise ValueError(f"Capture file '{iq_path}' contains 0 complete frames.")

    raw = np.fromfile(iq_path, dtype=np.int16, count=n_frames * int16_per_frame)
    i_idx, q_idx = (1, 0) if swap_iq else (0, 1)

    if channel_layout == "per_bin":
        raw = raw.reshape(n_frames, num_bins, 2, 2)
        ch1 = (raw[:, :, 0, i_idx].astype(np.float32) + 1j * raw[:, :, 0, q_idx].astype(np.float32)) / 32768.0
        ch2 = (raw[:, :, 1, i_idx].astype(np.float32) + 1j * raw[:, :, 1, q_idx].astype(np.float32)) / 32768.0
    elif channel_layout == "per_frame":
        raw = raw.reshape(n_frames, 2, num_bins, 2)
        ch1 = (raw[:, 0, :, i_idx].astype(np.float32) + 1j * raw[:, 0, :, q_idx].astype(np.float32)) / 32768.0
        ch2 = (raw[:, 1, :, i_idx].astype(np.float32) + 1j * raw[:, 1, :, q_idx].astype(np.float32)) / 32768.0
    else:
        raise ValueError(f"Unknown CHANNEL_LAYOUT: '{channel_layout}'")

    valid_mask = np.any(raw.reshape(n_frames, -1) != 0, axis=1)

    signed_bins = np.where(enabled_bins < (N_FFT_COARSE // 2), enabled_bins, enabled_bins - N_FFT_COARSE)
    rf_unsorted = rf_center_mhz + (-signed_bins if invert_spectrum else signed_bins) * bin_bw_mhz
    sort_idx = np.argsort(rf_unsorted)

    rf_coarse_mhz = rf_unsorted[sort_idx]
    raw_bins_sorted = enabled_bins[sort_idx]
    ch1 = np.ascontiguousarray(ch1[:, sort_idx], dtype=np.complex64)
    ch2 = np.ascontiguousarray(ch2[:, sort_idx], dtype=np.complex64)

    if invert_spectrum:
        ch1 = np.conj(ch1)
        ch2 = np.conj(ch2)

    return {
        "ch1": ch1,
        "ch2": ch2,
        "valid_mask": valid_mask,
        "rf_coarse_mhz": rf_coarse_mhz,
        "raw_bins_sorted": raw_bins_sorted,
        "bin_bw_mhz": bin_bw_mhz,
        "fs_bin_hz": fs_bin_hz,
        "invert_spectrum": invert_spectrum,
        "meta": meta,
        "json_path": json_path,
        "total_file_frames": total_file_frames,
    }


# =============================================================================
# 2. CORE ANALYSIS LAYER (VIEWS A, B, C)
# =============================================================================
def check_frame_lag(ch1_col: np.ndarray, ch2_col: np.ndarray, max_lag: int = 3):
    """Verify integer frame alignment between Ch1 and Ch2 on one coarse bin."""
    x1 = ch1_col - np.mean(ch1_col)
    x2 = ch2_col - np.mean(ch2_col)
    denom = np.sqrt(np.sum(np.abs(x1) ** 2) * np.sum(np.abs(x2) ** 2)) + 1e-20

    lags = np.arange(-max_lag, max_lag + 1)
    corrs = np.zeros(len(lags), dtype=np.float64)
    for idx, lag in enumerate(lags):
        if lag == 0:
            c = np.vdot(x2, x1)
        elif lag > 0:
            c = np.vdot(x2[:-lag], x1[lag:])
        else:
            c = np.vdot(x2[-lag:], x1[:lag])
        corrs[idx] = np.abs(c) / denom

    best_idx = int(np.argmax(corrs))
    return int(lags[best_idx]), float(corrs[best_idx]), lags, corrs


def select_coherent_peaks(
    rf_mhz: np.ndarray,
    coherence: np.ndarray,
    psd_avg_db: np.ndarray,
    top_n: int,
    min_sep_mhz: float,
    coh_thresh: float,
    manual_freqs_mhz=None,
):
    """Select user-specified frequencies or top-N distinct coherent peaks (View B/C)."""
    if manual_freqs_mhz:
        indices = []
        for f_req in manual_freqs_mhz:
            idx = int(np.argmin(np.abs(rf_mhz - float(f_req))))
            if idx not in indices:
                indices.append(idx)
        return np.asarray(indices, dtype=np.int32)

    valid = np.where(coherence >= coh_thresh)[0]
    if len(valid) == 0:
        valid = np.arange(len(rf_mhz))

    p_norm = psd_avg_db[valid] - np.min(psd_avg_db[valid])
    p_norm = p_norm / (np.max(p_norm) + 1e-9)
    score = coherence[valid] * (0.65 + 0.35 * p_norm)
    order = valid[np.argsort(score)[::-1]]

    selected = []
    for idx in order:
        f_cand = rf_mhz[idx]
        if all(abs(f_cand - rf_mhz[s]) >= min_sep_mhz for s in selected):
            selected.append(int(idx))
            if len(selected) >= top_n:
                break

    selected.sort(key=lambda i: rf_mhz[i])
    return np.asarray(selected, dtype=np.int32)


def analyze_dual_channel(
    data: dict,
    fine_fft_size: int = 16,
    remove_dc: bool = True,
    skip_zero_frames: bool = True,
    coherence_thresh: float = 0.35,
    top_n_stations: int = 6,
    min_peak_sep_mhz: float = 0.18,
    manual_freqs_mhz=None,
    time_avg_ms: float = 5.0,
    max_lag_check: int = 3,
):
    """Compute cross-spectral metrics, time tracks, waterfall, and summary table."""
    ch1 = data["ch1"].copy()
    ch2 = data["ch2"].copy()
    valid_mask = data["valid_mask"]
    rf_coarse_mhz = data["rf_coarse_mhz"]
    raw_bins_sorted = data["raw_bins_sorted"]
    bin_bw_mhz = data["bin_bw_mhz"]
    fs_bin_hz = data["fs_bin_hz"]

    n_frames, num_bins = ch1.shape
    dropped_frames = int(np.sum(~valid_mask))

    if remove_dc and np.any(valid_mask):
        ch1 -= np.mean(ch1[valid_mask], axis=0, keepdims=True)
        ch2 -= np.mean(ch2[valid_mask], axis=0, keepdims=True)

    n_fine = int(fine_fft_size)
    if n_fine < 1:
        raise ValueError("FINE_FFT_SIZE must be >= 1.")

    n_blocks = n_frames // n_fine
    if n_blocks < 2:
        raise ValueError(f"Capture too short ({n_frames} frames) for FINE_FFT_SIZE={n_fine}.")

    n_used = n_blocks * n_fine
    x1_blk = ch1[:n_used].reshape(n_blocks, n_fine, num_bins)
    x2_blk = ch2[:n_used].reshape(n_blocks, n_fine, num_bins)
    blk_valid = (
        np.all(valid_mask[:n_used].reshape(n_blocks, n_fine), axis=1)
        if skip_zero_frames
        else np.ones(n_blocks, dtype=bool)
    )
    if not np.any(blk_valid):
        raise ValueError("All blocks contained zero/dropped frames; nothing valid to analyze.")

    if n_fine == 1:
        X1 = x1_blk[:, 0, :][:, None, :]
        X2 = x2_blk[:, 0, :][:, None, :]
        pwr_norm = 1.0
        fine_offsets_mhz = np.array([0.0], dtype=np.float64)
        rbw_khz = bin_bw_mhz * 1e3
    else:
        win = np.hanning(n_fine).astype(np.float32)
        pwr_norm = float(1.0 / (np.sum(win) ** 2))
        w = win[None, :, None]
        X1 = np.fft.fftshift(np.fft.fft(x1_blk * w, axis=1), axes=1).astype(np.complex64)
        X2 = np.fft.fftshift(np.fft.fft(x2_blk * w, axis=1), axes=1).astype(np.complex64)
        df_mhz = bin_bw_mhz / float(n_fine)
        fine_offsets_mhz = (np.arange(n_fine, dtype=np.float64) - n_fine / 2.0) * df_mhz
        rbw_khz = df_mhz * 1e3

    rf_axis_mhz = (rf_coarse_mhz[:, None] + fine_offsets_mhz[None, :]).ravel()
    coarse_bin_for_freq = np.repeat(raw_bins_sorted, n_fine)
    coarse_slot_for_freq = np.repeat(np.arange(num_bins, dtype=np.int32), n_fine)

    X1_st = X1.transpose(0, 2, 1).reshape(n_blocks, num_bins * n_fine)
    X2_st = X2.transpose(0, 2, 1).reshape(n_blocks, num_bins * n_fine)

    # Frequency-domain global averages (View A)
    X1_v = X1_st[blk_valid]
    X2_v = X2_st[blk_valid]

    S11 = np.mean(X1_v.real.astype(np.float64) ** 2 + X1_v.imag.astype(np.float64) ** 2, axis=0) * pwr_norm
    S22 = np.mean(X2_v.real.astype(np.float64) ** 2 + X2_v.imag.astype(np.float64) ** 2, axis=0) * pwr_norm
    S12 = np.mean(X1_v.astype(np.complex128) * np.conj(X2_v.astype(np.complex128)), axis=0) * pwr_norm

    psd1_db = 10.0 * np.log10(S11 + 1e-18)
    psd2_db = 10.0 * np.log10(S22 + 1e-18)
    amp_ratio_db = 10.0 * np.log10((S22 + 1e-18) / (S11 + 1e-18))
    coherence = np.clip((np.abs(S12) ** 2) / (S11 * S22 + 1e-24), 0.0, 1.0)
    phase_deg = np.degrees(np.angle(S12))

    # Time-domain chunked cross-spectra (Views B & D)
    block_dur_ms = (n_fine / fs_bin_hz) * 1e3
    blocks_per_tbin = max(1, int(round(time_avg_ms / block_dur_ms)))
    n_tbins = n_blocks // blocks_per_tbin
    if n_tbins < 2:
        blocks_per_tbin = max(1, n_blocks // 10)
        n_tbins = max(1, n_blocks // blocks_per_tbin)

    b_used = n_tbins * blocks_per_tbin
    n_freq = num_bins * n_fine

    X1_t = X1_st[:b_used].reshape(n_tbins, blocks_per_tbin, n_freq)
    X2_t = X2_st[:b_used].reshape(n_tbins, blocks_per_tbin, n_freq)
    v_t = blk_valid[:b_used].reshape(n_tbins, blocks_per_tbin).astype(np.float64)
    v_cnt = np.maximum(np.sum(v_t, axis=1, keepdims=True), 1.0)
    w_t = v_t[:, :, None]

    S11_t = np.sum((X1_t.real ** 2 + X1_t.imag ** 2) * w_t, axis=1) / v_cnt
    S22_t = np.sum((X2_t.real ** 2 + X2_t.imag ** 2) * w_t, axis=1) / v_cnt
    S12_t = np.sum((X1_t * np.conj(X2_t)) * w_t, axis=1) / v_cnt

    coh_t = np.clip((np.abs(S12_t) ** 2) / (S11_t * S22_t + 1e-24), 0.0, 1.0)
    phase_t_rad = np.angle(S12_t)
    t_axis_ms = (np.arange(n_tbins) + 0.5) * blocks_per_tbin * block_dur_ms
    t_max_ms = n_tbins * blocks_per_tbin * block_dur_ms
    tbin_has_valid = np.sum(v_t, axis=1) > 0

    peak_indices = select_coherent_peaks(
        rf_mhz=rf_axis_mhz,
        coherence=coherence,
        psd_avg_db=0.5 * (psd1_db + psd2_db),
        top_n=top_n_stations,
        min_sep_mhz=min_peak_sep_mhz,
        coh_thresh=coherence_thresh,
        manual_freqs_mhz=manual_freqs_mhz,
    )

    station_rows = []
    phase_tracks_deg = {}

    for f_idx in peak_indices:
        p_rad = phase_t_rad[:, f_idx]
        p_unwrapped_deg = np.degrees(np.unwrap(p_rad))
        med = np.median(p_unwrapped_deg[tbin_has_valid])
        p_unwrapped_deg -= 360.0 * np.round(med / 360.0)
        phase_tracks_deg[int(f_idx)] = p_unwrapped_deg

        unit_phasors = np.exp(1j * p_rad[tbin_has_valid])
        R = float(np.clip(np.abs(np.mean(unit_phasors)), 1e-12, 1.0))
        circ_std_deg = float(np.degrees(np.sqrt(max(0.0, -2.0 * np.log(R)))))

        c_slot = int(coarse_slot_for_freq[f_idx])
        best_lag, lag_corr, _, _ = check_frame_lag(
            ch1[valid_mask, c_slot],
            ch2[valid_mask, c_slot],
            max_lag=max_lag_check,
        )

        station_rows.append(
            {
                "freq_idx": int(f_idx),
                "rf_mhz": float(rf_axis_mhz[f_idx]),
                "raw_bin": int(coarse_bin_for_freq[f_idx]),
                "ch1_db": float(psd1_db[f_idx]),
                "ch2_db": float(psd2_db[f_idx]),
                "gain_delta_db": float(amp_ratio_db[f_idx]),
                "coherence": float(coherence[f_idx]),
                "phase_mean_deg": float(phase_deg[f_idx]),
                "phase_std_deg": circ_std_deg,
                "best_lag": best_lag,
                "lag_corr": lag_corr,
            }
        )

    return {
        "rf_axis_mhz": rf_axis_mhz,
        "coarse_bin_for_freq": coarse_bin_for_freq,
        "psd1_db": psd1_db,
        "psd2_db": psd2_db,
        "amp_ratio_db": amp_ratio_db,
        "coherence": coherence,
        "phase_deg": phase_deg,
        "t_axis_ms": t_axis_ms,
        "t_max_ms": t_max_ms,
        "tbin_has_valid": tbin_has_valid,
        "S11_t": S11_t,
        "S22_t": S22_t,
        "S12_t": S12_t,
        "phase_t_deg": np.degrees(phase_t_rad),
        "coh_t": coh_t,
        "phase_tracks_deg": phase_tracks_deg,
        "station_rows": station_rows,
        "n_frames_loaded": n_frames,
        "dropped_frames": dropped_frames,
        "valid_blocks": int(np.sum(blk_valid)),
        "total_blocks": n_blocks,
        "fine_fft_size": n_fine,
        "rbw_khz": rbw_khz,
        "actual_time_avg_ms": blocks_per_tbin * block_dur_ms,
        "num_bins": num_bins,
    }


# =============================================================================
# 3. VIEW D ANALYSIS: ALL VALID STATIONS, CLUSTERING & 2D SVD BEARING MAP
# =============================================================================
def estimate_local_noise_floor(psd_db: np.ndarray, df_mhz: float, win_mhz: float = 2.0) -> np.ndarray:
    """Sliding 25th-percentile noise floor estimate (robust to humps & channel gain offsets)."""
    half_win = max(2, int(round(0.5 * win_mhz / max(df_mhz, 1e-6))))
    half_win = min(half_win, max(2, len(psd_db) // 3))
    padded = np.pad(psd_db, (half_win, half_win), mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * half_win + 1)
    return np.percentile(windows, 25.0, axis=1)


def boxcar_smooth_axis0(arr: np.ndarray, k: int) -> np.ndarray:
    """Edge-normalized moving average along time axis (axis=0) for real or complex arrays."""
    if k <= 1 or arr.shape[0] <= 2:
        return arr.copy()
    k = min(k, arr.shape[0])
    pad_l = k // 2
    pad_r = k - 1 - pad_l
    padded = np.pad(arr, ((pad_l, pad_r), (0, 0)), mode="edge")
    cs = np.cumsum(padded, axis=0)
    cs = np.vstack([np.zeros((1, arr.shape[1]), dtype=arr.dtype), cs])
    return (cs[k:] - cs[:-k]) / float(k)


def agglomerative_cluster_from_distance(dist_mat: np.ndarray, max_dist: float):
    """
    Pure-NumPy average-linkage hierarchical clustering.
    Returns list of clusters (each a list of station indices), largest cluster first.
    """
    n = dist_mat.shape[0]
    if n == 0:
        return []
    clusters = [[i] for i in range(n)]

    while len(clusters) > 1:
        best_pair = None
        best_d = np.inf
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                sub = dist_mat[np.ix_(clusters[i], clusters[j])]
                avg_d = float(np.mean(sub))
                if avg_d < best_d:
                    best_d = avg_d
                    best_pair = (i, j)
        if best_pair is None or best_d > max_dist:
            break
        i, j = best_pair
        clusters[i] = sorted(clusters[i] + clusters[j])
        clusters.pop(j)

    clusters.sort(key=lambda c: (-len(c), c[0]))
    return clusters


def analyze_all_valid_and_cluster(
    res: dict,
    snr_thresh_db: float = 6.0,
    inst_coh_thresh: float = 0.35,
    local_floor_win_mhz: float = 2.0,
    min_peak_sep_mhz: float = 0.18,
    phase_smooth_ms: float = 25.0,
    unwrap_coh_gate: float = 0.25,
    cluster_corr_thresh: float = 0.70,
):
    """
    Detect every frequency above local noise floor on BOTH Ch1 and Ch2 with good
    short-window coherence, compute slip-free unwrapped phase/delay tracks,
    cluster co-directional stations, and build a 2D SVD relative bearing map.
    """
    rf = res["rf_axis_mhz"]
    df_mhz = float(rf[1] - rf[0]) if len(rf) > 1 else 0.2
    valid_t = res["tbin_has_valid"]

    # 1. Per-channel local noise floor & SNR
    floor1_db = estimate_local_noise_floor(res["psd1_db"], df_mhz, local_floor_win_mhz)
    floor2_db = estimate_local_noise_floor(res["psd2_db"], df_mhz, local_floor_win_mhz)
    snr1_db = res["psd1_db"] - floor1_db
    snr2_db = res["psd2_db"] - floor2_db
    min_snr_db = np.minimum(snr1_db, snr2_db)

    # 2. Short-window coherence (survives 360 deg antenna rotation!)
    inst_coh_p75 = np.percentile(res["coh_t"][valid_t], 75.0, axis=0)

    cand_mask = (
        (snr1_db >= snr_thresh_db)
        & (snr2_db >= snr_thresh_db)
        & (inst_coh_p75 >= inst_coh_thresh)
    )
    cand_idx = np.where(cand_mask)[0]

    # Pick one clean peak per station (separated by >= min_peak_sep_mhz)
    score = min_snr_db[cand_idx] * inst_coh_p75[cand_idx]
    order = cand_idx[np.argsort(score)[::-1]]
    selected = []
    for idx in order:
        if all(abs(rf[idx] - rf[s]) >= min_peak_sep_mhz for s in selected):
            selected.append(int(idx))
    selected.sort(key=lambda i: rf[i])
    selected = np.asarray(selected, dtype=np.int32)
    n_sel = len(selected)

    if n_sel == 0:
        return {
            "selected_idx": selected,
            "rf_mhz": np.array([]),
            "snr1_db": np.array([]),
            "snr2_db": np.array([]),
            "inst_coh_p75": np.array([]),
            "rel_phase_deg": np.zeros((len(res["t_axis_ms"]), 0)),
            "dtau_centered_ns": np.zeros((len(res["t_axis_ms"]), 0)),
            "sim_matrix": np.zeros((0, 0)),
            "clusters": [],
            "cluster_id": np.array([], dtype=np.int32),
            "svd_coords": np.zeros((0, 2)),
            "svd_var_ratio": np.array([0.0, 0.0]),
            "mode_label": "no stations above threshold",
        }

    # 3. Smooth cross-spectrum & coherence-gated unwrapping (kills 360 deg fading slips)
    k_smooth = max(1, int(round(phase_smooth_ms / max(res["actual_time_avg_ms"], 1e-6))))
    S11_s = boxcar_smooth_axis0(res["S11_t"][:, selected], k_smooth)
    S22_s = boxcar_smooth_axis0(res["S22_t"][:, selected], k_smooth)
    S12_s = boxcar_smooth_axis0(res["S12_t"][:, selected], k_smooth)

    coh_s = np.clip((np.abs(S12_s) ** 2) / (S11_s * S22_s + 1e-24), 0.0, 1.0)
    phi_s = np.angle(S12_s)  # wrapped [-pi, pi], shape (n_tbins, n_sel)

    dphi = np.angle(np.exp(1j * np.diff(phi_s, axis=0)))
    bad_step = (coh_s[:-1] < unwrap_coh_gate) | (coh_s[1:] < unwrap_coh_gate)
    dphi[bad_step] = 0.0

    # Relative unwrapped phase starting at 0 deg so co-directional curves overlay cleanly
    rel_phase_rad = np.vstack([np.zeros((1, n_sel), dtype=np.float64), np.cumsum(dphi, axis=0)])
    rel_phase_deg = np.degrees(rel_phase_rad)

    # Frequency-normalized differential delay (ns): puts 93.1 MHz and 104.3 MHz on same physical scale
    f_hz = rf[selected] * 1e6
    dtau_ns = (rel_phase_rad / (2.0 * np.pi * f_hz[None, :])) * 1e9
    dtau_centered_ns = dtau_ns - np.mean(dtau_ns, axis=0, keepdims=True)

    # 4. Pairwise similarity matrix & hierarchical clustering
    max_swing_deg = float(np.max(np.ptp(rel_phase_deg, axis=0))) if n_sel > 0 else 0.0
    if max_swing_deg >= 15.0:
        # Moving/rotating antennas: correlate mean-centered delay trajectories
        norms = np.linalg.norm(dtau_centered_ns, axis=0, keepdims=True) + 1e-12
        normed = dtau_centered_ns / norms
        sim_matrix = np.clip(normed.T @ normed, -1.0, 1.0)
        np.fill_diagonal(sim_matrix, 1.0)
        mode_label = f"Motion Trajectory Correlation (max swing={max_swing_deg:.0f}°)"
    else:
        # Stationary antennas fallback: circular similarity of mean phase
        mean_phi = np.angle(np.mean(S12_s, axis=0))
        sim_matrix = np.cos(mean_phi[:, None] - mean_phi[None, :])
        np.fill_diagonal(sim_matrix, 1.0)
        mode_label = f"Stationary Mean-Phase Similarity (max swing={max_swing_deg:.0f}°)"

    dist_mat = np.clip(1.0 - sim_matrix, 0.0, 2.0)
    clusters = agglomerative_cluster_from_distance(dist_mat, max_dist=1.0 - cluster_corr_thresh)

    cluster_id = np.zeros(n_sel, dtype=np.int32)
    for c_idx, members in enumerate(clusters):
        for m in members:
            cluster_id[m] = c_idx

    # 5. 2D SVD relative bearing embedding: dtau_i(t) ≈ a_i*cos(psi(t)) - b_i*sin(psi(t))
    if n_sel >= 2 and dtau_centered_ns.shape[0] >= 2:
        U, S, _ = np.linalg.svd(dtau_centered_ns.T, full_matrices=False)
        k_dim = min(2, U.shape[1])
        svd_coords = np.zeros((n_sel, 2), dtype=np.float64)
        svd_coords[:, :k_dim] = U[:, :k_dim] * S[:k_dim]
        tot_var = float(np.sum(S ** 2)) + 1e-18
        svd_var_ratio = np.array([
            (S[0] ** 2) / tot_var if len(S) > 0 else 0.0,
            (S[1] ** 2) / tot_var if len(S) > 1 else 0.0,
        ])
    else:
        svd_coords = np.zeros((n_sel, 2), dtype=np.float64)
        svd_var_ratio = np.array([1.0, 0.0])

    return {
        "selected_idx": selected,
        "rf_mhz": rf[selected],
        "raw_bin": res["coarse_bin_for_freq"][selected],
        "snr1_db": snr1_db[selected],
        "snr2_db": snr2_db[selected],
        "inst_coh_p75": inst_coh_p75[selected],
        "rel_phase_deg": rel_phase_deg,
        "dtau_centered_ns": dtau_centered_ns,
        "sim_matrix": sim_matrix,
        "clusters": clusters,
        "cluster_id": cluster_id,
        "svd_coords": svd_coords,
        "svd_var_ratio": svd_var_ratio,
        "mode_label": mode_label,
    }


# =============================================================================
# 4. PLOTTING & SUMMARY TABLE LAYER
# =============================================================================
def apply_freq_ticks(ax, major_mhz: float = 1.0, minor_mhz: float = 0.2):
    """Apply detailed 1 MHz major and 0.2 MHz minor ticks along a frequency X-axis."""
    ax.xaxis.set_major_locator(MultipleLocator(major_mhz))
    ax.xaxis.set_minor_locator(MultipleLocator(minor_mhz))
    ax.grid(True, which="major", alpha=0.40)
    ax.grid(True, which="minor", alpha=0.14, ls=":")


def print_summary_table(data: dict, res: dict, view_d: dict):
    """Print capture overview, View C top-N table, and View D cluster summary."""
    meta = data["meta"]
    mode = str(meta.get("mode", "dual")).upper()
    print("=" * 98)
    print(
        f"File: {data['json_path'].name} | Mode: {mode} | Bins: {res['num_bins']} | "
        f"Fine FFT: {res['fine_fft_size']} (RBW={res['rbw_khz']:.2f} kHz)"
    )
    print(
        f"Frames: {res['n_frames_loaded']:,} loaded ({res['dropped_frames']:,} zero/dropped skipped) | "
        f"Duration: {res['t_max_ms']:.1f} ms | Phase Sign: angle(Ch1 * Ch2*)"
    )
    print("-" * 98)
    header = (
        f"{'RF (MHz)':>9} | {'Bin':>4} | {'Ch1 dBFS':>9} | {'Ch2 dBFS':>9} | "
        f"{'Ch2-Ch1 dB':>10} | {'Coh γ²':>7} | {'Δφ Mean°':>9} | {'Δφ Std°':>8} | {'Best Lag':>8}"
    )
    print(header)
    print("-" * 98)
    for row in res["station_rows"]:
        print(
            f"{row['rf_mhz']:9.3f} | {row['raw_bin']:4d} | {row['ch1_db']:9.2f} | "
            f"{row['ch2_db']:9.2f} | {row['gain_delta_db']:+10.2f} | "
            f"{row['coherence']:7.3f} | {row['phase_mean_deg']:+9.2f} | "
            f"{row['phase_std_deg']:8.2f} | {row['best_lag']:+8d}"
        )
    print("=" * 98)

    # View D cluster summary in terminal
    n_valid = len(view_d["rf_mhz"])
    print(f"\n[VIEW D] Found {n_valid} valid stations (SNR >= {SNR_THRESH_DB:.1f} dB both ch, p75 coh >= {INST_COH_THRESH:.2f})")
    print(f"         Clustering: {view_d['mode_label']} | SVD top-2 variance captured: {100*np.sum(view_d['svd_var_ratio']):.1f}%")
    for c_idx, members in enumerate(view_d["clusters"]):
        freqs_str = ", ".join(f"{view_d['rf_mhz'][m]:.2f}" for m in members)
        print(f"         Cluster {c_idx + 1} ({len(members):2d} stations): {freqs_str} MHz")


def plot_view_a_frequency_overview(data: dict, res: dict, coh_thresh: float):
    """Figure 1: 4 X-aligned frequency-domain diagnostic panels (unchanged + 1 MHz ticks)."""
    rf = res["rf_axis_mhz"]
    df = float(rf[1] - rf[0]) if len(rf) > 1 else data["bin_bw_mhz"]
    x_min = rf[0] - 0.5 * df
    x_max = rf[-1] + 0.5 * df

    mask_hi = res["coherence"] >= coh_thresh
    mask_lo = ~mask_hi

    fig, axes = plt.subplots(
        4, 1, figsize=(13, 10), sharex=True, constrained_layout=True,
        gridspec_kw={"height_ratios": [1.3, 0.9, 0.9, 1.1]},
    )
    fig.canvas.manager.set_window_title("View A: Dual-Channel Frequency Overview")

    mode = str(data["meta"].get("mode", "DUAL")).upper()
    axes[0].plot(rf, res["psd1_db"], lw=0.9, label="Ch1", alpha=0.9)
    axes[0].plot(rf, res["psd2_db"], lw=0.9, label="Ch2", alpha=0.8)
    axes[0].set_title(
        f"{mode} Dual-Channel Comparison ({res['num_bins']} coarse bins × {res['fine_fft_size']} fine FFT, "
        f"RBW={res['rbw_khz']:.2f} kHz) — Δφ = ∠(Ch1 · Ch2*)"
    )
    axes[0].set_ylabel("Power (dBFS)")
    axes[0].legend(loc="upper right")

    axes[1].scatter(rf[mask_lo], res["amp_ratio_db"][mask_lo], s=5, color="0.75", alpha=0.35, label=f"γ² < {coh_thresh}")
    axes[1].scatter(rf[mask_hi], res["amp_ratio_db"][mask_hi], s=14, color="tab:green", alpha=0.9, label=f"γ² ≥ {coh_thresh}")
    axes[1].axhline(0.0, color="k", lw=0.8, ls="--", alpha=0.6)
    axes[1].set_ylabel("Ch2 / Ch1 (dB)")
    axes[1].set_ylim(-15, 15)
    axes[1].legend(loc="upper right", fontsize=8)

    axes[2].plot(rf, res["coherence"], lw=0.9, color="tab:purple")
    axes[2].axhline(coh_thresh, color="tab:red", lw=0.9, ls="--", label=f"Threshold = {coh_thresh:.2f}")
    axes[2].set_ylabel("Coherence (γ²)")
    axes[2].set_ylim(-0.02, 1.05)
    axes[2].legend(loc="upper right", fontsize=8)

    axes[3].scatter(rf[mask_lo], res["phase_deg"][mask_lo], s=5, color="0.80", alpha=0.25)
    axes[3].scatter(
        rf[mask_hi],
        res["phase_deg"][mask_hi],
        c=res["coherence"][mask_hi],
        cmap="plasma",
        vmin=coh_thresh,
        vmax=1.0,
        s=18,
        alpha=0.95,
    )
    axes[3].set_ylabel("Δφ (deg)")
    axes[3].set_xlabel("RF Frequency (MHz)")
    axes[3].set_ylim(-185, 185)
    axes[3].set_yticks([-180, -90, 0, 90, 180])
    axes[3].set_xlim(x_min, x_max)

    for row in res["station_rows"]:
        axes[3].axvline(row["rf_mhz"], color="tab:cyan", lw=0.7, ls=":", alpha=0.6)

    for ax in axes:
        apply_freq_ticks(ax, X_MAJOR_TICK_MHZ, X_MINOR_TICK_MHZ)

    return fig


def plot_view_b_time_stability(data: dict, res: dict, coh_thresh: float):
    """Figure 2: Phase-vs-time tracks + coherence-weighted phase waterfall (unchanged + 1 MHz ticks)."""
    rf = res["rf_axis_mhz"]
    df = float(rf[1] - rf[0]) if len(rf) > 1 else data["bin_bw_mhz"]
    x_min = rf[0] - 0.5 * df
    x_max = rf[-1] + 0.5 * df

    fig = plt.figure(figsize=(13, 8.5), constrained_layout=True)
    fig.canvas.manager.set_window_title("View B: Time-Domain Phase Stability & Waterfall")
    gs = fig.add_gridspec(2, 2, width_ratios=[45, 1], height_ratios=[1.0, 1.2])

    ax_top = fig.add_subplot(gs[0, 0])
    ax_wf = fig.add_subplot(gs[1, 0])
    cax = fig.add_subplot(gs[1, 1])

    t_ms = res["t_axis_ms"]
    for row in res["station_rows"]:
        f_idx = row["freq_idx"]
        track = res["phase_tracks_deg"][f_idx]
        lbl = f"{row['rf_mhz']:.2f} MHz (γ²={row['coherence']:.2f}, σ={row['phase_std_deg']:.1f}°)"
        ax_top.plot(t_ms, track, lw=1.2, label=lbl)

    ax_top.set_title(
        f"Phase Stability Over Time (Δt = {res['actual_time_avg_ms']:.2f} ms/slice, "
        f"Top {len(res['station_rows'])} Coherent Frequencies)"
    )
    ax_top.set_xlabel("Time (ms)")
    ax_top.set_ylabel("Unwrapped Δφ (deg)")
    ax_top.grid(True, alpha=0.35)
    if res["station_rows"]:
        ax_top.legend(loc="upper right", fontsize=8, ncol=2)

    phase_norm = (res["phase_t_deg"] + 180.0) / 360.0
    cmap = plt.get_cmap("twilight_shifted")
    rgb = cmap(phase_norm)[..., :3]

    brightness = np.clip((res["coh_t"] - 0.5 * coh_thresh) / max(1e-6, 1.0 - 0.5 * coh_thresh), 0.0, 1.0)
    rgb_weighted = rgb * brightness[..., None]

    ax_wf.imshow(
        rgb_weighted,
        aspect="auto",
        origin="lower",
        extent=[x_min, x_max, 0.0, res["t_max_ms"]],
        interpolation="nearest",
    )
    ax_wf.set_title("Coherence-Weighted Phase Waterfall (Color = Δφ, Brightness = Coherence γ²)")
    ax_wf.set_xlabel("RF Frequency (MHz)")
    ax_wf.set_ylabel("Time (ms)")
    ax_wf.set_xlim(x_min, x_max)
    ax_wf.xaxis.set_major_locator(MultipleLocator(X_MAJOR_TICK_MHZ))
    ax_wf.xaxis.set_minor_locator(MultipleLocator(X_MINOR_TICK_MHZ))

    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=-180.0, vmax=180.0))
    sm.set_array([])
    cb = fig.colorbar(sm, cax=cax, label="Δφ (deg)")
    cb.set_ticks([-180, -90, 0, 90, 180])

    return fig


def plot_view_c_summary_table(data: dict, res: dict):
    """Figure 3: Pop-up diagnostic summary table for top coherent signals (unchanged)."""
    rows = res["station_rows"]
    n_rows = max(1, len(rows))
    fig_h = max(3.0, 1.5 + 0.42 * n_rows)

    fig, ax = plt.subplots(figsize=(11.5, fig_h), constrained_layout=True)
    fig.canvas.manager.set_window_title("View C: Coherent Signal Summary Table")
    ax.axis("off")

    mode = str(data["meta"].get("mode", "DUAL")).upper()
    title = (
        f"{data['json_path'].name}  |  {mode} ({res['num_bins']} bins × {res['fine_fft_size']} fine FFT, "
        f"RBW={res['rbw_khz']:.2f} kHz)\n"
        f"Frames: {res['n_frames_loaded']:,} ({res['dropped_frames']:,} zero/dropped skipped)  |  "
        f"Duration: {res['t_max_ms']:.1f} ms  |  DC Removal: {REMOVE_DC}"
    )
    ax.set_title(title, fontsize=10, pad=12)

    col_labels = [
        "RF (MHz)",
        "Raw Bin",
        "Ch1 (dBFS)",
        "Ch2 (dBFS)",
        "Ch2 - Ch1 (dB)",
        "Coherence γ²",
        "Mean Δφ (°)",
        "Phase Std (°)",
        "Best Lag (fr)",
    ]

    cell_text = [
        [
            f"{r['rf_mhz']:.3f}",
            f"{r['raw_bin']}",
            f"{r['ch1_db']:.2f}",
            f"{r['ch2_db']:.2f}",
            f"{r['gain_delta_db']:+.2f}",
            f"{r['coherence']:.3f}",
            f"{r['phase_mean_deg']:+.2f}",
            f"{r['phase_std_deg']:.2f}",
            f"{r['best_lag']:+d}",
        ]
        for r in rows
    ] or [["—"] * len(col_labels)]

    tbl = ax.table(cellText=cell_text, colLabels=col_labels, loc="center", cellLoc="center")
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(9.5)
    tbl.scale(1.0, 1.55)

    for (r_idx, c_idx), cell in tbl.get_celld().items():
        if r_idx == 0:
            cell.set_facecolor("#2b3a4a")
            cell.set_text_props(color="white", weight="bold")
        elif r_idx % 2 == 0:
            cell.set_facecolor("#f2f5f8")
        if r_idx > 0 and c_idx == 8 and rows and rows[r_idx - 1]["best_lag"] != 0:
            cell.set_facecolor("#f8d7da")

    return fig


def plot_view_d_all_valid_and_clusters(res: dict, view_d: dict):
    """
    Figure 4 (View D):
      Top          : All valid above-noise-floor stations' coherence-gated phase change, colored by cluster
      Bottom-Left  : Pairwise trajectory similarity matrix sorted by cluster (-1 opposite .. +1 co-located)
      Bottom-Right : 2D SVD relative bearing plane (angle ≈ relative azimuth, radius ≈ phase swing)
    """
    rf_sel = view_d["rf_mhz"]
    n_sel = len(rf_sel)
    clusters = view_d["clusters"]
    cluster_id = view_d["cluster_id"]

    fig = plt.figure(figsize=(14.5, 9.5), constrained_layout=True)
    fig.canvas.manager.set_window_title("View D: All Valid Stations — Phase Clustering & Relative Bearing Map")

    if n_sel == 0:
        ax = fig.add_subplot(111)
        ax.text(0.5, 0.5, "No stations met SNR_THRESH_DB & INST_COH_THRESH.\nLower thresholds in config.",
                ha="center", va="center", fontsize=12)
        ax.axis("off")
        return fig

    gs = fig.add_gridspec(2, 2, height_ratios=[1.15, 1.1], width_ratios=[1.1, 1.0])
    ax_tracks = fig.add_subplot(gs[0, :])
    ax_sim = fig.add_subplot(gs[1, 0])
    ax_svd = fig.add_subplot(gs[1, 1])

    palette = plt.get_cmap("tab10")
    t_ms = res["t_axis_ms"]
    rel_phase = view_d["rel_phase_deg"]

    # --- Top Panel: All valid phase stability tracks, colored by cluster ---
    linestyles = ["-", "--", "-.", ":"]
    for c_idx, members in enumerate(clusters):
        color = palette(c_idx % 10)
        freqs_summary = ", ".join(f"{rf_sel[m]:.1f}" for m in members)
        for rank_in_c, m in enumerate(members):
            ls = linestyles[rank_in_c % len(linestyles)]
            lbl = f"Cluster {c_idx + 1} ({freqs_summary} MHz)" if rank_in_c == 0 else None
            ax_tracks.plot(t_ms, rel_phase[:, m], color=color, ls=ls, lw=1.35, alpha=0.9, label=lbl)
            # Annotate frequency directly at the right edge of each trace
            ax_tracks.annotate(
                f"{rf_sel[m]:.1f}",
                xy=(t_ms[-1], rel_phase[-1, m]),
                xytext=(4, 0),
                textcoords="offset points",
                color=color,
                fontsize=7.5,
                va="center",
                fontweight="bold" if rank_in_c == 0 else "normal",
            )

    ax_tracks.axhline(0.0, color="k", lw=0.7, ls=":", alpha=0.5)
    ax_tracks.set_xlim(0.0, res["t_max_ms"] * 1.06)
    ax_tracks.set_title(
        f"All {n_sel} Valid Stations (SNR ≥ {SNR_THRESH_DB:.0f} dB both ch, p75 γ² ≥ {INST_COH_THRESH:.2f}) — "
        f"Coherence-Gated Δφ(t) − Δφ(0)  |  {view_d['mode_label']}"
    )
    ax_tracks.set_xlabel("Time (ms)")
    ax_tracks.set_ylabel("Relative Unwrapped Δφ (deg)")
    ax_tracks.grid(True, alpha=0.35)
    ax_tracks.legend(loc="upper left", fontsize=8, ncol=max(1, min(3, len(clusters))))

    # --- Bottom-Left Panel: Cluster-sorted Pairwise Similarity Matrix ---
    order = [m for members in clusters for m in members]
    sim_sorted = view_d["sim_matrix"][np.ix_(order, order)]
    labels_sorted = [f"{rf_sel[m]:.1f} (C{cluster_id[m] + 1})" for m in order]

    im = ax_sim.imshow(sim_sorted, cmap="coolwarm", vmin=-1.0, vmax=1.0, aspect="equal")
    ax_sim.set_xticks(range(n_sel))
    ax_sim.set_yticks(range(n_sel))
    ax_sim.set_xticklabels(labels_sorted, rotation=45, ha="right", fontsize=8)
    ax_sim.set_yticklabels(labels_sorted, fontsize=8)
    ax_sim.set_title("Pairwise Delay-Trajectory Similarity (+1 = Same Direction, −1 = Opposite)")

    # Draw dashed boundaries between clusters
    boundary = 0
    for members in clusters[:-1]:
        boundary += len(members)
        ax_sim.axhline(boundary - 0.5, color="k", lw=1.2, ls="--")
        ax_sim.axvline(boundary - 0.5, color="k", lw=1.2, ls="--")

    fig.colorbar(im, ax=ax_sim, fraction=0.046, pad=0.04, label="Similarity")

    # --- Bottom-Right Panel: 2D SVD Relative Bearing Plane ---
    coords = view_d["svd_coords"]
    max_r = float(np.max(np.linalg.norm(coords, axis=1))) if n_sel > 0 else 1.0
    max_r = max(max_r, 1e-6)

    # Reference rings and crosshairs
    theta_ring = np.linspace(0, 2 * np.pi, 200)
    for frac in (0.5, 1.0):
        ax_svd.plot(frac * max_r * np.cos(theta_ring), frac * max_r * np.sin(theta_ring),
                    color="0.82", lw=0.8, ls="--", zorder=0)
    ax_svd.axhline(0.0, color="0.75", lw=0.8, zorder=0)
    ax_svd.axvline(0.0, color="0.75", lw=0.8, zorder=0)

    for m in range(n_sel):
        c_idx = int(cluster_id[m])
        color = palette(c_idx % 10)
        x_val, y_val = coords[m, 0], coords[m, 1]
        ax_svd.plot([0.0, x_val], [0.0, y_val], color=color, lw=1.2, alpha=0.65)
        ax_svd.scatter(x_val, y_val, color=color, s=55, edgecolor="k", lw=0.6, zorder=3)
        ax_svd.annotate(
            f"{rf_sel[m]:.1f}",
            xy=(x_val, y_val),
            xytext=(5, 4),
            textcoords="offset points",
            fontsize=8.5,
            fontweight="bold",
            color=color,
        )

    lim = max_r * 1.25
    ax_svd.set_xlim(-lim, lim)
    ax_svd.set_ylim(-lim, lim)
    ax_svd.set_aspect("equal", adjustable="box")
    var_pct = 100.0 * view_d["svd_var_ratio"]
    ax_svd.set_title(
        f"2D SVD Relative Bearing Map ({var_pct[0] + var_pct[1]:.1f}% var in 2D)\n"
        f"(Same ray = same azimuth; opposite origin = 180° apart)"
    )
    ax_svd.set_xlabel(f"SVD Mode 1 ({var_pct[0]:.1f}% var)")
    ax_svd.set_ylabel(f"SVD Mode 2 ({var_pct[1]:.1f}% var)")
    ax_svd.grid(True, alpha=0.25)

    return fig


# =============================================================================
# MAIN EXECUTION
# =============================================================================
if __name__ == "__main__":
    target_json = Path(JSON_PATH) if JSON_PATH is not None else find_latest_dual_json(CAPTURE_DIR)
    print(f"[INFO] Loading {target_json} ...")

    capture = load_dual_channel_capture(
        json_path=target_json,
        max_frames=MAX_FRAMES,
        channel_layout=CHANNEL_LAYOUT,
        swap_iq=SWAP_IQ,
    )

    results = analyze_dual_channel(
        data=capture,
        fine_fft_size=FINE_FFT_SIZE,
        remove_dc=REMOVE_DC,
        skip_zero_frames=SKIP_ZERO_FRAMES,
        coherence_thresh=COHERENCE_THRESH,
        top_n_stations=TOP_N_STATIONS,
        min_peak_sep_mhz=MIN_PEAK_SEP_MHZ,
        manual_freqs_mhz=MANUAL_FREQS_MHZ,
        time_avg_ms=TIME_AVG_MS,
        max_lag_check=MAX_LAG_CHECK,
    )

    view_d_results = analyze_all_valid_and_cluster(
        res=results,
        snr_thresh_db=SNR_THRESH_DB,
        inst_coh_thresh=INST_COH_THRESH,
        local_floor_win_mhz=LOCAL_FLOOR_WIN_MHZ,
        min_peak_sep_mhz=MIN_PEAK_SEP_MHZ,
        phase_smooth_ms=PHASE_SMOOTH_MS,
        unwrap_coh_gate=UNWRAP_COH_GATE,
        cluster_corr_thresh=CLUSTER_CORR_THRESH,
    )

    print_summary_table(capture, results, view_d_results)

    plot_view_a_frequency_overview(capture, results, COHERENCE_THRESH)
    plot_view_b_time_stability(capture, results, COHERENCE_THRESH)
    plot_view_c_summary_table(capture, results)
    plot_view_d_all_valid_and_clusters(results, view_d_results)

    plt.show()
