import json
import math
import re
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from app.branding import BrandPlan, assemble
from app.config import Region, Render, Settings
from app.hardware import available_threads
from app.layout import LayoutPlan
from app.media import Media, MediaError, command, encode_with_progress, probe
from app.subtitle import stage_fonts
from app.timeline import Timeline
from app.validation import Highlight

AUDIO_BASE = "aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo"


def fit(width: int, height: int, background: str) -> str:
    return (f"scale={width}:{height}:flags=lanczos:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:0x{background}")


def crop_region(region: Region, width: int, height: int) -> str:
    x, y = int(width * region.x), int(height * region.y)
    w = min(width - x, max(2, int(region.width * width)))
    h = min(height - y, max(2, int(region.height * height)))
    return f"crop={w}:{h}:{x}:{y}:exact=1"


def tracked_axis(points: list[tuple[float, float, float]], axis: int, dimension: int, crop: int) -> str:
    if dimension == crop:
        return "0"
    offsets = [(point[0], max(0, min(dimension - crop, point[axis] * dimension - crop / 2))) for point in points]
    expr = [f"{offsets[0][1]:.3f}"]
    for (a, old), (b, new) in zip(offsets, offsets[1:]):
        if abs(new - old) > 0.04:
            expr.append(f"{new - old:+.3f}*clip((t-{a:.3f})/{b - a:.3f},0,1)")
    return "'" + "".join(expr) + "'"


