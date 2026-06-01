#!/usr/bin/env python3
"""
Video Quality Scorer v2.0 - Comprehensive video file analysis
Extracts all available ffprobe metadata and generates quality scores
"""

import os
import sys
import json
import subprocess
import re
from pathlib import Path

# ─── Terminal Colors (Windows-safe via ANSI) ─────────────────────────────────
class C:
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    RED     = "\033[91m"
    GREEN   = "\033[92m"
    YELLOW  = "\033[93m"
    BLUE    = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN    = "\033[96m"
    WHITE   = "\033[97m"
    GRAY    = "\033[90m"

def colorize(text, color):
    return f"{color}{text}{C.RESET}"

def run_command(cmd):
    """Run a command and return output"""
    try:
        result = subprocess.run(
            cmd, capture_output=True, check=True,
            encoding='utf-8', errors='replace'
        )
        return result.stdout.strip()
    except Exception:
        return None

def get_video_info(file_path):
    """Get comprehensive video information using ffprobe JSON output"""
    cmd = [
        'ffprobe', '-v', 'quiet', '-print_format', 'json',
        '-show_format', '-show_streams', '-show_chapters',
        file_path
    ]
    output = run_command(cmd)
    if output:
        return json.loads(output)
    return None

def get_frame_info(file_path, count=500):
    """Get packet-level info for bitrate variability analysis"""
    cmd = [
        'ffprobe', '-v', 'quiet', '-print_format', 'json',
        '-select_streams', 'v:0',
        '-show_packets',
        '-read_intervals', '%+60',  # Read first 60 seconds only for speed
        file_path
    ]
    output = run_command(cmd)
    if output:
        try:
            data = json.loads(output)
            return data.get('packets', [])
        except Exception:
            pass
    return []

def parse_pix_fmt(pix_fmt):
    """Determine bit depth and chroma subsampling from pixel format"""
    bit_depth = 8
    chroma = "4:2:0"

    if not pix_fmt:
        return bit_depth, chroma, "Unknown"

    fmt = pix_fmt.lower()

    # Bit depth detection
    if '12le' in fmt or '12be' in fmt:
        bit_depth = 12
    elif '10le' in fmt or '10be' in fmt or 'p010' in fmt or 'x2' in fmt:
        bit_depth = 10
    elif '16le' in fmt or '16be' in fmt:
        bit_depth = 16

    # Chroma subsampling
    if '444' in fmt:
        chroma = "4:4:4"
    elif '422' in fmt:
        chroma = "4:2:2"
    elif '420' in fmt:
        chroma = "4:2:0"
    elif 'yuyv' in fmt or 'uyvy' in fmt:
        chroma = "4:2:2"

    return bit_depth, chroma, pix_fmt

def detect_hdr_info(video_stream):
    """Detect HDR format from stream metadata"""
    color_transfer = video_stream.get('color_transfer', '').lower()
    color_primaries = video_stream.get('color_primaries', '').lower()
    color_space = video_stream.get('color_space', '').lower()

    hdr_type = "SDR"
    hdr_details = []

    # Check side_data_list for HDR metadata
    side_data = video_stream.get('side_data_list', [])
    has_mastering_display = False
    has_content_light = False
    mastering_info = {}
    light_info = {}

    for sd in side_data:
        sd_type = sd.get('side_data_type', '')
        if 'Mastering display' in sd_type:
            has_mastering_display = True
            mastering_info = sd
        elif 'Content light level' in sd_type:
            has_content_light = True
            light_info = sd
        elif 'DOVI' in sd_type or 'Dolby Vision' in sd_type:
            dv_profile = sd.get('dv_profile', sd.get('dovi_profile', '?'))
            dv_level = sd.get('dv_level', sd.get('dovi_level', '?'))
            hdr_details.append(f"Dolby Vision Profile {dv_profile} Level {dv_level}")
            hdr_type = "Dolby Vision"

    # PQ = HDR10 / HDR10+ / Dolby Vision
    if color_transfer in ['smpte2084', 'smpte-st-2084']:
        if hdr_type != "Dolby Vision":
            hdr_type = "HDR10"
        if has_mastering_display:
            hdr_details.append("Mastering Display Metadata present")
        if has_content_light:
            max_cll = light_info.get('max_content', light_info.get('MaxCLL', 'N/A'))
            max_fall = light_info.get('max_average', light_info.get('MaxFALL', 'N/A'))
            hdr_details.append(f"MaxCLL: {max_cll}, MaxFALL: {max_fall}")
    elif color_transfer in ['arib-std-b67', 'hlg']:
        hdr_type = "HLG"

    # BT.2020 without PQ/HLG could be WCG (Wide Color Gamut)
    if color_primaries == 'bt2020' and hdr_type == "SDR":
        hdr_type = "WCG (BT.2020 SDR)"

    color_info = {
        'transfer': color_transfer or 'N/A',
        'primaries': color_primaries or 'N/A',
        'space': color_space or 'N/A',
    }

    return hdr_type, hdr_details, color_info

