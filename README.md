# Cow vs Chicken Roast Battle

A procedural 2D pencil-style Blender animation rendered entirely on GitHub Actions.

The first episode is a family-friendly roast battle between a cow and a chicken. All artwork is generated in Python: no external models, textures, fonts, or image assets are required.

## Production pipeline

1. `blender/create_animation.py` procedurally creates the paper background, characters, facial animation, captions, storyboard, and camera movement.
2. GitHub Actions installs a pinned Blender 4.0.2 release.
3. Blender saves a generated scene to `/tmp/cow_chicken.blend`.
4. Blender renders 240 PNG frames at 1280×720 and 12 FPS.
5. FFmpeg encodes the frames as a 24 FPS H.264 MP4.
6. The finished MP4 and preview thumbnail are uploaded as workflow artifacts.

## Render the video

Open the repository's **Actions** tab and run **Render Cow vs Chicken**, or push to `main`. When the run finishes, download the `cow-vs-chicken-animation` artifact.

The artifact expires after 14 days.

## Local smoke test

Heavy rendering is intended for GitHub Actions, but the Blender scene generation can be checked locally:

```bash
blender --background --factory-startup --python blender/create_animation.py
```

This writes `/tmp/cow_chicken.blend`.
