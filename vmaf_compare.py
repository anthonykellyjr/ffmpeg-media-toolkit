import os
import subprocess
import sys
import tempfile
import json
import glob
import argparse

# Optional override: set VMAF_MODEL to the path of a model .json file.
MODEL_ENV_VAR = "VMAF_MODEL"

def find_vmaf_model(explicit_path=None):
    """Locate a VMAF model JSON file.

    Search order:
      1. --model argument (explicit_path)
      2. $VMAF_MODEL environment variable
      3. a model file sitting next to this script (or in a model/ or vmaf/ subfolder)
      4. any *.json inside a sibling model/ or vmaf/ folder

    Returns None when nothing is found, which lets recent builds of FFmpeg
    fall back to libvmaf's built-in default model.
    """
    here = os.path.dirname(os.path.abspath(__file__))

    candidates = []
    if explicit_path:
        candidates.append(explicit_path)
    if os.environ.get(MODEL_ENV_VAR):
        candidates.append(os.environ[MODEL_ENV_VAR])
    candidates += [
        os.path.join(here, "vmaf_v0.6.1.json"),
        os.path.join(here, "model", "vmaf_v0.6.1.json"),
        os.path.join(here, "vmaf", "vmaf_v0.6.1.json"),
    ]

    for path in candidates:
        if path and os.path.exists(path):
            return path

    # Fall back to any *.json in a sibling model/ or vmaf/ folder
    for folder in ("model", "vmaf"):
        directory = os.path.join(here, folder)
        if os.path.isdir(directory):
            json_files = glob.glob(os.path.join(directory, "*.json"))
            if json_files:
                return json_files[0]

    return None

def escape_windows_path(path):
    """Escape Windows paths for FFmpeg filters."""
    # Replace backslashes with forward slashes
    path = path.replace('\\', '/')
    # Escape colons except for drive letters
    if len(path) > 2 and path[1] == ':':
        path = path[0:2] + path[2:].replace(':', '\\:')
    return path

def extract_segment(input_file, output_file, start_time, duration):
    """Extract a segment from a video file using ffmpeg."""
    cmd = [
        'ffmpeg',
        '-ss', str(start_time),
        '-i', input_file,
        '-t', str(duration),
        '-c', 'copy',
        '-y',
        '-loglevel', 'error',
        output_file
    ]
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    if result.returncode != 0:
        print(f"Error: {result.stderr}")
        return False
    return True

def get_video_duration(file_path):
    """Get video duration in seconds."""
    cmd = [
        'ffprobe',
        '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1',
        file_path
    ]
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except:
        return None

