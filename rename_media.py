#!/usr/bin/env python3
"""
Normalize movie and TV show episode file names into Radarr/Sonarr-friendly formats:

Movies: 'The.Sixth.Sense.1999.1080p.BluRay.DDP5.1.x265.10bit-GalaxyRG265.mp4'
     becomes: 'The Sixth Sense (1999) BluRay 1080p.mp4'

TV Shows: 'Only.Murders.in.the.Building.S04E01.Once.Upon.a.Time.in.the.West.1080p.DSNP.WEB-DL.DDP5.1.H.264-NTb.mp4'
       becomes: 'Only Murders in the Building - S04E01 - Once Upon a Time in the West DSNP WEB-DL 1080p.mp4'
"""

import re
import os
from pathlib import Path
from typing import Optional, Dict, Any, Tuple

VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.mov', '.m4v', '.wmv', '.flv', '.webm'}

# Patterns to match
YEAR_REGEX = r'(?<!\d)(19\d{2}|20\d{2}|210\d)(?!\d)'
RESOLUTION_REGEX = r'(480p|720p|1080p|2160p|4K|8K)'
TV_EPISODE_REGEX = r'[Ss](\d{1,2})[Ee](\d{1,3})'
TV_EPISODE_ALT_REGEX = r'(\d{1,2})x(\d{1,3})'  # Alternative format like 1x01

# Source patterns - separated into streaming services and formats
STREAMING_SERVICES = {
    'HMAX', 'AMZN', 'NF', 'HULU', 'DSNP', 'ATVP', 'PCOK', 'PMTP', 'HBO', 'MAX',
    'DSNP', 'STAN', 'CRAV', 'NOW', 'PARAMOUNT+', 'PEACOCK', 'APPLE', 'DISNEY'
}

SOURCE_FORMATS = {
    'WEB-DL': [r'WEB[-\. ]?DL', 'WEBDL'],
    'WEBRip': [r'WEB[-\. ]?Rip', 'WEBRIP'],
    'BluRay': ['BluRay', 'Blu-Ray', 'BLURAY', 'BDRip', 'BDRIP'],
    'HDRip': ['HDRip', 'HDRIP'],
    'DVDRip': ['DVDRip', 'DVDRIP'],
    'HDCAM': ['HDCAM'],
    'HDTS': ['HDTS'],
    'CAMRip': ['CAMRip', 'CAMRIP'],
    'SCREENER': ['SCREENER']
}

def clean_title(raw_parts):
    """Cleans and joins title parts with spaces."""
    return ' '.join(raw_parts).replace('.', ' ').replace('_', ' ').strip()

def normalize_source(source: str, is_streaming_service: bool = False) -> str:
    """Normalizes source format (removes dots/dashes)."""
    source = source.upper()
    
    # Check if it's a streaming service
    if source in STREAMING_SERVICES or is_streaming_service:
        return source
    
    # Otherwise normalize format names
    source = re.sub(r'[-\.]', '', source)
    
    # Check against known formats
    for normalized, patterns in SOURCE_FORMATS.items():
        for pattern in patterns:
            if re.fullmatch(pattern.replace(r'[-\. ]?', ''), source, re.IGNORECASE):
                return normalized
    
    return source

def extract_source_and_service(parts: list) -> Tuple[Optional[str], Optional[str]]:
    """Extract both streaming service and source format from parts."""
    service = None
    source_format = None
    
    for part in parts:
        part_upper = part.upper()
        
        # Check if it's a streaming service
        if part_upper in STREAMING_SERVICES and not service:
            service = part_upper
        
        # Check if it's a source format
        if not source_format:
            for format_name, patterns in SOURCE_FORMATS.items():
                for pattern in patterns:
                    if re.fullmatch(pattern, part, re.IGNORECASE):
                        source_format = format_name
                        break
                if source_format:
                    break
    
    return service, source_format

