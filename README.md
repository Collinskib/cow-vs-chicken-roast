# Cow vs Chicken Roast Battle

A procedural 2D pencil-style Blender animation rendered entirely on GitHub Actions.

The second version is a family-friendly roast battle between a cow and a chicken. All artwork is generated in Python: no external models, textures, fonts, or image assets are required. Dialogue is synthesized in the cloud with edge-tts, and Blender uses the generated word timings for mouth shapes, phrase captions, acting holds, camera cuts, and final audio/video synchronization.

## Production pipeline

1. `episode.json` defines the storyboard, dialogue, voices, speaking rates, and reaction padding.
2. `audio/generate_audio.py` uses edge-tts to create character voices, captures word-boundary timings, adds restrained cartoon sound effects, mixes `dialogue.wav`, and writes `output/audio/timing.json`.
3. `blender/create_animation.py` reads that timing and procedurally creates the paper background, rigged characters, eyelids, brows, mouth shapes, wing/hoof gestures, squash-and-stretch acting, camera-relative captions, punchline holds, and camera movement.
4. GitHub Actions installs pinned Blender 4.0.2, generates the scene, renders PNG frames at 1280×720 and 12 FPS, then encodes a 24 FPS H.264 MP4 with AAC dialogue.
5. The finished MP4 and preview thumbnail are uploaded as workflow artifacts.

## Render the video

Open the repository's **Actions** tab and run **Render Cow vs Chicken**, or push to `main`. When the run finishes, download the `cow-vs-chicken-animation-v2` artifact.

The artifact expires after 14 days.

## Local smoke test

Heavy rendering and audio generation are intended for GitHub Actions, but the Blender scene generation can be checked locally:

```bash
blender --background --factory-startup --python blender/create_animation.py
```

Without `output/audio/timing.json`, the script uses approximate fallback timings so the scene can still be validated. This writes `/tmp/cow_chicken.blend`.
