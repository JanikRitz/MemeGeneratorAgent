from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

JOB_SUFFIXES = (".json", ".yaml", ".yml")


class _Dumper(yaml.SafeDumper):
    pass


def _represent_text(dumper: yaml.SafeDumper, value: str):
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None)


_Dumper.add_representer(str, _represent_text)


def _reject_empty(value: Any, path: str = "") -> None:
    if value is None:
        raise ValueError(f"{path or 'file'} is empty; in YAML, colors need quotes, for example \"#ff69b4\"")
    if isinstance(value, dict):
        for key, item in value.items():
            _reject_empty(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_empty(item, f"{path}[{index}]")


def load_job_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        value = json.loads(text)
    else:
        value = yaml.safe_load(text)
        _reject_empty(value)
    if not isinstance(value, dict):
        raise ValueError("a job file must contain an object at the top level")
    return value


def find_job_files(directory: Path) -> list[Path]:
    return sorted(path for path in directory.iterdir() if path.is_file() and path.suffix.lower() in JOB_SUFFIXES)


def to_yaml(value: dict[str, Any]) -> str:
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10_000)


def convert(source: Path, replace: bool = False) -> Path:
    value = load_job_file(source)
    target = source.with_suffix(".yaml")
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    text = to_yaml(value)
    if yaml.safe_load(text) != value:
        raise ValueError(f"{source} does not survive conversion to YAML")
    target.write_text(text, encoding="utf-8")
    if replace:
        source.unlink()
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert JSON jobs or presets to YAML.")
    parser.add_argument("paths", nargs="+", type=Path, help="JSON files or directories")
    parser.add_argument("--replace", action="store_true", help="Delete each JSON file after converting it")
    args = parser.parse_args()
    for path in args.paths:
        for source in sorted(path.glob("*.json")) if path.is_dir() else [path]:
            print(convert(source, args.replace))


if __name__ == "__main__":
    main()