def video_graph(info: Media, plan: LayoutPlan, settings: Settings) -> list[str]:
    r, brand = settings.render, settings.brand
    width, height = info.display_size
    out_w, out_h = r.width, r.height
    bg = brand.canvas_color[1:]
    graph = [f"[0:{info.video_index}]scale={width}:{height}:flags=lanczos,setsar=1,fps={r.fps},setpts=PTS-STARTPTS[src]"]
    if plan.mode == "face_focus" and plan.points:
        crop_w = max(2, min(width, int(height * 9 / 16)) // 2 * 2)
        crop_h = max(2, min(height, int(width * 16 / 9)) // 2 * 2)
        x = tracked_axis(plan.points, 1, width, crop_w)
        y = tracked_axis(plan.points, 2, height, crop_h)
        graph.append(f"[src]crop={crop_w}:{crop_h}:{x}:{y}:exact=1,scale={out_w}:{out_h}:flags=lanczos[canvas]")
    elif plan.mode == "presentation" and plan.pip and plan.slides:
        graph.append("[src]split[slides][person]")
        caption_top = out_h - (brand.margin_bottom + brand.font_size * 2.5 + 16) * out_w / 1080
        top = 2 * int(min(out_h * settings.layout.slides_share, caption_top - out_h * 0.16) / 2)
        panel = 2 * int((caption_top - top) / 2)
        graph.extend([
            f"[slides]{crop_region(plan.slides, width, height)},{fit(out_w, top, bg)}[top]",
            f"[person]{crop_region(plan.pip, width, height)},{fit(out_w, panel, bg)}[bottom]",
            f"[top][bottom]vstack,pad={out_w}:{out_h}:0:0:0x{bg}[canvas]",
        ])
    elif settings.layout.background == "blur":
        graph.append("[src]split[bg][content]")
        graph.extend([
            "[bg]scale=144:256:force_original_aspect_ratio=increase:force_divisible_by=2,"
            f"crop=144:256,boxblur=8:2,eq=brightness=-0.09,scale={out_w}:{out_h}[backdrop]",
            f"[content]scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=decrease:force_divisible_by=2[foreground]",
            "[backdrop][foreground]overlay=(W-w)/2:(H-h)/2[canvas]",
        ])
    else:
        graph.append(f"[src]{fit(out_w, out_h, bg)}[canvas]")
    return graph


def audio_filter(inputs: list[str], stream: int, duration: float, conf: Render,
                 edits: list[str] | None = None) -> tuple[str, dict]:
    base = AUDIO_BASE + ",apad"
    if not conf.normalize_audio:
        return base, {"status": "disabled"}
    target = f"loudnorm=I={conf.integrated_lufs:g}:TP={conf.true_peak_dbtp:g}:LRA=11"
    tail = f"{base},atrim=duration={duration:.6f},{target}"
    analyze = tail + ":print_format=json"
    filters = (["-filter_complex", ";".join([*edits, f"[edited_audio]{analyze}[measure]"]), "-map", "[measure]"]
               if edits else ["-map", f"0:{stream}", "-vn", "-af", analyze])
    output = command([*inputs, *filters, "-f", "null", "-"], timeout=120, stderr=True)
    objects = re.findall(r"\{[^{}]+\}", output)
    try:
        stats = json.loads(objects[-1])
        measured = [float(stats[key]) for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")]
    except (IndexError, KeyError, ValueError) as exc:
        raise MediaError("FFmpeg loudness analysis did not return valid statistics") from exc
    if not all(math.isfinite(value) for value in measured):
        return base, {"status": "no_measurable_signal"}
    values = dict(zip(("measured_I", "measured_TP", "measured_LRA", "measured_thresh", "offset"), measured))
    options = "".join(f":{key}={value:g}" for key, value in values.items())
    return tail + options + ":linear=true", {"status": "normalized", "input_lufs": measured[0],
                                           "input_true_peak_dbtp": measured[1],
                                           "target_lufs": conf.integrated_lufs,
                                           "target_true_peak_dbtp": conf.true_peak_dbtp}


def time_filters(source: str, timeline: Timeline, audio: bool) -> list[str]:
    kind = "audio" if audio else "video"
    key = "a" if audio else "v"
    parts = len(timeline.spans)
    initial = "asetpts=PTS-STARTPTS,apad" if audio else "null"
    if parts == 1:
        rate = f"atempo={timeline.speed:g}" if audio else f"setpts=(PTS-STARTPTS)/{timeline.speed:g}"
        return [f"[{source}]{initial},{rate}[edited_{kind}]"]
    split = f"{'a' if audio else ''}split={parts}"
    filters = [f"[{source}]{initial},{split}" + "".join(f"[{key}in{i}]" for i in range(parts))]
    for i, span in enumerate(timeline.spans):
        trim = f"{'a' if audio else ''}trim=start={span.start:.6f}:end={span.end:.6f}"
        reset = f"{'a' if audio else ''}setpts=PTS-STARTPTS"
        fade = ""
        if audio and i > 0:
            fade += ",afade=t=in:d=0.012"
        if audio and i < parts - 1:
            fade += f",afade=t=out:st={span.end - span.start - 0.012:.6f}:d=0.012"
        filters.append(f"[{key}in{i}]{trim},{reset}{fade}[{key}part{i}]")
    inputs = "".join(f"[{key}part{i}]" for i in range(parts))
    rate = f"atempo={timeline.speed:g}" if audio else f"setpts=PTS/{timeline.speed:g}"
    filters.append(f"{inputs}concat=n={parts}:v={int(not audio)}:a={int(audio)},{rate}[edited_{kind}]")
    return filters


def verify(path: Path, settings: Settings, duration: float, audio: bool) -> dict:
    media = probe(path)
    conf = settings.render
    errors = []
    if (media.width, media.height, media.aspect_ratio) != (conf.width, conf.height, "9:16"):
        errors.append("Unexpected video dimensions or aspect ratio")
    if media.codec != "h264" or media.pixel_format != "yuv420p" or "mp4" not in media.format.split(","):
        errors.append("Expected H.264 yuv420p in MP4")
    if (abs(media.nominal_fps - conf.fps) > 0.01 or abs(media.fps - conf.fps) > 0.1
            or abs(media.duration - duration) > max(0.16, 3 / conf.fps)):
        errors.append(f"Unexpected frame rate or duration ({media.fps:.3f} fps, {media.duration:.3f}s)")
    if audio and (not media.audio_streams or media.audio_streams[0].get("codec_name") != "aac"):
        errors.append("Expected an AAC audio stream")
    if errors:
        raise MediaError("; ".join(errors))
    return media.data()


def render(source: Path, info: Media, clip: Highlight, plan: LayoutPlan,
           directory: Path, name: str, settings: Settings, *,
           progress: Callable[[float], None] | None = None,
           metadata_title: str | None = None, timeline: Timeline | None = None,
           branding: BrandPlan | None = None) -> dict:
    started = time.perf_counter()
    conf, brand = settings.render, settings.brand
    directory = directory.resolve()
    duration = clip.end - clip.start
    if not math.isfinite(duration) or not 0 <= clip.start < clip.end <= info.duration + 0.02:
        raise MediaError("Clip timestamp is outside the input video")
    threads = conf.threads or min(8, available_threads())
    src_input = ["-threads", str(threads), "-ss", f"{clip.start:.6f}", "-i", str(source.resolve())]
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", *src_input]
    graph = video_graph(info, plan, settings)
    main = "canvas"
    if timeline:
        duration = timeline.duration
        if timeline.transforms_time:
            graph.extend(time_filters(main, timeline, audio=False))
            graph.append(f"[edited_video]fps={conf.fps},tpad=stop_mode=clone:stop_duration=0.15[retimed]")
            main = "retimed"
        if timeline.zoom and plan.mode != "presentation" and duration >= 2:
            end = min(2.6, duration * 0.35)
            graph.extend([f"[{main}]split[base][detail]",
                          f"[detail]crop=trunc(iw*0.92/2)*2:trunc(ih*0.92/2)*2,"
                          f"scale={conf.width}:{conf.height}:flags=lanczos[closeup]",
                          f"[base][closeup]overlay=enable='lt(t,{end:.3f})'[focused]"])
            main = "focused"
    next_input = 1
    if brand.logo:
        args.extend(["-i", str(brand.logo)])
        ratio = conf.width / 1080
        logo_width, x, y = (round(item * ratio) for item in (brand.logo_width, brand.logo_left, brand.logo_top))
        graph.extend([f"[1:v]scale={logo_width}:-1:flags=lanczos,format=rgba[logo]",
                      f"[{main}][logo]overlay={x}:{y}[branded]"])
        main = "branded"
        next_input += 1
    font_arg = stage_fonts(brand, directory)
    audio_index = info.audio_index
    audio_args = []
    voice = None
    normalization = {"status": "no_audio"}
    if audio_index is not None:
        audio_edits = (time_filters(f"0:{audio_index}", timeline, audio=True)
                       if timeline and timeline.transforms_time else None)
        af, normalization = audio_filter(["ffmpeg", "-nostdin", "-nostats", "-v", "info", *src_input],
                                         audio_index, duration, conf, audio_edits)
        if audio_edits or branding:
            if audio_edits:
                graph.extend(audio_edits)
            audio_stream = "edited_audio" if audio_edits else f"0:{audio_index}"
            voice = "source_voice"
            graph.append(f"[{audio_stream}]{af}[{voice}]")
        else:
            audio_args = ["-map", f"0:{audio_index}", "-af", af]
    scratch = TemporaryDirectory(dir=directory, prefix=".brand-") if branding and branding.effects else nullcontext(directory)
    with scratch as sound_dir:
        if branding:
            main, voice = assemble(args, graph, next_input, main, voice, branding, brand, conf,
                                   Path(sound_dir), fit(conf.width, conf.height, brand.canvas_color[1:]))
            duration = branding.duration
        if voice:
            audio_args = ["-map", f"[{voice}]"]
        if audio_args:
            audio_args.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k"])
        graph.append(f"[{main}]ass={name}.ass{font_arg},setsar=1,format=yuv420p[out]")
        args.extend(["-filter_complex_threads", str(min(4, threads)), "-filter_complex", ";".join(graph),
                     "-map", "[out]", *audio_args, "-t", f"{duration:.6f}", "-c:v", "libx264",
                     "-fps_mode", "cfr", "-r", str(conf.fps),
                     "-threads:v", str(threads), "-preset", conf.preset, "-crf", str(conf.crf),
                     "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart"])
        if metadata_title is not None:
            args.extend(["-metadata", f"title={metadata_title}"])
        args.append(name + ".mp4")
        if progress:
            progress(0.10)
            encode_with_progress(args, directory, duration, lambda amount: progress(0.10 + 0.89 * amount))
        else:
            command(args, cwd=directory)
    result = verify(directory / (name + ".mp4"), settings, duration, bool(audio_args)) | {
        "audio_normalization": normalization,
        "render_quality": {"crf": conf.crf, "preset": conf.preset, "foreground_scaler": "lanczos",
                           "burn_captions": conf.burn_captions,
                           "elapsed_seconds": round(time.perf_counter() - started, 3),
                           "source": str(source.resolve()), "source_media": info.data(),
                           "layout": {"mode": plan.mode, "reason": plan.reason, "points": plan.points,
                                      "pip": plan.pip.model_dump(mode="json") if plan.pip else None,
                                      "slides": plan.slides.model_dump(mode="json") if plan.slides else None},
                           "video_filters": graph},
    }
    if branding:
        result["branding"] = branding.data(brand)
    if progress:
        progress(1)
    return result
