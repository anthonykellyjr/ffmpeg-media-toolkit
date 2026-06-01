# ffmpeg-media-toolkit

A handful of command-line tools I use to keep my video library in shape for Plex
(also works with Jellyfin and Emby). Each one wraps `ffmpeg`/`ffprobe` and does a
single job.

They're all plain standard-library Python, so there's nothing to `pip install`.
You just need `ffmpeg` and `ffprobe` on your `PATH`.

## What's inside

| Tool | What it does |
|------|--------------|
| [`remux.py`](#remuxpy) | Convert MKV to MP4 for streaming. Picks the best audio, adds a stereo + surround pair, and deals with subtitles. |
| [`rename_media.py`](#rename_mediapy) | Turn scene-release filenames into clean Radarr/Sonarr/Plex names. No ffmpeg needed. |
| [`vqscore.py`](#vqscorepy) | Print a quality report for a video (HDR, bit depth, chroma, bitrate, codecs) plus a 0-100 score. |
| [`remove_non_english_audio.py`](#remove_non_english_audiopy) | Drop non-English audio tracks from a folder of files without re-encoding. |
| [`vmaf_compare.py`](#vmaf_comparepy) | Check how close an encode is to its source using Netflix's VMAF metric. |

## Requirements

- Python 3.8+
- FFmpeg, with `ffmpeg` and `ffprobe` on your `PATH`
  - `vmaf_compare.py` needs an FFmpeg build compiled with libvmaf
  - GPU mode in `remux.py` wants an NVIDIA GPU with NVENC. If there isn't one, it
    falls back to CPU (`libx264`) on its own.

To check your FFmpeg:

```bash
ffmpeg -version
ffmpeg -filters | grep vmaf     # libvmaf should show up for vmaf_compare.py
```

---

## remux.py

Converts MKV (or other) sources into MP4s that Plex can stream without
transcoding. It reads the source with `ffprobe` first and decides what to do
from there:

- **Video:** copies H.264/HEVC/AV1 as-is when it can. Otherwise re-encodes with
  NVENC (NVIDIA) or `libx264`.
- **Audio:** scores the English tracks (surround preferred, commentary demoted),
  then outputs a stereo AAC default track plus an optional AC3 5.1/2.0 track for
  receivers.
- **Subtitles:** finds forced / "signs & songs" subs and embeds or burns them,
  or keeps all English subs as soft `mov_text` tracks.
- **Output:** MP4 with `+faststart` so it starts playing right away.

```bash
# Default: copy H.264 as-is, NVENC-encode anything else
python remux.py "Movie.2024.1080p.BluRay.x264.DTS-FGT.mkv"

# Force a GPU encode at higher quality (lower CQ = better)
python remux.py --mode nvenc --nvenc-cq 18 "Movie.mkv"

# Force a CPU encode (libx264)
python remux.py --mode encode "Movie.mkv"

# Remux only, no re-encoding
python remux.py --mode copy "Movie.mkv"

# Keep all English subtitles as soft tracks
python remux.py --subs eng "Movie.mkv"

# Burn English subtitles into the picture
python remux.py --subs eng --burn-subs "Movie.mkv"

# Multiple files at once
python remux.py *.mkv
```

Output goes to `~/Videos/Encoded_Movies` by default. Override it with
`-o/--output-dir`. Run `python remux.py --help` for the rest of the options
(`--no-ac3`, `--keep-commentary`, `--crf`, `--preset`, `--aac-bitrate`, and so
on).

---

## rename_media.py

Cleans up scene-release clutter into names Plex/Radarr/Sonarr will parse. It's
pure Python with no ffmpeg, so it's quick and it never touches the file
contents, only the names.

```text
The.Sixth.Sense.1999.1080p.BluRay.DDP5.1.x265-GalaxyRG.mp4
  ->  The Sixth Sense (1999) BluRay 1080p {edition-BluRay}.mp4

Only.Murders.in.the.Building.S04E01.Once.Upon.a.Time.1080p.DSNP.WEB-DL.mp4
  ->  Only Murders in the Building - S04E01 - Once Upon a Time DSNP WEB-DL 1080p.mp4
```

```bash
# Preview every change without renaming anything (do this first)
python rename_media.py /path/to/folder --dry-run

# Actually rename
python rename_media.py /path/to/folder

# Defaults to the current directory
python rename_media.py --dry-run
```

It works out movies vs. TV episodes, pulls year/resolution/source/streaming
service, and skips anything it can't confidently parse. It won't overwrite a
name that already exists.

---

## vqscore.py

Point it at a file and it prints a colorized breakdown of the video plus an
overall 0-100 score. I use it to triage a library or sanity-check an encode.

It reports:

- Container, duration, total bitrate, chapter count
- Codec, profile/level, resolution, aspect ratio, frame rate
- Bit depth and chroma subsampling, scan type (flags interlacing)
- HDR detection (HDR10, HDR10+, Dolby Vision, HLG) with mastering metadata
- Audio details: channel layout, bitrate, and lossless/object formats like
  Dolby Atmos, Dolby TrueHD, DTS-HD MA
- Subtitle tracks with SDH/forced flags and readable codec names
- Bitrate variability from packet-level sampling (CBR vs. VBR, peak-to-avg)
- Storage efficiency (GB/hour vs. codec norms) and playback warnings, e.g.
  10-bit H.264 or image-based subs that make Plex transcode

```bash
python vqscore.py "Movie (2024) 2160p.mkv"
```

---

## remove_non_english_audio.py

Removes non-English audio tracks from every video in a folder and keeps the
English track (plus all video and subtitle streams). It uses stream copy, so
it's fast and lossless.

```bash
# See what would change
python remove_non_english_audio.py /path/to/folder --dry-run

# Process in place (originals are backed up by default)
python remove_non_english_audio.py /path/to/folder

# Write to a separate output folder instead of replacing originals
python remove_non_english_audio.py /path/to/folder -o /path/to/output

# Replace originals without keeping a backup
python remove_non_english_audio.py /path/to/folder --no-backup

# Limit which extensions get processed
python remove_non_english_audio.py /path/to/folder --extensions mkv mp4
```

Files with a single audio track are skipped.

---

## vmaf_compare.py

Compares an encode against its source using Netflix's
[VMAF](https://github.com/Netflix/vmaf) metric. Scoring a whole movie is slow,
so instead it samples a few segments (beginning/middle/end for long videos, a
single middle slice for short ones), averages them, and reads the result back
alongside the file-size saving.

```bash
python vmaf_compare.py original.mkv encoded.mp4

# Pin a specific VMAF model
python vmaf_compare.py original.mkv encoded.mp4 --model path/to/vmaf_v0.6.1.json
```

Model lookup order: the `--model` flag, then the `VMAF_MODEL` environment
variable, then a model file sitting next to the script (or in a `model/` or
`vmaf/` subfolder), then FFmpeg's built-in default. Both inputs should be the
same resolution for the score to mean anything.

---

## License

[MIT](LICENSE)
