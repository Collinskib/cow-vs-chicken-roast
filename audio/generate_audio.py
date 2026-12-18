#!/usr/bin/env python3
"""Generate edge-tts dialogue, word timings, sound effects, and a mixed WAV.

The GitHub Actions workflow runs this before Blender scene generation. Blender
then reads timing.json so mouth movement, captions, acting holds, camera cuts,
and the final audio share the same frame timeline.
"""

import argparse
import asyncio
import json
import math
import random
import struct
import subprocess
import sys
import wave
from array import array
from pathlib import Path

import edge_tts

TICKS_PER_SECOND = 10_000_000
SAMPLE_RATE = 48_000


def load_episode(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def ffprobe_duration(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    return float(result.stdout.strip())


async def synthesize_clip(shot, output_path):
    """Synthesize one clip and capture word-boundary timing events."""
    communicate = edge_tts.Communicate(
        shot["line"],
        shot["voice"],
        rate=shot.get("rate", "+0%"),
        pitch=shot.get("pitch", "+0Hz"),
        boundary="WordBoundary",
    )
    words = []
    temporary = output_path.with_suffix(".partial.mp3")
    if temporary.exists():
        temporary.unlink()

    with open(temporary, "wb") as handle:
        async for chunk in communicate.stream():
            chunk_type = chunk.get("type")
            if chunk_type == "audio":
                handle.write(chunk["data"])
            elif chunk_type == "WordBoundary":
                start = float(chunk["offset"]) / TICKS_PER_SECOND
                end = start + float(chunk["duration"]) / TICKS_PER_SECOND
                words.append({
                    "text": chunk["text"],
                    "start": round(start, 4),
                    "end": round(end, 4),
                })

    if temporary.stat().st_size < 500:
        temporary.unlink(missing_ok=True)
        raise RuntimeError("edge-tts produced no usable audio for " + shot["id"])
    temporary.replace(output_path)

    # WordBoundary text often drops punctuation. Reattach the screenplay's
    # punctuation when the tokenization lines up so captions retain the jokes'
    # commas, apostrophes, question marks, and exclamation points.
    screenplay_tokens = shot["line"].split()
    if len(screenplay_tokens) == len(words):
        for word, token in zip(words, screenplay_tokens):
            word["text"] = token
    return words


async def synthesize_with_retry(shot, output_path, attempts=3):
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return await synthesize_clip(shot, output_path)
        except Exception as exc:  # network/service errors are retried
            last_error = exc
            if attempt < attempts:
                await asyncio.sleep(1.5 * attempt)
    raise RuntimeError(
        "edge-tts failed for {} after {} attempts: {}".format(
            shot["id"], attempts, last_error
        )
    )


def add_tone(samples, time_seconds, frequency, duration, amplitude, decay=28.0):
    start = max(0, int(time_seconds * SAMPLE_RATE))
    count = int(duration * SAMPLE_RATE)
    for i in range(count):
        index = start + i
        if index * 2 + 1 >= len(samples):
            break
        t = i / SAMPLE_RATE
        envelope = math.exp(-decay * t)
        value = int(math.sin(2.0 * math.pi * frequency * t) * envelope * amplitude * 32767)
        left = index * 2
        samples[left] = max(-32768, min(32767, samples[left] + value))
        samples[left + 1] = max(-32768, min(32767, samples[left + 1] + value))


def add_noise_burst(samples, time_seconds, duration, amplitude, seed):
    rng = random.Random(seed)
    start = max(0, int(time_seconds * SAMPLE_RATE))
    count = int(duration * SAMPLE_RATE)
    for i in range(count):
        index = start + i
        if index * 2 + 1 >= len(samples):
            break
        t = i / max(1, count)
        envelope = math.sin(math.pi * t)
        value = int(rng.uniform(-1.0, 1.0) * envelope * amplitude * 32767)
        left = index * 2
        samples[left] = max(-32768, min(32767, samples[left] + value))
        samples[left + 1] = max(-32768, min(32767, samples[left + 1] + value))


def write_sfx(path, total_duration, shots, fps):
    """Write quiet cartoon pops/flaps/stomps already placed on the timeline."""
    frame_count = int(math.ceil(total_duration * SAMPLE_RATE))
    samples = array("h", b"\x00\x00" * frame_count * 2)

    for shot_index, shot in enumerate(shots):
        speaker = shot["speaker"]
        if speaker == "NARRATOR":
            continue

        speech_start = (shot["speech_start_frame"] - 1) / fps
        speech_end = (shot["speech_end_frame"] - 1) / fps

        # A soft movement whoosh as the speaker enters its delivery pose.
        add_noise_burst(samples, speech_start - 0.10, 0.12, 0.035, 1000 + shot_index)
        # A restrained pop exactly at the end of the punchline.
        add_tone(samples, speech_end + 0.02, 620.0, 0.09, 0.15, decay=34.0)
        add_tone(samples, speech_end + 0.025, 240.0, 0.11, 0.10, decay=30.0)

        if speaker == "COW":
            # Low hoof stomp near the middle of cow lines.
            middle = (speech_start + speech_end) * 0.5
            add_tone(samples, middle, 82.0, 0.16, 0.18, decay=24.0)
        else:
            # Two tiny wing-flap noise bursts during chicken delivery.
            add_noise_burst(samples, speech_start + 0.22, 0.08, 0.030, 2000 + shot_index)
            add_noise_burst(samples, speech_start + 0.43, 0.08, 0.026, 3000 + shot_index)

    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(samples.tobytes())


def mix_audio(clips, sfx_path, output_path, total_duration):
    inputs = []
    for clip in clips:
        inputs.extend(["-i", str(clip["path"])])
    inputs.extend(["-i", str(sfx_path)])

    filters = []
    mix_inputs = []
    for index, clip in enumerate(clips):
        delay_ms = int(round(clip["start_time"] * 1000.0))
        filters.append(
            "[{0}:a]aresample={1},aformat=channel_layouts=stereo,"
            "adelay={2}|{2}[d{0}]".format(index, SAMPLE_RATE, delay_ms)
        )
        mix_inputs.append("[d{}]".format(index))

    sfx_index = len(clips)
    filters.append(
        "[{0}:a]aresample={1},aformat=channel_layouts=stereo[sfx]".format(
            sfx_index, SAMPLE_RATE
        )
    )
    mix_inputs.append("[sfx]")
    filters.append(
        "".join(mix_inputs) +
        "amix=inputs={}:duration=longest:normalize=0,apad[mixout]".format(len(mix_inputs))
    )

    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "[mixout]",
        "-t", "{:.3f}".format(total_duration),
        "-c:a", "pcm_s16le",
        str(output_path),
    ]
    subprocess.run(command, check=True)


def build_timeline(episode, output_dir, word_events, durations):
    fps = int(episode.get("fps", 12))
    shots = []
    frame_cursor = 1

    for shot in episode["shots"]:
        shot = dict(shot)
        clip_path = output_dir / (shot["id"] + ".mp3")
        duration = durations[shot["id"]]
        speech_frames = max(1, int(math.ceil(duration * fps)))
        lead = int(shot.get("lead_frames", 7))
        tail = int(shot.get("tail_frames", 10))
        length = lead + speech_frames + tail

        shot["start_frame"] = frame_cursor
        shot["speech_start_frame"] = frame_cursor + lead
        shot["speech_end_frame"] = shot["speech_start_frame"] + speech_frames - 1
        shot["end_frame"] = frame_cursor + length - 1
        shot["audio_duration"] = round(duration, 4)
        shot["audio_file"] = clip_path.name
        shot["words"] = word_events[shot["id"]]
        shots.append(shot)
        frame_cursor = shot["end_frame"] + 1

    frame_end = frame_cursor - 1
    for shot in shots:
        # Convert frame numbers to seconds for ffmpeg placement. Frame 1 is t=0.
        shot["speech_start_time"] = round((shot["speech_start_frame"] - 1) / fps, 4)
        shot["speech_end_time"] = round((shot["speech_end_frame"] - 1) / fps, 4)

    return {
        "fps": fps,
        "frame_end": frame_end,
        "duration": round(frame_end / fps, 4),
        "shots": shots,
    }


async def generate_episode_audio(episode, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    word_events = {}
    durations = {}

    for shot in episode["shots"]:
        clip_path = output_dir / (shot["id"] + ".mp3")
        print("Generating {} with {}...".format(shot["id"], shot["voice"]), flush=True)
        word_events[shot["id"]] = await synthesize_with_retry(shot, clip_path)
        durations[shot["id"]] = ffprobe_duration(clip_path)
        print(
            "  {:.2f}s, {} word timings".format(
                durations[shot["id"]], len(word_events[shot["id"]])
            ),
            flush=True,
        )

    return word_events, durations


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--episode", default="episode.json")
    parser.add_argument("--output-dir", default="output/audio")
    args = parser.parse_args()

    episode_path = Path(args.episode)
    output_dir = Path(args.output_dir)
    episode = load_episode(episode_path)

    try:
        word_events, durations = asyncio.run(generate_episode_audio(episode, output_dir))
    except Exception as exc:
        print("Audio generation failed: {}".format(exc), file=sys.stderr)
        return 1

    timeline = build_timeline(episode, output_dir, word_events, durations)
    fps = timeline["fps"]
    total_duration = timeline["duration"]

    sfx_path = output_dir / "sfx.wav"
    write_sfx(sfx_path, total_duration, timeline["shots"], fps)

    clips = [
        {
            "path": output_dir / shot["audio_file"],
            "start_time": shot["speech_start_time"],
        }
        for shot in timeline["shots"]
    ]
    dialogue_path = output_dir / "dialogue.wav"
    print("Mixing dialogue and sound effects...", flush=True)
    mix_audio(clips, sfx_path, dialogue_path, total_duration)

    timeline["files"] = {
        "dialogue": dialogue_path.name,
        "sfx": sfx_path.name,
    }
    timing_path = output_dir / "timing.json"
    with open(timing_path, "w", encoding="utf-8") as handle:
        json.dump(timeline, handle, indent=2)

    actual_duration = ffprobe_duration(dialogue_path)
    print(
        "Audio ready: {:.2f}s, timeline {} frames at {} FPS".format(
            actual_duration, timeline["frame_end"], fps
        )
    )
    print("Timing written to {}".format(timing_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
