#!/usr/bin/env python3
"""
remux.py -- Smart MKV->MP4 remux/transcode for Plex streaming

Modes:
  auto   - copy H.264 video, NVENC-encode anything else (falls back to x264)
  copy   - copy video as-is (fast remux)
  encode - force x264 CPU encode
  nvenc  - force NVENC GPU encode (any NVIDIA GPU; falls back to x264 if none)

Output (defaults chosen for Plex compatibility):
- Container: MP4 (+faststart)
- Audio 1 (default): AAC stereo 256 kbps (downmix from best ENG track)
- Audio 2 (optional): AC3 576 kbps (same track, preserve 5.1 when available)
- Subtitles: forced ENG subs auto-detected and embedded as mov_text
- Commentary: skipped by default (can keep with --keep-commentary)

Usage examples:
    # Auto mode (copy H.264, NVENC-encode HEVC/others):
    python remux.py "Movie.2024.1080p.BluRay.x264.DTS-FGT.mkv"

    # Force NVENC encode:
    python remux.py --mode nvenc "Movie.mkv"

    # NVENC with custom quality (lower = better, default 20):
    python remux.py --mode nvenc --nvenc-cq 18 "Movie.mkv"

    # Include all English subs (not just forced):
    python remux.py --subs eng "Movie.mkv"

    # Burn (hardcode) English subs into the video:
    python remux.py --subs eng --burn-subs "Movie.mkv"

    # Include forced subs only (auto-detected):
    python remux.py --subs forced "Movie.mkv"

    # Disable the AC3 secondary track:
    python remux.py --no-ac3 "Movie.mkv"

    # Drag-and-drop via batch wrapper:
    # Just drop files onto remux.bat

Notes:
- PGS/bitmap subs cannot be soft-embedded in MP4 -- they are skipped by default,
  but `--burn-subs` will hardcode them into the video via overlay (forces re-encode).
- If the main ENG audio is stereo, the AC3 secondary will be 2.0; if 5.1+, AC3 will be 5.1.
- Commentary tracks are filtered out of main audio selection by title pattern matching.
- NVENC auto-detection: if nvidia-smi is found, 'auto' mode uses NVENC; otherwise falls back to x264.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

# =============== Utilities ===============

def run(cmd, check=True, capture=False):
    return subprocess.run(cmd, check=check, capture_output=capture, encoding='utf-8', errors='replace')


def have(cmd):
    return shutil.which(cmd) is not None


# =============== FFprobe helpers ===============

def ffprobe_json(path):
    cmd = [
        "ffprobe", "-v", "error",
        "-print_format", "json",
        "-show_streams", "-show_format",
        str(path)
    ]
    res = run(cmd, capture=True)
    return json.loads(res.stdout)


def pick_video_stream(streams):
    """Returns the stream dict for the first video stream, or None."""
    for s in streams:
        if s.get("codec_type") == "video":
            return s
    return None


COMMENTARY_PAT = re.compile(r"commentary|comm|director|writer|cast|actors|crew", re.I)


def pick_main_audio(streams):
    """
    Returns the stream dict for the best main audio track.

    Logic:
      1. If any English audio exists, pick the best English track
         (prefers 6+ channels, deprioritizes commentary).
      2. Otherwise, use the PRIMARY audio track -- the stream flagged
         `disposition.default`, falling back to the first non-commentary
         audio stream, then to the first audio stream.
    """
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not audio_streams:
        return None

    eng_streams = [
        s for s in audio_streams
        if s.get("tags", {}).get("language", "").lower() in ("eng", "en")
    ]

    if eng_streams:
        best_stream = None
        best_score = -1
        for s in eng_streams:
            title = s.get("tags", {}).get("title", "")
            ch = int(s.get("channels", 0) or 0)
            is_comm = bool(COMMENTARY_PAT.search(title or ""))
            score = 0
            if ch >= 6:
                score += 2
            if is_comm:
                score -= 5
            else:
                score += 1
            if score > best_score:
                best_stream = s
                best_score = score
        return best_stream if best_stream else eng_streams[0]

    # No English audio -- use the primary track
    for s in audio_streams:
        if s.get("disposition", {}).get("default", 0) == 1:
            title = s.get("tags", {}).get("title", "")
            if not COMMENTARY_PAT.search(title or ""):
                return s
    for s in audio_streams:
        title = s.get("tags", {}).get("title", "")
        if not COMMENTARY_PAT.search(title or ""):
            return s
    return audio_streams[0]


def pick_eng_commentaries(streams):
    """Returns list of stream dicts for English commentary tracks."""
    results = []
    for s in streams:
        if s.get("codec_type") != "audio":
            continue
        lang = s.get("tags", {}).get("language", "").lower()
        title = s.get("tags", {}).get("title", "")
        if lang in ("eng", "en") and COMMENTARY_PAT.search(title or ""):
            results.append(s)
    return results


TEXT_SUB_CODECS = ("subrip", "srt", "mov_text", "ass", "ssa", "webvtt")
BITMAP_SUB_CODECS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle")


def pick_eng_subrip(streams, include_bitmap=False):
    """Returns list of English subtitle streams.

    Text codecs always; bitmap codecs (PGS/DVD/DVB) only when include_bitmap
    is True (caller intends to burn them in -- soft-embed in MP4 won't work).
    """
    allowed = TEXT_SUB_CODECS + (BITMAP_SUB_CODECS if include_bitmap else ())
    results = []
    for s in streams:
        if s.get("codec_type") != "subtitle":
            continue
        if s.get("codec_name") not in allowed:
            continue
        lang = s.get("tags", {}).get("language", "").lower()
        if lang in ("eng", "en"):
            results.append(s)
    return results


def pick_all_text_subs(streams, include_bitmap=False):
    """Returns list of stream dicts for all subtitles (text by default)."""
    allowed = TEXT_SUB_CODECS + (BITMAP_SUB_CODECS if include_bitmap else ())
    results = []
    for s in streams:
        if s.get("codec_type") != "subtitle":
            continue
        if s.get("codec_name") in allowed:
            results.append(s)
    return results


FORCED_PAT = re.compile(r"forced|signs?\s*[&/]?\s*songs?", re.I)


def pick_forced_subs(streams, include_bitmap=False):
    """Returns list of forced/signs-and-songs English subtitle streams.

    Detection order:
    1. disposition.forced flag set by the muxer
    2. title contains 'forced' or 'signs & songs' (common in anime)
    3. If only one short English sub exists alongside a full one, assume it's forced

    Bitmap codecs are only considered when include_bitmap is True.
    """
    allowed = TEXT_SUB_CODECS + (BITMAP_SUB_CODECS if include_bitmap else ())
    forced = []
    eng_text_subs = []

    for s in streams:
        if s.get("codec_type") != "subtitle":
            continue
        if s.get("codec_name") not in allowed:
            continue
        lang = s.get("tags", {}).get("language", "").lower()
        if lang not in ("eng", "en", ""):
            continue

        eng_text_subs.append(s)
        title = s.get("tags", {}).get("title", "")
        disp = s.get("disposition", {})

        if disp.get("forced", 0) == 1:
            forced.append(s)
        elif FORCED_PAT.search(title):
            forced.append(s)

    # Heuristic: if there are exactly 2 English text subs and none were flagged,
    # check if one has far fewer frames (likely forced/signs-only)
    if not forced and len(eng_text_subs) == 2:
        a, b = eng_text_subs
        a_frames = int(a.get("nb_read_packets", a.get("tags", {}).get("NUMBER_OF_FRAMES", 0)) or 0)
        b_frames = int(b.get("nb_read_packets", b.get("tags", {}).get("NUMBER_OF_FRAMES", 0)) or 0)
        if a_frames and b_frames:
            if a_frames < b_frames * 0.3:
                forced.append(a)
            elif b_frames < a_frames * 0.3:
                forced.append(b)

    return forced


def has_nvidia_gpu():
    """Check if NVENC is available via nvidia-smi."""
    return shutil.which("nvidia-smi") is not None


# =============== Filename helper ===============
YEAR_REGEX = r"(?<!\d)(19\d{2}|20\d{2}|210\d)(?!\d)"
RES_REGEX = r"(480p|720p|1080p|2160p|4K|8K)"
EPISODE_REGEX = r"(S\d{2,}E\d{2,}(?:E\d{2,})?)"
SRC_PATTERNS = ["BluRay", "WEB-DL", "WEBRip", "BDRip", "HDRip", "AMZN", "NF", "HULU"]


def standardized_name(input_path: Path):
    base = input_path.stem
    y = re.search(YEAR_REGEX, base)
    year = y.group(1) if y else None
    r = re.search(RES_REGEX, base, re.I)
    res = r.group(1) if r else "1080p"
    ep = re.search(EPISODE_REGEX, base, re.I)
    source = "WEB"
    for tok in SRC_PATTERNS:
        if re.search(tok, base, re.I):
            source = tok
            break
    title = re.split(YEAR_REGEX, base)[0]
    title = re.sub(r"[._]", " ", title).strip()
    if not year:
        return input_path.with_suffix(".mp4").name
    if ep:
        ep_tag = ep.group(1).upper()
        return f"{title} ({year}) {ep_tag} {source} {res}.mp4"
    return f"{title} ({year}) {source} {res}.mp4"


# =============== Command builder ===============

def build_ffmpeg_cmd(
    src: Path,
    out: Path,
    mode: str,
    crf: int,
    preset: str,
    add_ac3: bool,
    aac_bitrate: str,
    ac3_bitrate: str,
    keep_commentary: bool,
    subs_mode: str,
    nvenc_cq: int = 20,
    nvenc_preset: str = "p7",
    burn_subs: bool = False,
):
    info = ffprobe_json(src)
    streams = info.get("streams", [])

    v_stream = pick_video_stream(streams)
    if v_stream is None:
        raise SystemExit("No video stream found")

    # Use ABSOLUTE stream index from ffprobe's "index" field
    v_abs_idx = v_stream.get("index")
    v_codec = v_stream.get("codec_name", "")
    pix_fmt = v_stream.get("pix_fmt", "")
    height = int(v_stream.get("height", 1080) or 1080)

    # Determine video encode strategy
    use_nvenc = False
    copy_video = False

    if mode == "auto":
        if v_codec in ("h264", "hevc", "h265", "av1"):
            copy_video = True
        elif has_nvidia_gpu():
            use_nvenc = True
        # else: fall through to x264
    elif mode == "copy":
        copy_video = True
    elif mode == "nvenc":
        use_nvenc = True
    # else mode == "encode": use x264

    # NVENC requires an NVIDIA GPU. If one was requested but isn't available,
    # fall back to the libx264 CPU encoder instead of failing.
    if use_nvenc and not has_nvidia_gpu():
        print("  WARNING: NVENC requested but no NVIDIA GPU detected -- falling back to libx264.")
        use_nvenc = False

    main_audio = pick_main_audio(streams)
    if main_audio is None:
        raise SystemExit("No audio stream found")

    # Use ABSOLUTE stream index
    main_a_abs_idx = main_audio.get("index")
    main_channels = int(main_audio.get("channels", 2) or 2)
    main_lang = main_audio.get("tags", {}).get("language", "und")

    comm_streams = pick_eng_commentaries(streams) if keep_commentary else []

    if subs_mode == "forced":
        sub_streams = pick_forced_subs(streams, include_bitmap=burn_subs)
    elif subs_mode == "eng":
        sub_streams = pick_eng_subrip(streams, include_bitmap=burn_subs)
    elif subs_mode == "all":
        sub_streams = pick_all_text_subs(streams, include_bitmap=burn_subs)
    else:
        sub_streams = []

    # --burn-subs: force re-encode so we can hardcode subs into the video
    if burn_subs and sub_streams:
        if copy_video:
            copy_video = False
            if has_nvidia_gpu():
                use_nvenc = True
            # else: fall through to x264

    # Burn subs into video when re-encoding:
    #   - --burn-subs: always burn the first selected sub track
    #   - --subs forced (without --burn-subs): burn forced subs when already re-encoding
    burn_sub_idx = None
    burn_is_bitmap = False
    burn_target_abs_idx = None
    should_burn = (burn_subs and sub_streams) or (subs_mode == "forced" and sub_streams and not copy_video)
    if should_burn:
        burn_target_abs_idx = sub_streams[0].get("index")
        burn_is_bitmap = sub_streams[0].get("codec_name", "") in BITMAP_SUB_CODECS
        sub_count = 0
        for s in streams:
            if s.get("codec_type") == "subtitle":
                if s.get("index") == burn_target_abs_idx:
                    burn_sub_idx = sub_count
                    break
                sub_count += 1

    # Log skipped PGS/bitmap subs (except the one we're burning in)
    for s in streams:
        if s.get("codec_type") == "subtitle" and s.get("codec_name") in BITMAP_SUB_CODECS:
            if s.get("index") == burn_target_abs_idx:
                continue
            lang = s.get("tags", {}).get("language", "?")
            print(f"  (skipping bitmap sub: {s.get('codec_name')} [{lang}] -- can't embed in MP4)")

    cmd = ["ffmpeg", "-hide_banner", "-y"]

    # Hardware-accelerated decoding (frames return to CPU for encoding flexibility)
    if use_nvenc and v_codec in ("hevc", "h265"):
        cmd += ["-hwaccel", "cuda"]

    cmd += ["-i", str(src)]

    # Map using ABSOLUTE indices: 0:{index} not 0:a:{index}
    if burn_is_bitmap:
        # Bitmap subs (PGS/DVD/DVB) can't use the text-based `subtitles=` filter;
        # route the video through an overlay in filter_complex instead.
        cmd += ["-filter_complex", f"[0:v:0][0:s:{burn_sub_idx}]overlay[v]"]
        cmd += ["-map", "[v]"]
    else:
        cmd += ["-map", f"0:{v_abs_idx}"]
    cmd += ["-map", f"0:{main_a_abs_idx}"]  # becomes output a:0
    if add_ac3:
        cmd += ["-map", f"0:{main_a_abs_idx}"]  # becomes output a:1

    for cs in comm_streams:
        cmd += ["-map", f"0:{cs.get('index')}"]

    # Only map subs as soft streams when NOT burning them in
    if sub_streams and burn_sub_idx is None:
        for ss in sub_streams:
            cmd += ["-map", f"0:{ss.get('index')}"]

    # Video codec + burn-in filter (text subs only; bitmap subs handled via filter_complex above)
    vf_filters = []
    if burn_sub_idx is not None and not burn_is_bitmap:
        escaped_path = str(src).replace("\\", "/").replace(":", "\\:")
        vf_filters.append(f"subtitles='{escaped_path}':si={burn_sub_idx}")

    if copy_video:
        cmd += ["-c:v", "copy"]
    elif use_nvenc:
        cmd += [
            "-c:v", "h264_nvenc",
            "-preset", nvenc_preset,
            "-tune", "hq",
            "-rc", "vbr",
            "-cq", str(nvenc_cq),
            "-b:v", "0",
            "-spatial_aq", "1",
            "-temporal_aq", "1",
            "-rc-lookahead", "32",
            "-profile:v", "high",
            "-level:v", "4.1",
            "-pix_fmt", "yuv420p",
        ]
    else:
        x264_params = (
            "keyint=240:min-keyint=24:scenecut=40:ref=4:bframes=8:"
            "vbv-maxrate=10000:vbv-bufsize=20000:aq-mode=3:rc-lookahead=40:"
            "me=umh:subme=8"
        )
        cmd += [
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-profile:v", "high",
            "-level:v", "4.1",
            "-x264-params", x264_params,
        ]

    if vf_filters:
        cmd += ["-vf", ",".join(vf_filters)]

    # Audio encoders - OUTPUT indices (a:0, a:1 in the output file)
    cmd += [
        "-c:a:0", "aac", "-b:a:0", aac_bitrate, "-ac:a:0", "2",
        "-disposition:a:0", "default",
        "-metadata:s:a:0", f"language={main_lang}",
        "-metadata:s:a:0", "title=Stereo AAC",
    ]

    if add_ac3:
        ac3_ch = 6 if main_channels >= 6 else 2
        cmd += [
            "-c:a:1", "ac3", "-b:a:1", ac3_bitrate, "-ac:a:1", str(ac3_ch),
            "-disposition:a:1", "0",
            "-metadata:s:a:1", f"language={main_lang}",
            "-metadata:s:a:1", f"title={'5.1' if ac3_ch >= 6 else '2.0'} AC3",
        ]

    for idx, cs in enumerate(comm_streams, start=(2 if add_ac3 else 1)):
        cmd += [f"-c:a:{idx}", "copy", f"-disposition:a:{idx}", "0"]

    # Soft-embed subs only when not burning (copy mode fallback)
    if sub_streams and burn_sub_idx is None:
        cmd += ["-c:s", "mov_text"]
        for si, ss in enumerate(sub_streams):
            lang = ss.get("tags", {}).get("language", "eng")
            title = ss.get("tags", {}).get("title", "")
            disp = ss.get("disposition", {})
            is_forced = (disp.get("forced", 0) == 1 or FORCED_PAT.search(title))
            cmd += [f"-metadata:s:s:{si}", f"language={lang}"]
            if is_forced:
                cmd += [f"-disposition:s:{si}", "forced"]
            elif si == 0:
                cmd += [f"-disposition:s:{si}", "0"]
    elif burn_sub_idx is not None:
        cmd += ["-sn"]

    cmd += ["-movflags", "+faststart", str(out)]

    encode_method = "copy" if copy_video else ("nvenc" if use_nvenc else "x264")
    return cmd, {
        "copy_video": copy_video,
        "encode_method": encode_method,
        "video_codec": v_codec,
        "pix_fmt": pix_fmt,
        "main_audio_channels": main_channels,
        "main_audio_lang": main_lang,
        "mapped_commentaries": len(comm_streams),
        "mapped_subs": len(sub_streams),
        "burned_subs": burn_sub_idx is not None,
        "burned_is_bitmap": burn_is_bitmap,
        "burned_sub_codec": sub_streams[0].get("codec_name") if burn_sub_idx is not None else None,
    }


# =============== Main ===============

def main():
    ap = argparse.ArgumentParser(
        description="Smart MKV to MP4 remux/transcode with dual audio & NVENC support",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples:\n"
               "  python remux.py movie.mkv                    # auto: copy h264, nvenc others\n"
               "  python remux.py --mode nvenc movie.mkv       # force NVENC encode\n"
               "  python remux.py --subs forced movie.mkv      # embed forced subs\n"
               "  python remux.py --subs eng movie.mkv         # embed all English subs\n"
               "  python remux.py --subs eng --burn-subs movie.mkv  # hardcode English subs\n"
               "  python remux.py --nvenc-cq 18 movie.mkv      # higher quality NVENC\n"
               "  python remux.py --mode copy movie.mkv        # fast remux (no re-encode)\n",
    )
    ap.add_argument("input_file", nargs="+", help="Input video file(s)")
    ap.add_argument("-o", "--output-dir", help="Output directory (default: ~/Videos/Encoded_Movies)")
    ap.add_argument("--mode", choices=["auto", "copy", "encode", "nvenc"], default="auto",
                    help="auto=copy h264/nvenc others, copy=remux only, encode=x264, nvenc=GPU")
    ap.add_argument("--crf", type=int, default=19, help="x264 CRF (default: 19)")
    ap.add_argument("--preset", default="slower", help="x264 preset (default: slower)")
    ap.add_argument("--nvenc-cq", type=int, default=19, help="NVENC CQ value (default: 20, lower=better)")
    ap.add_argument("--nvenc-preset", default="p7", help="NVENC preset p1-p7 (default: p7=quality)")
    ap.add_argument("--no-ac3", action="store_true", help="Skip AC3 surround track")
    ap.add_argument("--aac-bitrate", default="256k")
    ap.add_argument("--ac3-bitrate", default="576k")
    ap.add_argument("--keep-commentary", action="store_true", help="Include commentary tracks")
    ap.add_argument("--subs", choices=["none", "forced", "eng", "all"], default="forced",
                    help="Subtitle mode (default: forced)")
    ap.add_argument("--burn-subs", action="store_true",
                    help="Hardcode (burn in) subtitles into video (forces re-encode)")
    args = ap.parse_args()

    if not have("ffmpeg") or not have("ffprobe"):
        print("ffmpeg/ffprobe not found.")
        sys.exit(1)

    success = 0
    fail = 0

    for input_file in args.input_file:
        src = Path(input_file)
        if not src.is_file():
            print(f"Not found: {src}")
            fail += 1
            continue

        out_dir = Path(args.output_dir) if args.output_dir else Path.home() / "Videos" / "Encoded_Movies"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / standardized_name(src)

        try:
            cmd, meta = build_ffmpeg_cmd(
                src=src, out=out, mode=args.mode, crf=args.crf, preset=args.preset,
                add_ac3=not args.no_ac3, aac_bitrate=args.aac_bitrate,
                ac3_bitrate=args.ac3_bitrate, keep_commentary=args.keep_commentary,
                subs_mode=args.subs, nvenc_cq=args.nvenc_cq, nvenc_preset=args.nvenc_preset,
                burn_subs=args.burn_subs,
            )
        except SystemExit as e:
            print(f"Error: {e}")
            fail += 1
            continue

        ac3_label = f" + AC3 {'5.1' if meta['main_audio_channels'] >= 6 else '2.0'}" if not args.no_ac3 else ""

        print("========================================")
        print(f"  Input : {src.name}")
        print(f"  Output: {out.name}")
        print(f"  Video : {meta['video_codec']} {meta['pix_fmt']} -> {meta['encode_method']}")
        print(f"  Audio : {meta['main_audio_lang']} {meta['main_audio_channels']}ch -> AAC{ac3_label}")
        if meta["burned_subs"]:
            kind = "English" if args.burn_subs else "forced"
            method = f" ({meta['burned_sub_codec']} overlay)" if meta["burned_is_bitmap"] else ""
            print(f"  Subs  : burning {kind} subs into video{method}")
        elif meta["mapped_subs"]:
            print(f"  Subs  : {meta['mapped_subs']} track(s) as mov_text")
        if meta["mapped_commentaries"]:
            print(f"  Comm  : {meta['mapped_commentaries']} commentary track(s)")
        print("========================================")

        try:
            run(cmd, check=True)
            # Show file sizes
            in_mb = src.stat().st_size / 1048576
            out_mb = out.stat().st_size / 1048576
            print(f"\nDone: {out.name}")
            print(f"  {in_mb:.0f} MB -> {out_mb:.0f} MB ({out_mb/in_mb*100:.0f}%)")
            success += 1
        except subprocess.CalledProcessError as e:
            print(f"\nFailed (exit {e.returncode}): {src.name}")
            fail += 1

    if len(args.input_file) > 1:
        print(f"\nTotal: {success} ok, {fail} failed")


if __name__ == "__main__":
    main()