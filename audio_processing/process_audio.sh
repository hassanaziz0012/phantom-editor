#!/bin/bash
 
set -e
 
# Get the directory of the current script to reliably call the other scripts
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
 
show_usage() {
    echo "Usage: $0 [-R|--recursive] [--pipeline-mode] [--output-file <path>] <path>"
    echo "Options:"
    echo "  -R, --recursive          Process all video files inside the specified folder path"
    echo "  --pipeline-mode          Pipeline mode: output only processed-audio.wav without video remux"
    echo "  --output-file <path>     Output file path for pipeline mode (required with --pipeline-mode)"
}
 
RECURSIVE=false
PIPELINE_MODE=false
OUTPUT_FILE=""
INPUT_PATH=""
 
while [[ $# -gt 0 ]]; do
    case "$1" in
        -R|--recursive)
            RECURSIVE=true
            shift
            ;;
        --pipeline-mode)
            PIPELINE_MODE=true
            shift
            ;;
        --output-file)
            if [[ $# -ge 2 && -n "$2" ]]; then
                OUTPUT_FILE="$2"
                shift 2
            else
                echo "Error: --output-file requires a path argument."
                show_usage
                exit 1
            fi
            ;;
        -h|--help)
            show_usage
            exit 0
            ;;
        -*)
            echo "Error: Unknown option '$1'"
            show_usage
            exit 1
            ;;
        *)
            if [[ -n "$INPUT_PATH" ]]; then
                echo "Error: Multiple input paths specified."
                show_usage
                exit 1
            fi
            INPUT_PATH="$1"
            shift
            ;;
    esac
done
 
if [[ -z "$INPUT_PATH" ]]; then
    show_usage
    exit 1
fi
 
if [[ "$PIPELINE_MODE" = true && -z "$OUTPUT_FILE" ]]; then
    echo "Error: --pipeline-mode requires --output-file <path> argument."
    show_usage
    exit 1
fi

# Create a uniquely named hidden scratch dir next to the input file (inside that
# project's folder; never /tmp, /dev/shm or a shared name like "temp"). Only this
# dir is ever removed. Caller must set up a cleanup trap.
make_tmp_dir() {
    local INPUT_FILE="$1"
    mktemp -d "$(dirname "$INPUT_FILE")/.process-audio.XXXXXX"
}

# Processing recipe used everywhere: DeepFilterNet, then ONE loudnorm pass at 48 kHz.
LOUDNORM="loudnorm=I=-16:TP=-1.5:LRA=11"

# process_video <input> <output> <is_recursive> <is_pipeline_mode>
#   pipeline mode:   <output> is the processed WAV path (no video remux)
#   recursive mode:  <output> is the remuxed video path; the WAV is only an intermediate
#   single manual:   <output> (optional) is the WAV path; the video is <stem>-processed.mp4
process_video() {
    local INPUT_MP4="$1"
    local OUTPUT="$2"
    local IS_RECURSIVE="$3"
    local IS_PIPELINE_MODE="$4"

    local FILE_DIR STEM TEMP_DIR
    FILE_DIR="$(dirname "$INPUT_MP4")"
    STEM="$(basename "$INPUT_MP4")"
    STEM="${STEM%.*}"

    echo "--- Step 1: Creating temp directory ---"
    TEMP_DIR=$(make_tmp_dir "$INPUT_MP4")
    # Guarantee cleanup on success or error (the caller runs with 'set -e').
    trap "rm -rf $(printf '%q' "$TEMP_DIR")" EXIT

    local RAW_WAV="$TEMP_DIR/raw-audio.wav"
    local NOISE_REDUCED_WAV="$TEMP_DIR/noise-reduced.wav"
    local PROCESSED_WAV FINAL_MP4=""
    if [ "$IS_PIPELINE_MODE" = "true" ]; then
        PROCESSED_WAV="$OUTPUT"
    elif [ "$IS_RECURSIVE" = "true" ]; then
        PROCESSED_WAV="$TEMP_DIR/processed-audio.wav"
        FINAL_MP4="$OUTPUT"
    else
        PROCESSED_WAV="${OUTPUT:-$FILE_DIR/$STEM-processed.wav}"
        FINAL_MP4="$FILE_DIR/$STEM-processed.mp4"
    fi

    echo "--- Step 2: Extracting RAW audio ---"
    "$SCRIPT_DIR/extract_wav_from_mp4.sh" "$INPUT_MP4" --output-file "$RAW_WAV"

    echo "--- Step 3: Applying noise reduction (DeepFilterNet) ---"
    "$SCRIPT_DIR/noise_reduction.sh" "$RAW_WAV" --output-file "$NOISE_REDUCED_WAV"

    echo "--- Step 4: Applying normalization ---"
    ffmpeg -y -i "$NOISE_REDUCED_WAV" \
        -af "$LOUDNORM" -c:a pcm_s24le -ar 48000 "$PROCESSED_WAV" \
        -hide_banner -loglevel warning

    if [ "$IS_PIPELINE_MODE" = "true" ]; then
        echo "Audio processing pipeline complete (pipeline mode)!"
        echo "Final processed audio is located at: $PROCESSED_WAV"
    else
        echo "--- Step 5: Remuxing normalized audio into video ---"
        ffmpeg -y -i "$INPUT_MP4" -i "$PROCESSED_WAV" \
            -c:v copy -map 0:v:0 -map 1:a:0 \
            -c:a aac -b:a 384k -ar 48000 -ac 2 "$FINAL_MP4" \
            -hide_banner -loglevel warning
        if [ "$IS_RECURSIVE" != "true" ]; then
            echo "Audio processing pipeline complete!"
            echo "Final processed audio is located at: $PROCESSED_WAV"
            echo "Final combined video is located at: $FINAL_MP4"
        fi
    fi

    rm -rf "$TEMP_DIR"
}

