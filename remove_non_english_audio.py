#!/usr/bin/env python3
"""
Script to remove non-English audio tracks from MP4 files in a directory.
Requires ffmpeg to be installed and in PATH.
"""

import os
import subprocess
import json
import shutil
from pathlib import Path
import argparse
import sys

def get_media_info(file_path):
    """Get detailed media information using ffprobe."""
    cmd = [
        'ffprobe',
        '-v', 'quiet',
        '-print_format', 'json',
        '-show_streams',
        '-show_format',
        file_path
    ]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
        print(f"Error analyzing {file_path}: {e}")
        return None
    except json.JSONDecodeError as e:
        print(f"Error parsing ffprobe output for {file_path}: {e}")
        return None

def has_multiple_audio_tracks(media_info):
    """Check if the file has multiple audio tracks."""
    if not media_info or 'streams' not in media_info:
        return False
    
    audio_tracks = [s for s in media_info['streams'] if s.get('codec_type') == 'audio']
    return len(audio_tracks) > 1

def get_english_audio_index(media_info):
    """Find the index of the English audio track."""
    if not media_info or 'streams' not in media_info:
        return None
    
    for stream in media_info['streams']:
        if stream.get('codec_type') == 'audio':
            # Check for language tag
            tags = stream.get('tags', {})
            language = tags.get('language', '').lower()
            
            # Also check title tag which might contain language info
            title = tags.get('title', '').lower()
            
            if language in ['eng', 'en', 'english'] or 'english' in title:
                return stream['index']
    
    return None

def process_video_file(file_path, output_dir=None, backup=True):
    """Process a single video file to remove non-English audio tracks."""
    print(f"\nProcessing: {file_path}")
    print("=" * 50)
    
    # Get media info
    media_info = get_media_info(file_path)
    if not media_info:
        print(f"Failed to analyze {file_path}")
        return False
    
    # Check if we need to process this file
    if not has_multiple_audio_tracks(media_info):
        print("File has only one audio track. Skipping.")
        return True
    
    # Find English audio track
    eng_audio_index = get_english_audio_index(media_info)
    if eng_audio_index is None:
        print("WARNING: Could not identify English audio track!")
        print("Audio tracks found:")
        for stream in media_info['streams']:
            if stream.get('codec_type') == 'audio':
                tags = stream.get('tags', {})
                print(f"  - Index {stream['index']}: {tags.get('language', 'unknown')} "
                      f"({tags.get('title', 'no title')})")
        return False
    
    print(f"English audio track found at index: {eng_audio_index}")
    
    # Prepare output path
    file_path = Path(file_path)
    if output_dir:
        output_path = Path(output_dir) / file_path.name
        output_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        # Create temp file in same directory
        output_path = file_path.parent / f"temp_{file_path.name}"
    
    # Build ffmpeg command
    cmd = [
        'ffmpeg',
        '-i', str(file_path),
        '-map', '0:v',  # Copy all video streams
        '-map', f'0:{eng_audio_index}',  # Copy only English audio
        '-map', '0:s?',  # Copy all subtitle streams (if any)
        '-c', 'copy',  # Copy all codecs (no re-encoding)
        '-y',  # Overwrite output
        str(output_path)
    ]
    
    print("Executing ffmpeg...")
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        print("Successfully processed!")
        
        # If we're replacing the original file
        if not output_dir:
            if backup:
                backup_path = file_path.parent / f"{file_path.stem}_backup{file_path.suffix}"
                shutil.move(str(file_path), str(backup_path))
                print(f"Original backed up to: {backup_path}")
            else:
                os.remove(str(file_path))
            
            shutil.move(str(output_path), str(file_path))
            print(f"Replaced original file: {file_path}")
        
        return True
        
    except subprocess.CalledProcessError as e:
        print(f"FFmpeg error: {e}")
        if e.stderr:
            print(f"Error output: {e.stderr}")
        
        # Clean up temp file if it exists
        if output_path.exists() and not output_dir:
            os.remove(str(output_path))
        
        return False

def main():
    parser = argparse.ArgumentParser(description='Remove non-English audio tracks from MP4 files.')
    parser.add_argument('directory', help='Directory containing video files')
    parser.add_argument('--output', '-o', help='Output directory (optional, default: replace original)')
    parser.add_argument('--no-backup', action='store_true', help='Don\'t create backup of original files')
    parser.add_argument('--extensions', nargs='+', default=['mp4', 'mkv'], 
                        help='File extensions to process (default: mp4 mkv)')
    parser.add_argument('--dry-run', action='store_true', help='Show what would be done without doing it')
    
    args = parser.parse_args()
    
    # Check if ffmpeg is available
    try:
        subprocess.run(['ffmpeg', '-version'], capture_output=True, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        print("Error: ffmpeg not found. Please install ffmpeg and ensure it's in your PATH.")
        sys.exit(1)
    
    # Get all video files
    directory = Path(args.directory)
    if not directory.exists():
        print(f"Error: Directory '{directory}' does not exist.")
        sys.exit(1)
    
    video_files = []
    for ext in args.extensions:
        video_files.extend(directory.glob(f'**/*.{ext}'))
    
    if not video_files:
        print(f"No video files found with extensions: {', '.join(args.extensions)}")
        sys.exit(0)
    
    print(f"Found {len(video_files)} video file(s)")
    
    if args.dry_run:
        print("\nDRY RUN MODE - No files will be modified")
        print("\nFiles that would be processed:")
        for file in video_files:
            media_info = get_media_info(str(file))
            if media_info and has_multiple_audio_tracks(media_info):
                print(f"  - {file}")
        sys.exit(0)
    
    # Process each file
    success_count = 0
    skip_count = 0
    error_count = 0
    
    for file in video_files:
        result = process_video_file(
            str(file), 
            output_dir=args.output,
            backup=not args.no_backup
        )
        
        if result:
            media_info = get_media_info(str(file))
            if media_info and has_multiple_audio_tracks(media_info):
                success_count += 1
            else:
                skip_count += 1
        else:
            error_count += 1
    
    print("\n" + "=" * 50)
    print("Processing complete!")
    print(f"  - Successfully processed: {success_count}")
    print(f"  - Skipped (single audio): {skip_count}")
    print(f"  - Errors: {error_count}")

if __name__ == "__main__":
    main()