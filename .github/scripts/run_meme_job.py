from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from time import perf_counter

from tqdm import tqdm
from tqdm.contrib.logging import logging_redirect_tqdm

from chat_jobs import ChatJob, compile_chat
from compact_compiler import CompactCompiler
from compact_jobs import CompactJob, Presets, validate_job
from cover_jobs import CoverJob, compile_cover, publish_cover
from job_files import find_job_files, load_job_file
from MemeEngine import MemeEngine
from plan_executor import PlanExecutor

JOB_MODELS = {"meme": CompactJob, "chat": ChatJob, "cover": CoverJob}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run meme/v1, chat/v1 and cover/v1 jobs from JSON or YAML.")
    parser.add_argument("config_path", nargs="?", help="Path to a JSON/YAML job or directory (positional)")
    parser.add_argument("--config", help="Path to a JSON/YAML job or directory")
    parser.add_argument("--presets", type=Path, help="Path to JSON/YAML style and quality preset overrides")
    parser.add_argument("--project-root", type=Path, default=Path.cwd(), help="Base directory for relative paths (defaults to the current working directory)")
    parser.add_argument("--example", help="Select a named job from a compact example catalog")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--validate", action="store_true", help="Validate compact job structure without resolving media or rendering")
    mode.add_argument("--expand", action="store_true", help="Print the resolved execution plan without rendering")
    mode.add_argument("--schema", nargs="?", const="meme", choices=tuple(JOB_MODELS), help="Print the JSON Schema for meme (default), chat or cover jobs; no config required")
    parser.add_argument("--preview-only", action="store_true", help="Render PNG previews instead of full outputs")
    parser.add_argument("--publish", action="store_true", help="After rendering a cover job, replace the images of its Stash group")
    cache = parser.add_mutually_exclusive_group()
    cache.add_argument("--force", action="store_true", help="Rebuild all steps and refresh their cache entries")
    cache.add_argument("--no-cache", action="store_true", help="Render without reading or writing the persistent cache")
    parser.add_argument("--cache-dir", type=Path, help="Cache directory, relative to project root (default: .meme-cache)")
    parser.add_argument("--release", action="store_true", help="Remove this run's scratch files; preserve final output and persistent cache")
    parser.add_argument("--verbose", action="store_true", help="Include full cache keys and debug details (step progress and timings are always shown)")
    parser.add_argument("--video-codec", help="Override video codec globally (e.g. h264_nvenc, libx264, h264_qsv, h264_amf)")
    parser.add_argument("--threads", type=int, help="Override threads per video encode (not parallel jobs)")
    parser.add_argument("--video-crf", type=int, help="Override video CRF/CQ quality parameter globally")
    parser.add_argument("--video-preset", help="Override video encoding preset globally (e.g. fast, medium, slow, p4)")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    if args.publish and (args.preview_only or args.schema or args.validate or args.expand):
        parser.error("--publish needs a full render")
    if args.schema or args.validate or args.expand:
        run_jobs(parser, args)
        return
    logger = logging.getLogger("meme_engine")
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
    previous_level, previous_propagate = logger.level, logger.propagate
    progress_logger = logger.getChild("progress")
    previous_progress_level = progress_logger.level
    progress_logger.setLevel(logging.DEBUG if args.verbose else logging.INFO)
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if args.verbose else logging.WARNING)
    logger.propagate = False
    started = perf_counter()
    try:
        with logging_redirect_tqdm(loggers=[logger]):
            run_jobs(parser, args)
    finally:
        progress_logger.info("Run total: %.3fs", perf_counter() - started)
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate
        progress_logger.setLevel(previous_progress_level)