def detect_encoder(video_stream, format_info):
    """Try to detect the encoder used from tags"""
    # Check stream tags first
    tags = video_stream.get('tags', {})
    format_tags = format_info.get('tags', {})

    encoder = tags.get('encoder', tags.get('ENCODER', ''))
    if not encoder:
        encoder = format_tags.get('encoder', format_tags.get('ENCODER', ''))

    handler = tags.get('handler_name', '')
    writing_lib = tags.get('writing_library', tags.get('WRITING_LIBRARY', ''))

    # Parse for known encoders
    detected = "Unknown"
    details = ""

    check_str = f"{encoder} {handler} {writing_lib}".lower()

    if 'x264' in check_str:
        detected = "x264"
        # Try to extract CRF
        crf_match = re.search(r'crf[=:](\d+\.?\d*)', check_str)
        preset_match = re.search(r'preset[=:](\w+)', check_str)
        if crf_match:
            details += f"CRF {crf_match.group(1)}"
        if preset_match:
            details += f" / {preset_match.group(1)}" if details else preset_match.group(1)
    elif 'x265' in check_str:
        detected = "x265"
        crf_match = re.search(r'crf[=:](\d+\.?\d*)', check_str)
        preset_match = re.search(r'preset[=:](\w+)', check_str)
        if crf_match:
            details += f"CRF {crf_match.group(1)}"
        if preset_match:
            details += f" / {preset_match.group(1)}" if details else preset_match.group(1)
    elif 'svt-av1' in check_str or 'svtav1' in check_str:
        detected = "SVT-AV1"
    elif 'libaom' in check_str or 'aom' in check_str:
        detected = "libaom (AV1)"
    elif 'rav1e' in check_str:
        detected = "rav1e (AV1)"
    elif 'nvenc' in check_str:
        detected = "NVENC (Hardware)"
    elif 'amf' in check_str:
        detected = "AMD AMF (Hardware)"
    elif 'qsv' in check_str:
        detected = "Intel QSV (Hardware)"
    elif 'videotoolbox' in check_str:
        detected = "VideoToolbox (Apple HW)"
    elif 'handbrake' in check_str:
        detected = "HandBrake"
    elif 'lavf' in check_str or 'lavc' in check_str:
        detected = "FFmpeg/Libav"
    elif encoder:
        detected = encoder

    raw_tags = []
    if encoder:
        raw_tags.append(f"encoder: {encoder}")
    if writing_lib:
        raw_tags.append(f"writing_lib: {writing_lib}")

    return detected, details, raw_tags

def analyze_bitrate_variability(packets):
    """Analyze bitrate distribution from packet data"""
    if not packets:
        return None

    sizes = []
    for pkt in packets:
        try:
            size = int(pkt.get('size', 0))
            if size > 0:
                sizes.append(size)
        except (ValueError, TypeError):
            continue

    if len(sizes) < 10:
        return None

    avg_size = sum(sizes) / len(sizes)
    min_size = min(sizes)
    max_size = max(sizes)
    variance = sum((s - avg_size) ** 2 for s in sizes) / len(sizes)
    std_dev = variance ** 0.5
    cv = (std_dev / avg_size) * 100 if avg_size > 0 else 0  # Coefficient of variation

    # Detect CBR vs VBR
    if cv < 15:
        mode = "CBR (Constant)"
    elif cv < 40:
        mode = "VBR (Variable)"
    else:
        mode = "VBR (Highly Variable)"

    # Calculate keyframe interval from I-frames
    keyframe_positions = []
    for i, pkt in enumerate(packets):
        flags = pkt.get('flags', '')
        if 'K' in flags:
            keyframe_positions.append(i)

    avg_keyframe_interval = None
    if len(keyframe_positions) >= 2:
        intervals = [keyframe_positions[i+1] - keyframe_positions[i]
                      for i in range(len(keyframe_positions)-1)]
        avg_keyframe_interval = sum(intervals) / len(intervals)

    return {
        'packet_count': len(sizes),
        'avg_size': avg_size,
        'min_size': min_size,
        'max_size': max_size,
        'std_dev': std_dev,
        'cv': cv,
        'mode': mode,
        'max_to_avg_ratio': max_size / avg_size if avg_size > 0 else 0,
        'keyframe_interval': avg_keyframe_interval,
        'keyframe_count': len(keyframe_positions),
    }