def calculate_vmaf(reference_file, distorted_file, model_path):
    """Calculate VMAF score between reference and distorted video."""
    
    # Create a temporary JSON file for VMAF output
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as tmp:
        output_json = tmp.name
    
    # Escape paths for FFmpeg on Windows
    if model_path:
        model_path_escaped = escape_windows_path(model_path)
        output_json_escaped = escape_windows_path(output_json)
        vmaf_filter = f"libvmaf=model_path={model_path_escaped}:log_path={output_json_escaped}:log_fmt=json:n_threads=4"
    else:
        # Try without model path
        output_json_escaped = escape_windows_path(output_json)
        vmaf_filter = f"libvmaf=log_path={output_json_escaped}:log_fmt=json:n_threads=4"
    
    # Run ffmpeg with VMAF filter
    cmd = [
        'ffmpeg',
        '-i', distorted_file,
        '-i', reference_file,
        '-lavfi', vmaf_filter,
        '-f', 'null',
        '-'
    ]
    
    print("Calculating VMAF score...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    if result.returncode != 0:
        # Show the actual error
        error_lines = result.stderr.split('\n')
        for line in error_lines:
            if 'error' in line.lower() or 'invalid' in line.lower():
                print(f"FFmpeg error: {line}")
        
        print(f"Trying alternative syntax...")
        # Try simpler syntax
        cmd = [
            'ffmpeg',
            '-i', distorted_file,
            '-i', reference_file,
            '-filter_complex', f"[0:v][1:v]{vmaf_filter}",
            '-f', 'null',
            '-'
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode != 0:
            # Show specific error
            error_lines = result.stderr.split('\n')
            for line in error_lines:
                if 'error' in line.lower() or 'invalid' in line.lower():
                    print(f"Error: {line}")
            os.unlink(output_json)
            return None
    
    # Read the VMAF score from the JSON output
    try:
        with open(output_json, 'r') as f:
            vmaf_data = json.load(f)
            vmaf_score = vmaf_data['pooled_metrics']['vmaf']['mean']
        
        # Clean up temporary file
        os.unlink(output_json)
        
        return vmaf_score
    except Exception as e:
        print(f"Error reading VMAF output: {e}")
        if os.path.exists(output_json):
            os.unlink(output_json)
        return None

def main():
    parser = argparse.ArgumentParser(
        description="Compare two videos with VMAF by sampling representative segments.",
        epilog="Example: vmaf_compare original.mkv encoded.mp4",
    )
    parser.add_argument("original_file", help="Reference (original/source) video")
    parser.add_argument("encoded_file", help="Distorted (encoded) video to score")
    parser.add_argument(
        "--model", "-m", dest="model",
        help="Path to a VMAF model .json file. Defaults to one found next to this "
             "script, the VMAF_MODEL env var, or FFmpeg's built-in model.",
    )
    args = parser.parse_args()

    original_file = args.original_file
    output_file = args.encoded_file

    # Verify input files exist
    if not os.path.exists(original_file):
        print(f"Error: Original file '{original_file}' not found")
        sys.exit(1)

    if not os.path.exists(output_file):
        print(f"Error: Encoded file '{output_file}' not found")
        sys.exit(1)

    # Find VMAF model
    model_path = find_vmaf_model(args.model)

    if model_path:
        print(f"Found VMAF model: {model_path}")
    else:
        print("No local VMAF model found - using FFmpeg's built-in libvmaf model.")
        print("To pin a specific model, pass --model PATH or set the VMAF_MODEL env var.")
    
    # Get video duration
    duration = get_video_duration(original_file)
    if not duration:
        print("Error: Could not determine video duration")
        sys.exit(1)
    
    print(f"Video duration: {int(duration/60)} minutes {int(duration%60)} seconds")
    
    # Calculate segment positions (3 segments: 10%, 50%, 90% of video)
    segments = []
    
    # For short videos (< 10 minutes), use different strategy
    if duration < 600:
        # Single segment at middle
        segments = [
            {"name": "Middle segment", "start": duration * 0.4, "duration": min(30, duration * 0.2)}
        ]
    else:
        # Three segments for longer videos
        segments = [
            {"name": "Beginning (10%)", "start": duration * 0.1, "duration": 30},
            {"name": "Middle (50%)", "start": duration * 0.5, "duration": 30},
            {"name": "End (90%)", "start": duration * 0.9 - 30, "duration": 30}
        ]
    
    # Create temporary directory for segments
    print("\nExtracting segments for comparison...")
    
    with tempfile.TemporaryDirectory() as temp_dir:
        results = []
        
        for i, segment in enumerate(segments):
            print(f"\n--- {segment['name']} ---")
            
            # Extract segments from both files
            original_segment = os.path.join(temp_dir, f"original_seg{i}.mp4")
            output_segment = os.path.join(temp_dir, f"output_seg{i}.mp4")
            
            # Extract original segment
            print(f"Extracting from original at {int(segment['start']/60)}:{int(segment['start']%60):02d}...")
            if not extract_segment(original_file, original_segment, 
                                 segment['start'], segment['duration']):
                print(f"Failed to extract segment from original")
                continue
            
            # Extract output segment
            print(f"Extracting from encoded at {int(segment['start']/60)}:{int(segment['start']%60):02d}...")
            if not extract_segment(output_file, output_segment, 
                                 segment['start'], segment['duration']):
                print(f"Failed to extract segment from encoded")
                continue
            
            # Calculate VMAF score
            vmaf_score = calculate_vmaf(original_segment, output_segment, model_path)
            
            if vmaf_score is not None:
                results.append({
                    "segment": segment['name'],
                    "vmaf_score": vmaf_score
                })
                print(f"VMAF Score: {vmaf_score:.2f}")
            else:
                print(f"Failed to calculate VMAF")
    
    # Display summary
    print("\n" + "=" * 50)
    print("VMAF COMPARISON SUMMARY")
    print("=" * 50)
    print(f"Original: {os.path.basename(original_file)}")
    print(f"Encoded: {os.path.basename(output_file)}")
    
    # Get file sizes
    original_size = os.path.getsize(original_file) / (1024*1024)  # MB
    encoded_size = os.path.getsize(output_file) / (1024*1024)  # MB
    print(f"\nFile sizes:")
    print(f"  Original: {original_size:.1f} MB")
    print(f"  Encoded: {encoded_size:.1f} MB ({encoded_size/original_size*100:.1f}%)")
    
    print("-" * 50)
    
    if results:
        for result in results:
            print(f"{result['segment']}: VMAF = {result['vmaf_score']:.2f}")
        
        # Calculate average
        avg_vmaf = sum(r['vmaf_score'] for r in results) / len(results)
        print("-" * 50)
        print(f"Average VMAF: {avg_vmaf:.2f}")
        
        # Quality interpretation
        print("\nQuality interpretation:")
        if avg_vmaf >= 95:
            print("→ Excellent quality - virtually identical to original")
        elif avg_vmaf >= 90:
            print("→ Great quality - minor differences barely noticeable")
        elif avg_vmaf >= 85:
            print("→ Very good quality - slight differences in complex scenes")
        elif avg_vmaf >= 80:
            print("→ Good quality - some visible differences")
        elif avg_vmaf >= 70:
            print("→ Fair quality - noticeable quality loss")
        else:
            print("→ Poor quality - significant quality degradation")
        
        # Size efficiency assessment
        print(f"\nSize efficiency:")
        size_reduction = (1 - encoded_size/original_size) * 100
        if avg_vmaf >= 90 and size_reduction > 30:
            print(f"→ Excellent: {size_reduction:.1f}% smaller with great quality!")
        elif avg_vmaf >= 85 and size_reduction > 40:
            print(f"→ Very good: {size_reduction:.1f}% smaller with good quality")
        elif avg_vmaf >= 80:
            print(f"→ Acceptable: {size_reduction:.1f}% size reduction")
        else:
            print(f"→ Consider using lower CQ value for better quality")
    else:
        print("No VMAF scores could be calculated.")
        print("\nTroubleshooting:")
        print("1. Check that FFmpeg has libvmaf support: ffmpeg -filters | grep vmaf")
        print("2. Pass a model with --model PATH, or let FFmpeg use its built-in model")
        print("3. Ensure both video files have the same resolution")

if __name__ == "__main__":
    main()