def run_jobs(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.schema:
        print(json.dumps(JOB_MODELS[args.schema].model_json_schema(), indent=2))
        return
    config_arg = args.config or args.config_path
    if not config_arg:
        parser.error("Provide --config <path> or a positional config path")
    config_path = Path(config_arg)
    config_files = find_job_files(config_path) if config_path.is_dir() else [config_path]
    if not config_files:
        parser.error(f"No JSON or YAML jobs found in {config_path}")
    if args.expand and len(config_files) > 1:
        parser.error("--expand requires one config file")
    project_root = args.project_root.resolve()
    if not project_root.is_dir():
        parser.error("--project-root must be an existing directory")
    presets = None
    if args.presets:
        preset_path = args.presets if args.presets.is_absolute() else project_root / args.presets
        try:
            presets = Presets.model_validate(load_job_file(preset_path))
        except Exception as exc:
            parser.error(f"Invalid --presets file {preset_path}: {str(exc).strip() or repr(exc)}")
    cache_dir = args.cache_dir or Path(".meme-cache")
    cache_dir = (cache_dir if cache_dir.is_absolute() else project_root / cache_dir).resolve()
    executor = PlanExecutor(None if args.no_cache else cache_dir)
    logger = logging.getLogger("meme_engine.progress")
    failed = False
    for config_file in config_files:
        job_started = perf_counter()
        report_progress = not (args.validate or args.expand)
        try:
            if report_progress:
                logger.info("Job %s: loading and validating", config_file)
            config = load_job_file(config_file)
            if args.example:
                examples = {**config.get("examples", {}), **config.get("additional_examples", {})}
                if args.example not in examples:
                    raise ValueError(f"Unknown example: {args.example}")
                config = examples[args.example]
            if "operation" in config or "pipeline" in config:
                raise ValueError("Legacy configs are no longer supported; use a compact meme/v1 job with input, output, and steps")
            model = {"chat/v1": ChatJob, "cover/v1": CoverJob}.get(config.get("format"))
            job = model.model_validate(config) if model else validate_job(config)
            if args.publish and not (isinstance(job, CoverJob) and job.group):
                raise ValueError("--publish needs a cover/v1 job with a Stash group")
            if args.validate:
                print(f"Valid: {config_file}" + (f" ({args.example})" if args.example else ""))
                continue
            if report_progress:
                logger.info("Config validation: %.3fs; initializing engine and resolving sources/metadata", perf_counter() - job_started)
            compile_started = perf_counter()
            engine = MemeEngine(str(project_root), logging.getLogger("meme_engine"))
            overrides = {"codec": args.video_codec, "crf": args.video_crf, "preset": args.video_preset, "threads": args.threads}
            compiler = CompactCompiler(project_root, engine, presets=presets)
            if isinstance(job, ChatJob):
                plan = compile_chat(compiler, job, preview=args.preview_only, overrides=overrides)
            elif isinstance(job, CoverJob):
                plan = compile_cover(compiler, job, preview=args.preview_only, overrides=overrides)
            else:
                plan = compiler.compile(job, preview=args.preview_only, overrides=overrides)
            if report_progress:
                logger.info("Compile (engine, sources, metadata): %.3fs", perf_counter() - compile_started)
            if args.expand:
                print(plan.model_dump_json(indent=2))
            else:
                with tqdm(total=len(plan.steps), desc="Preparing execution", unit="op", file=sys.stderr,
                          disable=not sys.stderr.isatty(), dynamic_ncols=True, leave=False,
                          bar_format="{desc} |{bar}| {n_fmt}/{total_fmt} ops [{elapsed}]") as bar:
                    def update_progress(completed: int, message: str) -> None:
                        bar.set_description_str(message, refresh=False)
                        bar.update(completed - bar.n)
                        bar.refresh()

                    progress_options = {} if bar.disable else {"progress": update_progress}
                    # A cover preview is its real images side by side, so its steps render in full.
                    preview = args.preview_only and not isinstance(job, CoverJob)
                    result = executor.execute(plan, engine, preview=preview, release=args.release,
                                              force=args.force, **progress_options)
                print("\n".join(plan.outputs) if isinstance(job, CoverJob) else result)
                if args.publish:
                    publish_cover(job, plan.outputs)
                    print(f"Published to {job.group}", file=sys.stderr)
        except Exception as exc:
            print(f"Error in {config_file}: {str(exc).strip() or repr(exc)}", file=sys.stderr)
            failed = True
        finally:
            if report_progress:
                logger.info("Job %s: total %.3fs", config_file, perf_counter() - job_started)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()