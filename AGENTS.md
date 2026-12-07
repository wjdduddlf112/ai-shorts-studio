# AI Shorts Studio

- Windows 10/11 and Python 3.11 are the primary target. Keep the CLI and its PowerShell wrappers usable with filenames containing spaces and Korean characters.
- Keep video, transcript and model inference local. First-time dependency and model downloads may need network access.
- Treat source videos as read-only. Keep generated clips, model weights and job state in the configured folders.
- Run `python -m pytest -q` with FFmpeg and FFprobe available. Report synthetic, real-speech, Windows and CUDA verification separately.