if [ "$RECURSIVE" = true ]; then
    if [[ ! -d "$INPUT_PATH" ]]; then
        echo "Error: Directory '$INPUT_PATH' does not exist."
        exit 1
    fi

    ABS_INPUT_PATH=$(realpath "$INPUT_PATH")
    PARENT_DIR=$(dirname "$ABS_INPUT_PATH")
    OUTPUT_DIR="$PARENT_DIR/audio-processed"

    # Find all video files inside the input folder
    VIDEO_FILES=()
    while IFS= read -r line; do
        if [ -n "$line" ]; then
            VIDEO_FILES+=("$line")
        fi
    done < <(find "$ABS_INPUT_PATH" -type f \( \
        -iname "*.mp4" -o \
        -iname "*.mkv" -o \
        -iname "*.avi" -o \
        -iname "*.mov" -o \
        -iname "*.flv" -o \
        -iname "*.webm" -o \
        -iname "*.wmv" -o \
        -iname "*.m4v" \
    \) ! -iname "*after-audio-processing*" ! -iname "*-processed*" | sort)

    if [ ${#VIDEO_FILES[@]} -eq 0 ]; then
        echo "No video files found in directory: $INPUT_PATH"
        exit 0
    fi

    echo "Found ${#VIDEO_FILES[@]} video file(s) to process recursively."
    SUCCESS_COUNT=0
    FAILURE_COUNT=0

    for idx in "${!VIDEO_FILES[@]}"; do
        VIDEO_FILE="${VIDEO_FILES[$idx]}"
        NUM=$((idx + 1))
        echo ""
        echo "[$NUM/${#VIDEO_FILES[@]}] Processing: $VIDEO_FILE"
        
        ABS_VIDEO_FILE=$(realpath "$VIDEO_FILE")
        REL_PATH=$(realpath --relative-to="$ABS_INPUT_PATH" "$ABS_VIDEO_FILE")
        OUTPUT_FILE="$OUTPUT_DIR/$REL_PATH"
        # Pipeline mode writes only the processed WAV, so name it .wav
        if [ "$PIPELINE_MODE" = true ]; then
            OUTPUT_FILE="${OUTPUT_FILE%.*}.wav"
        else
            OUTPUT_FILE="${OUTPUT_FILE%.*}.mp4"
        fi
        mkdir -p "$(dirname "$OUTPUT_FILE")"

        # Run in a subshell with explicit errexit so any failed processing step
        # aborts process_video early and frees its temp dir via the trap. The
        # subshell is deliberately NOT used as the 'if' condition: bash suppresses
        # errexit for the entire condition list of 'if', which would let a failed
        # step cascade silently and still be counted as a success.
        set +e
        (set -e; process_video "$VIDEO_FILE" "$OUTPUT_FILE" "true" "$PIPELINE_MODE")
        RESULT=$?
        set -e
        if [ "$RESULT" -eq 0 ]; then
            SUCCESS_COUNT=$((SUCCESS_COUNT + 1))
            echo "Successfully processed: $VIDEO_FILE"
            echo "Output saved to: $OUTPUT_FILE"
        else
            echo "Failed to process: $VIDEO_FILE"
            FAILURE_COUNT=$((FAILURE_COUNT + 1))
        fi
    done

    echo ""
    echo "Done! Success: $SUCCESS_COUNT, Failed: $FAILURE_COUNT"
    if [ "$FAILURE_COUNT" -gt 0 ]; then
        exit 1
    fi
else
    if [[ ! -f "$INPUT_PATH" ]]; then
        echo "Error: File '$INPUT_PATH' does not exist."
        exit 1
    fi
    process_video "$INPUT_PATH" "$OUTPUT_FILE" "false" "$PIPELINE_MODE"
    exit $?
fi