def extract_tv_info(filename: str) -> Optional[str]:
    """Normalize TV show episodes for Sonarr format"""
    name, ext = os.path.splitext(filename)
    if ext.lower() not in VIDEO_EXTENSIONS:
        return None
    
    # Check if it's a TV show
    episode_match = re.search(TV_EPISODE_REGEX, name, re.IGNORECASE)
    if not episode_match:
        # Try alternative format
        episode_match = re.search(TV_EPISODE_ALT_REGEX, name)
        if not episode_match:
            return None
    
    season = int(episode_match.group(1))
    episode = int(episode_match.group(2))
    episode_code = f"S{season:02d}E{episode:02d}"
    
    # Split the filename into parts
    parts = re.split(r'[.\s_\-()\[\]]+', name)
    
    # Find the episode code position
    episode_index = -1
    for i, part in enumerate(parts):
        if re.match(TV_EPISODE_REGEX, part, re.IGNORECASE) or re.match(TV_EPISODE_ALT_REGEX, part):
            episode_index = i
            break
    
    if episode_index == -1:
        return None
    
    # Break up text string for parts
    series_parts = parts[:episode_index]
    remaining_parts = parts[episode_index + 1:]
    
    # Find resolution, service, and source
    resolution = None
    service, source_format = extract_source_and_service(remaining_parts)
    episode_title_parts = []
    
    # First pass - identify resolution
    for part in remaining_parts:
        if not resolution and re.fullmatch(RESOLUTION_REGEX, part, re.IGNORECASE):
            resolution = part.lower()
    
    # Second pass - build episode title (everything before technical info)
    found_technical_info = False
    for part in remaining_parts:
        part_upper = part.upper()
        
        # Check if this part is technical info
        is_resolution = re.fullmatch(RESOLUTION_REGEX, part, re.IGNORECASE)
        is_service = part_upper in STREAMING_SERVICES
        is_source = any(re.search(pattern, part, re.IGNORECASE) 
                       for patterns in SOURCE_FORMATS.values() 
                       for pattern in patterns)
        is_codec = re.search(r'(x264|x265|h264|h265|HEVC|AVC)', part, re.IGNORECASE)
        is_audio = re.search(r'(DDP|DD\+|AC3|DTS|AAC|FLAC)', part, re.IGNORECASE)
        is_group = part.startswith('-') or (re.match(r'^[A-Z0-9]+$', part) and len(part) > 2)
        
        if is_resolution or is_service or is_source or is_codec or is_audio or is_group:
            found_technical_info = True
        
        if not found_technical_info and part and not is_resolution and not is_service and not is_source:
            episode_title_parts.append(part)
    
    # Build the final filename
    series_title = clean_title(series_parts)
    episode_title = clean_title(episode_title_parts) if episode_title_parts else ""
    
    # Default values
    if not resolution:
        resolution = "UNKNOWN"
    
    # Build source string
    source_string = ""
    if service and source_format:
        source_string = f"{service} {source_format}"
    elif service:
        source_string = f"{service} WEB-DL"  # Default to WEB-DL for streaming services
    elif source_format:
        source_string = source_format
    else:
        source_string = "WEB-DL"  # Default
    
    if episode_title:
        return f"{series_title} - {episode_code} - {episode_title} {source_string} {resolution}{ext}"
    else:
        return f"{series_title} - {episode_code} - {source_string} {resolution}{ext}"

def extract_movie_info(filename: str) -> Optional[str]:
    """Extracts movie information and formats according to Radarr standards."""
    name, ext = os.path.splitext(filename)
    if ext.lower() not in VIDEO_EXTENSIONS:
        return None

    parts = re.split(r'[.\s_\-()\[\]]+', name)
    year = None
    resolution = None

    # Identify year
    for i, part in enumerate(parts):
        if re.fullmatch(YEAR_REGEX, part):
            year = part
            title_parts = parts[:i]
            remaining = parts[i+1:]
            break
    else:
        return None  # skip if no year found

    # Find resolution
    for part in remaining:
        if re.fullmatch(RESOLUTION_REGEX, part, flags=re.IGNORECASE):
            resolution = part.lower()
            break

    # Find service and source format
    service, source_format = extract_source_and_service(remaining)

    if not resolution:
        resolution = "UNKNOWN"

    # Build source string
    source_string = ""
    if service and source_format:
        source_string = f"{service} {source_format}"
    elif service:
        source_string = f"{service} WEB-DL"  # Default to WEB-DL for streaming services
    elif source_format:
        source_string = source_format
    else:
        source_string = "WEB-DL"  # Default

    title = clean_title(title_parts)
    edition_tag = " {edition-BluRay}" if source_format == "BluRay" else ""
    return f"{title} ({year}) {source_string} {resolution}{edition_tag}{ext}"

def normalize_media_filenames(directory: Path, dry_run: bool = False):
    """Normalizes both movie and TV show filenames in the given directory."""
    movies_renamed = 0
    tv_renamed = 0
    skipped = 0
    
    for file in directory.iterdir():
        if file.is_file() and file.suffix.lower() in VIDEO_EXTENSIONS:
            # Try TV show format first
            new_name = extract_tv_info(file.name)
            media_type = "TV"
            
            # If not a TV show, try movie format
            if not new_name:
                new_name = extract_movie_info(file.name)
                media_type = "Movie"
            
            if new_name and new_name != file.name:
                new_path = file.parent / new_name
                
                if new_path.exists():
                    print(f"❌ {new_path.name} already exists. Skipping.")
                    skipped += 1
                    continue
                
                print(f"✅ [{media_type}] Renaming:")
                print(f"   {file.name}")
                print(f"→  {new_name}")
                
                if not dry_run:
                    file.rename(new_path)
                
                if media_type == "TV":
                    tv_renamed += 1
                else:
                    movies_renamed += 1
    
    return movies_renamed, tv_renamed, skipped

def main():
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Normalize movie and TV show filenames for Radarr/Sonarr"
    )
    parser.add_argument(
        "path", 
        nargs="?", 
        default=".", 
        help="Directory path to process (default: current directory)"
    )
    parser.add_argument(
        "--dry-run", 
        action="store_true", 
        help="Show what would be renamed without actually renaming"
    )
    
    args = parser.parse_args()
    directory = Path(args.path).resolve()
    
    if not directory.is_dir():
        print(f"❌ Error: {directory} is not a valid directory")
        return
    
    print(f"\n📁 Normalizing filenames in: {directory}")
    if args.dry_run:
        print("📸 DRY RUN MODE - No files will be renamed\n")
    else:
        print()
    
    movies, tv, skipped = normalize_media_filenames(directory, args.dry_run)
    
    print(f"\nSummary:")
    print(f"   🎬  Renamed Movies: {movies}")
    print(f"   📺 Renamed Episodes: {tv}")
    if skipped > 0:
        print(f"   ⏭️  Files skipped: {skipped}")
    
    if args.dry_run:
        print("\nRun without --dry-run to actually rename files")
    
    print("\nSuccess.\n")

if __name__ == "__main__":
    main()