def calculate_efficiency_score(bitrate, resolution, codec):
    """Calculate encoding efficiency based on bitrate per pixel"""
    width, height = resolution
    pixels = width * height
    if pixels == 0:
        return 50

    bitrate_per_mp = bitrate / (pixels / 1_000_000)

    codec_multipliers = {
        'h265': 1.5, 'hevc': 1.5,
        'av1': 2.0,
        'vp9': 1.4,
        'h264': 1.0,
        'mpeg4': 0.7,
        'mpeg2': 0.5
    }

    multiplier = codec_multipliers.get(codec.lower(), 1.0)
    adjusted_bitrate = bitrate_per_mp / multiplier

    if codec.lower() == 'h264':
        if adjusted_bitrate < 4.0: return 100
        elif adjusted_bitrate < 6.0: return 85
        elif adjusted_bitrate < 8.0: return 70
        elif adjusted_bitrate < 10.0: return 55
        else: return 40
    else:
        if adjusted_bitrate < 1.5: return 100
        elif adjusted_bitrate < 3.0: return 90
        elif adjusted_bitrate < 5.0: return 75
        elif adjusted_bitrate < 8.0: return 60
        else: return 40

def format_duration(seconds):
    """Format seconds into H:MM:SS"""
    if seconds <= 0:
        return "0:00"
    hours = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"

def score_bar(score, width=20):
    """Generate a visual score bar"""
    filled = int(score / 100 * width)
    empty = width - filled
    if score >= 80:
        color = C.GREEN
    elif score >= 60:
        color = C.YELLOW
    else:
        color = C.RED
    return f"{color}{'█' * filled}{C.GRAY}{'░' * empty}{C.RESET} {color}{score}{C.RESET}/100"

def analyze_video_quality(file_path):
    """Analyze video and generate comprehensive quality report"""

    filename = os.path.basename(file_path)
    file_size = os.path.getsize(file_path)
    file_size_gb = file_size / (1024**3)
    file_size_mb = file_size / (1024**2)

    print()
    print(colorize("╔══════════════════════════════════════════════════════════════╗", C.CYAN))
    print(colorize("║", C.CYAN) + colorize("  VIDEO QUALITY SCORER v2.0", C.BOLD) + " " * 34 + colorize("║", C.CYAN))
    print(colorize("╚══════════════════════════════════════════════════════════════╝", C.CYAN))
    print()
    print(f"  {colorize('File:', C.DIM)} {filename}")
    if file_size_gb >= 1.0:
        print(f"  {colorize('Size:', C.DIM)} {file_size_gb:.2f} GB ({file_size:,} bytes)")
    else:
        print(f"  {colorize('Size:', C.DIM)} {file_size_mb:.1f} MB ({file_size:,} bytes)")

    # ─── Get video info ──────────────────────────────────────────────────────
    info = get_video_info(file_path)
    if not info:
        print(colorize("\n  Error: Could not read video information", C.RED))
        return

    # ─── Categorize streams ──────────────────────────────────────────────────
    video_stream = None
    audio_streams = []
    subtitle_streams = []
    attachment_streams = []

    for stream in info.get('streams', []):
        codec_type = stream.get('codec_type', '')
        if codec_type == 'video' and not video_stream:
            # Skip image-based "video" streams (album art, thumbnails)
            if stream.get('codec_name', '') in ['mjpeg', 'png', 'bmp']:
                attachment_streams.append(stream)
                continue
            video_stream = stream
        elif codec_type == 'audio':
            audio_streams.append(stream)
        elif codec_type == 'subtitle':
            subtitle_streams.append(stream)
        elif codec_type == 'attachment':
            attachment_streams.append(stream)

    if not video_stream:
        print(colorize("\n  Error: No video stream found", C.RED))
        return

    format_info = info.get('format', {})
    chapters = info.get('chapters', [])

    # ─── Container Info ──────────────────────────────────────────────────────
    container = format_info.get('format_long_name', format_info.get('format_name', 'Unknown'))
    container_short = format_info.get('format_name', '?')
    format_tags = format_info.get('tags', {})
    title = format_tags.get('title', format_tags.get('TITLE', ''))

    # ─── Video Properties ────────────────────────────────────────────────────
    codec = video_stream.get('codec_name', 'unknown')
    codec_long = video_stream.get('codec_long_name', codec)
    profile = video_stream.get('profile', 'N/A')
    level_raw = video_stream.get('level', None)
    width = int(video_stream.get('width', 0))
    height = int(video_stream.get('height', 0))
    pix_fmt = video_stream.get('pix_fmt', '')
    field_order = video_stream.get('field_order', 'progressive')
    duration = float(format_info.get('duration', 0))

    # Frame rate
    r_frame_rate = video_stream.get('r_frame_rate', '0/1')
    avg_frame_rate = video_stream.get('avg_frame_rate', '0/1')
    try:
        fps_num, fps_den = map(int, r_frame_rate.split('/'))
        fps = fps_num / fps_den if fps_den else 0
    except Exception:
        fps = 0
    try:
        avg_num, avg_den = map(int, avg_frame_rate.split('/'))
        avg_fps = avg_num / avg_den if avg_den else 0
    except Exception:
        avg_fps = 0

    # Total frames
    nb_frames = video_stream.get('nb_frames', None)
    if nb_frames and nb_frames != 'N/A':
        try:
            nb_frames = int(nb_frames)
        except ValueError:
            nb_frames = None
    else:
        nb_frames = None

    # Bit depth & chroma
    bit_depth, chroma, pix_fmt_raw = parse_pix_fmt(pix_fmt)
    # Some streams report bits_per_raw_sample directly
    bprs = video_stream.get('bits_per_raw_sample', None)
    if bprs and bprs != 'N/A':
        try:
            bit_depth = int(bprs)
        except ValueError:
            pass

    # HDR
    hdr_type, hdr_details, color_info = detect_hdr_info(video_stream)

    # Encoder
    encoder_name, encoder_details, encoder_raw_tags = detect_encoder(video_stream, format_info)

    # Profile/Level formatting
    level_str = ""
    if level_raw is not None and level_raw != -99:
        # H.264/H.265 levels are stored as level * 10 or * 30
        if codec.lower() in ['h264', 'h265', 'hevc']:
            level_val = level_raw / 30 if level_raw > 100 else level_raw / 10
            level_str = f"@L{level_val:.1f}"
        else:
            level_str = f" Level {level_raw}"

    # ─── Bitrate Calculation ─────────────────────────────────────────────────
    video_bitrate = 0
    try:
        video_bitrate = int(video_stream.get('bit_rate', 0))
    except (ValueError, TypeError):
        pass

    if video_bitrate == 0 and 'bit_rate' in format_info:
        try:
            total_bitrate = int(format_info['bit_rate'])
            audio_bitrate_total = sum(int(a.get('bit_rate', 128000)) for a in audio_streams)
            video_bitrate = max(0, total_bitrate - audio_bitrate_total)
        except (ValueError, TypeError):
            pass

    video_bitrate_mbps = video_bitrate / 1_000_000
    total_bitrate = int(format_info.get('bit_rate', 0))
    total_bitrate_mbps = total_bitrate / 1_000_000

    # ─── Resolution Scoring ──────────────────────────────────────────────────
    if width >= 7680:
        res_name, res_score = "8K", 100
    elif width >= 3840:
        res_name, res_score = "4K UHD", 95
    elif width >= 2560:
        res_name, res_score = "1440p QHD", 85
    elif width >= 1920:
        res_name, res_score = "1080p FHD", 80
    elif width >= 1280:
        res_name, res_score = "720p HD", 60
    elif width >= 854:
        res_name, res_score = "480p SD", 40
    else:
        res_name, res_score = f"{width}x{height}", 30

    # Aspect ratio
    aspect_ratio = width / height if height > 0 else 0
    if 2.35 <= aspect_ratio <= 2.40:
        ar_label = "Cinemascope 2.39:1"
    elif 1.77 <= aspect_ratio <= 1.78:
        ar_label = "16:9"
    elif 1.85 <= aspect_ratio <= 1.87:
        ar_label = "Theatrical 1.85:1"
    elif 2.20 <= aspect_ratio <= 2.22:
        ar_label = "70mm 2.21:1"
    elif 1.33 <= aspect_ratio <= 1.34:
        ar_label = "4:3"
    elif 2.00 <= aspect_ratio <= 2.01:
        ar_label = "Univisium 2:1"
    elif 1.89 <= aspect_ratio <= 1.91:
        ar_label = "Digital IMAX 1.9:1"
    elif 1.43 <= aspect_ratio <= 1.44:
        ar_label = "IMAX 1.43:1"
    else:
        ar_label = f"{aspect_ratio:.2f}:1"

    # Display aspect ratio from stream (accounts for SAR/anamorphic)
    dar = video_stream.get('display_aspect_ratio', '')
    sar = video_stream.get('sample_aspect_ratio', '')

    # ─── Bitrate Quality Scoring ─────────────────────────────────────────────
    if width >= 3840:
        targets = {'excellent': 25, 'good': 15, 'fair': 8}
    elif width >= 1920:
        targets = {'excellent': 8, 'good': 5, 'fair': 3}
    elif width >= 1280:
        targets = {'excellent': 5, 'good': 3, 'fair': 1.5}
    else:
        targets = {'excellent': 2.5, 'good': 1.5, 'fair': 0.8}

    # Adjust targets for more efficient codecs
    codec_lower = codec.lower()
    if codec_lower in ['hevc', 'h265']:
        targets = {k: v * 0.65 for k, v in targets.items()}
    elif codec_lower == 'av1':
        targets = {k: v * 0.5 for k, v in targets.items()}

    if video_bitrate_mbps >= targets['excellent']:
        bitrate_score, bitrate_rating = 100, "Excellent"
    elif video_bitrate_mbps >= targets['good']:
        bitrate_score, bitrate_rating = 80, "Good"
    elif video_bitrate_mbps >= targets['fair']:
        bitrate_score, bitrate_rating = 60, "Fair"
    else:
        bitrate_score, bitrate_rating = 40, "Low"

    # ─── Audio Scoring ───────────────────────────────────────────────────────
    audio_score = 0
    audio_detail_lines = []

    for i, audio in enumerate(audio_streams):
        a_codec = audio.get('codec_name', 'unknown')
        a_codec_long = audio.get('codec_long_name', a_codec)
        a_profile = audio.get('profile', '')
        a_tags = audio.get('tags', {})
        a_lang = a_tags.get('language', a_tags.get('LANGUAGE', '??'))
        a_title = a_tags.get('title', a_tags.get('TITLE', ''))
        a_default = audio.get('disposition', {}).get('default', 0)
        a_forced = audio.get('disposition', {}).get('forced', 0)

        try:
            a_bitrate = int(audio.get('bit_rate', 0)) / 1000
        except (ValueError, TypeError):
            a_bitrate = 0

        a_channels = int(audio.get('channels', 2))
        a_channel_layout = audio.get('channel_layout', '')

        try:
            a_sample_rate = int(audio.get('sample_rate', 48000))
        except (ValueError, TypeError):
            a_sample_rate = 48000

        # Score
        track_score = 50
        if a_codec in ['flac', 'truehd', 'pcm_s16le', 'pcm_s24le', 'pcm_s32le']:
            track_score += 25
        elif a_codec in ['eac3', 'ac3', 'dts']:
            track_score += 20
        elif a_codec in ['aac', 'opus', 'vorbis']:
            track_score += 15
        elif a_codec in ['mp3', 'mp2']:
            track_score += 10

        if a_codec == 'aac':
            if a_bitrate >= 256: track_score += 20
            elif a_bitrate >= 192: track_score += 15
            elif a_bitrate >= 128: track_score += 10
        else:
            if a_bitrate >= 640: track_score += 20
            elif a_bitrate >= 320: track_score += 15
            elif a_bitrate >= 192: track_score += 10

        if a_channels >= 8:
            track_score += 15  # 7.1 / Atmos
            ch_label = a_channel_layout or f"{a_channels}ch (7.1+)"
        elif a_channels >= 6:
            track_score += 10  # 5.1
            ch_label = a_channel_layout or f"{a_channels}ch (5.1)"
        elif a_channels >= 3:
            track_score += 5
            ch_label = a_channel_layout or f"{a_channels}ch"
        else:
            ch_label = a_channel_layout or f"{a_channels}ch (Stereo)" if a_channels == 2 else f"{a_channels}ch (Mono)"

        audio_score = max(audio_score, track_score)

        # Format detail line
        flags = []
        if a_default: flags.append("DEFAULT")
        if a_forced: flags.append("FORCED")
        flags_str = f" [{', '.join(flags)}]" if flags else ""

        bitrate_str = f"{a_bitrate:.0f}kbps" if a_bitrate > 0 else "N/A"
        title_str = f' "{a_title}"' if a_title else ""

        line = (f"  Track {i+1}: [{a_lang.upper()}]{title_str} "
                f"{a_codec.upper()} {bitrate_str} {ch_label} @ {a_sample_rate/1000:.0f}kHz"
                f"{flags_str}")

        # Special codec labels
        if a_codec == 'truehd' and a_profile and 'atmos' in a_profile.lower():
            line += colorize(" ✦ Dolby Atmos", C.MAGENTA)
        elif a_codec == 'eac3' and a_channels >= 8:
            line += colorize(" ✦ Dolby Digital Plus / Atmos", C.MAGENTA)
        elif a_codec == 'truehd':
            line += colorize(" ✦ Dolby TrueHD", C.MAGENTA)
        elif a_codec == 'dts' and a_profile:
            if 'hd ma' in a_profile.lower() or 'hd-ma' in a_profile.lower():
                line += colorize(" ✦ DTS-HD MA (Lossless)", C.MAGENTA)
            elif 'hd hra' in a_profile.lower():
                line += colorize(" ✦ DTS-HD HRA", C.CYAN)

        audio_detail_lines.append(line)

    # ─── Subtitle Streams ────────────────────────────────────────────────────
    subtitle_detail_lines = []
    for i, sub in enumerate(subtitle_streams):
        s_codec = sub.get('codec_name', 'unknown')
        s_tags = sub.get('tags', {})
        s_lang = s_tags.get('language', s_tags.get('LANGUAGE', '??'))
        s_title = s_tags.get('title', s_tags.get('TITLE', ''))
        s_default = sub.get('disposition', {}).get('default', 0)
        s_forced = sub.get('disposition', {}).get('forced', 0)
        s_hearing = sub.get('disposition', {}).get('hearing_impaired', 0)

        flags = []
        if s_default: flags.append("DEFAULT")
        if s_forced: flags.append("FORCED")
        if s_hearing: flags.append("SDH")
        flags_str = f" [{', '.join(flags)}]" if flags else ""
        title_str = f' "{s_title}"' if s_title else ""

        # Codec friendlier name
        codec_map = {
            'subrip': 'SRT', 'srt': 'SRT', 'ass': 'ASS/SSA', 'ssa': 'ASS/SSA',
            'hdmv_pgs_subtitle': 'PGS', 'pgssub': 'PGS',
            'dvd_subtitle': 'VobSub', 'dvdsub': 'VobSub',
            'mov_text': 'TX3G', 'webvtt': 'WebVTT', 'cc_dec': 'CEA-608',
        }
        s_codec_display = codec_map.get(s_codec, s_codec.upper())

        line = f"  Track {i+1}: [{s_lang.upper()}]{title_str} {s_codec_display}{flags_str}"
        subtitle_detail_lines.append(line)

    # ─── Bitrate Variability (packet analysis) ───────────────────────────────
    print(f"\n  {colorize('Analyzing bitrate variability...', C.DIM)}", end='\r')
    packets = get_frame_info(file_path)
    bitrate_stats = analyze_bitrate_variability(packets)
    print(" " * 50, end='\r')  # Clear the line

    # ─── Efficiency Score ────────────────────────────────────────────────────
    efficiency_score = calculate_efficiency_score(video_bitrate, (width, height), codec)

    # ─── Bit Depth Score Bonus ───────────────────────────────────────────────
    depth_score = 0
    if bit_depth >= 12:
        depth_score = 10
    elif bit_depth >= 10:
        depth_score = 5

    # ─── HDR Score Bonus ─────────────────────────────────────────────────────
    hdr_score = 0
    if hdr_type == "Dolby Vision":
        hdr_score = 10
    elif hdr_type in ["HDR10", "HDR10+"]:
        hdr_score = 7
    elif hdr_type == "HLG":
        hdr_score = 5

    # ─── Overall Score ───────────────────────────────────────────────────────
    base_score = (
        res_score * 0.20 +
        bitrate_score * 0.30 +
        efficiency_score * 0.15 +
        audio_score * 0.20 +
        min(100, depth_score + hdr_score) * 0.05  # 5% for color/depth
    )
    # Remaining 10% for interlacing penalty, etc.
    scan_penalty = 0
    if field_order and field_order.lower() not in ['progressive', 'unknown', '']:
        scan_penalty = 10  # Interlaced content penalty

    overall_score = min(100, base_score + (10 - scan_penalty))

    # ═══════════════════════════════════════════════════════════════════════
    #  OUTPUT
    # ═══════════════════════════════════════════════════════════════════════

    # ─── Container ───────────────────────────────────────────────────────────
    print(colorize("\n─── CONTAINER ──────────────────────────────────────────────────", C.CYAN))
    print(f"  Format: {container} ({container_short})")
    print(f"  Duration: {format_duration(duration)}")
    if title:
        print(f"  Title: {title}")
    print(f"  Total Bitrate: {total_bitrate_mbps:.2f} Mbps")
    stream_count = len(info.get('streams', []))
    print(f"  Streams: {stream_count} total ({1} video, {len(audio_streams)} audio, "
          f"{len(subtitle_streams)} subtitle, {len(attachment_streams)} other)")
    if chapters:
        print(f"  Chapters: {len(chapters)}")

    # ─── Video ───────────────────────────────────────────────────────────────
    print(colorize("\n─── VIDEO ──────────────────────────────────────────────────────", C.CYAN))
    print(f"  Codec: {codec.upper()} ({codec_long})")
    print(f"  Profile: {profile}{level_str}")
    print(f"  Resolution: {res_name} ({width}x{height})")
    print(f"  Aspect Ratio: {ar_label}" + (f"  [DAR: {dar}, SAR: {sar}]" if dar and sar and sar != '1:1' else ""))
    print(f"  Pixel Format: {pix_fmt_raw}")
    print(f"  Bit Depth: {bit_depth}-bit  |  Chroma: {chroma}")

    # Scan type
    if field_order and field_order.lower() not in ['progressive', 'unknown', '']:
        print(f"  Scan: {colorize('INTERLACED', C.YELLOW)} ({field_order})")
    else:
        print(f"  Scan: Progressive")

    print(f"  Frame Rate: {fps:.3f} fps" + (f"  (avg: {avg_fps:.3f})" if abs(fps - avg_fps) > 0.01 else ""))
    if nb_frames:
        print(f"  Total Frames: {nb_frames:,}")
    print(f"  Video Bitrate: {video_bitrate_mbps:.2f} Mbps ({bitrate_rating})")

    # HDR / Color
    print(colorize("\n─── COLOR & HDR ────────────────────────────────────────────────", C.CYAN))
    if hdr_type != "SDR":
        print(f"  HDR Format: {colorize(hdr_type, C.MAGENTA)}")
        for detail in hdr_details:
            print(f"    → {detail}")
    else:
        print(f"  HDR Format: {hdr_type}")
    print(f"  Color Space: {color_info['space']}")
    print(f"  Color Primaries: {color_info['primaries']}")
    print(f"  Transfer: {color_info['transfer']}")

    # Encoder
    print(colorize("\n─── ENCODER ────────────────────────────────────────────────────", C.CYAN))
    print(f"  Detected: {encoder_name}" + (f"  ({encoder_details})" if encoder_details else ""))
    for tag in encoder_raw_tags:
        print(f"  {colorize(tag, C.DIM)}")

    # Bitrate variability
    if bitrate_stats:
        print(colorize("\n─── BITRATE ANALYSIS ───────────────────────────────────────────", C.CYAN))
        print(f"  Rate Control: {bitrate_stats['mode']}")
        print(f"  Avg Packet Size: {bitrate_stats['avg_size']/1024:.1f} KB")
        print(f"  Min/Max Packet: {bitrate_stats['min_size']/1024:.1f} KB / {bitrate_stats['max_size']/1024:.1f} KB")
        print(f"  Peak-to-Avg Ratio: {bitrate_stats['max_to_avg_ratio']:.1f}x")
        print(f"  Variability (CV): {bitrate_stats['cv']:.1f}%")
        if bitrate_stats['keyframe_interval']:
            kf_sec = bitrate_stats['keyframe_interval'] / fps if fps > 0 else 0
            print(f"  Keyframe Interval: ~{bitrate_stats['keyframe_interval']:.0f} frames"
                  + (f" (~{kf_sec:.1f}s)" if kf_sec > 0 else ""))
        pkt_count = bitrate_stats['packet_count']
        print(f"  {colorize(f'(sampled {pkt_count:,} packets from first 60s)', C.DIM)}")

    # ─── Audio ───────────────────────────────────────────────────────────────
    print(colorize("\n─── AUDIO ──────────────────────────────────────────────────────", C.CYAN))
    if audio_detail_lines:
        for line in audio_detail_lines:
            print(line)
    else:
        print(f"  {colorize('No audio streams found', C.YELLOW)}")

    # ─── Subtitles ───────────────────────────────────────────────────────────
    print(colorize("\n─── SUBTITLES ──────────────────────────────────────────────────", C.CYAN))
    if subtitle_detail_lines:
        for line in subtitle_detail_lines:
            print(line)
    else:
        print(f"  {colorize('No subtitle streams found', C.DIM)}")

    # ─── Chapters ────────────────────────────────────────────────────────────
    if chapters:
        print(colorize("\n─── CHAPTERS ───────────────────────────────────────────────────", C.CYAN))
        for ch in chapters[:20]:  # Limit display to 20
            ch_start = float(ch.get('start_time', 0))
            ch_title = ch.get('tags', {}).get('title', f'Chapter {ch.get("id", "?")}')
            print(f"  [{format_duration(ch_start)}] {ch_title}")
        if len(chapters) > 20:
            print(f"  ... and {len(chapters) - 20} more chapters")

    # ═══════════════════════════════════════════════════════════════════════
    #  SCORES
    # ═══════════════════════════════════════════════════════════════════════
    print(colorize("\n═══ QUALITY SCORES ═════════════════════════════════════════════", C.BOLD))
    print(f"  Resolution:    {score_bar(res_score)}")
    print(f"  Bitrate:       {score_bar(bitrate_score)}")
    print(f"  Efficiency:    {score_bar(efficiency_score)}")
    print(f"  Audio:         {score_bar(audio_score)}")

    if hdr_type != "SDR" or bit_depth > 8:
        color_depth_combined = min(100, 50 + depth_score * 3 + hdr_score * 3)
        print(f"  Color/Depth:   {score_bar(color_depth_combined)}")

    print()
    overall_int = int(round(overall_score))
    if overall_int >= 90:
        rating = "EXCELLENT"
        rating_color = C.GREEN
        desc = "Premium quality encode"
    elif overall_int >= 80:
        rating = "VERY GOOD"
        rating_color = C.GREEN
        desc = "High quality encode"
    elif overall_int >= 70:
        rating = "GOOD"
        rating_color = C.YELLOW
        desc = "Solid quality encode"
    elif overall_int >= 60:
        rating = "FAIR"
        rating_color = C.YELLOW
        desc = "Acceptable quality"
    else:
        rating = "POOR"
        rating_color = C.RED
        desc = "Below recommended quality"

    print(f"  {colorize('OVERALL:', C.BOLD)} {score_bar(overall_int)}  "
          f"{colorize(rating, rating_color)} - {desc}")

    # ─── Efficiency ──────────────────────────────────────────────────────────
    size_per_hour = file_size_gb / (duration / 3600) if duration > 0 else 0
    print(colorize("\n─── STORAGE EFFICIENCY ─────────────────────────────────────────", C.CYAN))
    print(f"  Size per Hour: {size_per_hour:.2f} GB/hr")

    if codec_lower == 'h264':
        if size_per_hour < 3: eff = colorize("Excellent for H.264", C.GREEN)
        elif size_per_hour < 4: eff = colorize("Good for H.264", C.GREEN)
        elif size_per_hour < 6: eff = colorize("Acceptable for H.264", C.YELLOW)
        else: eff = colorize("Large - consider re-encoding to HEVC/AV1", C.RED)
    elif codec_lower in ['h265', 'hevc']:
        if size_per_hour < 1.5: eff = colorize("Excellent HEVC compression", C.GREEN)
        elif size_per_hour < 2.5: eff = colorize("Good HEVC compression", C.GREEN)
        elif size_per_hour < 4: eff = colorize("Acceptable HEVC compression", C.YELLOW)
        else: eff = colorize("Could use better HEVC settings", C.RED)
    elif codec_lower == 'av1':
        if size_per_hour < 1: eff = colorize("Excellent AV1 compression", C.GREEN)
        elif size_per_hour < 2: eff = colorize("Good AV1 compression", C.GREEN)
        else: eff = colorize("Could use better AV1 settings", C.YELLOW)
    else:
        eff = f"Consider re-encoding to HEVC or AV1"
    print(f"  → {eff}")

    # Plex compatibility note
    print(colorize("\n─── COMPATIBILITY ──────────────────────────────────────────────", C.CYAN))
    issues = []
    if codec_lower == 'av1':
        issues.append("AV1 - limited hardware decode support on older devices")
    if bit_depth > 8 and codec_lower == 'h264':
        issues.append("H.264 10-bit - many devices can't hardware decode this")
    if hdr_type != "SDR":
        issues.append(f"{hdr_type} - requires HDR-capable display for proper playback")
    if field_order and field_order.lower() not in ['progressive', 'unknown', '']:
        issues.append("Interlaced - will require deinterlacing on most players")

    for sub in subtitle_streams:
        s_codec = sub.get('codec_name', '')
        if s_codec in ['hdmv_pgs_subtitle', 'pgssub', 'dvd_subtitle', 'dvdsub']:
            issues.append(f"Image-based subtitles ({s_codec}) - cannot be direct-played on some Plex clients, may trigger transcode")
            break

    if container_short and 'avi' in container_short.lower():
        issues.append("AVI container - limited metadata/subtitle support")

    if not issues:
        print(f"  {colorize('No compatibility concerns detected', C.GREEN)}")
    else:
        for issue in issues:
            print(f"  {colorize('⚠', C.YELLOW)} {issue}")

    print()

def main():
    if len(sys.argv) != 2:
        print("Video Quality Scorer v2.0")
        print("Usage: vqscore <video_file>")
        sys.exit(1)

    file_path = sys.argv[1]

    if not os.path.exists(file_path):
        print(f"Error: File not found: {file_path}")
        sys.exit(1)

    # Enable ANSI colors on Windows
    if sys.platform == 'win32':
        os.system('')  # Enables ANSI escape processing on Windows 10+

    analyze_video_quality(file_path)

if __name__ == "__main__":
    main()