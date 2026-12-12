#!/usr/bin/env python3
"""Configure an existing quality-router installation in Hermes."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
NAME = "quality-router"
KEY = "delegation.backend"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog="This script does not create the quality-router.allow-metered file, install dependencies or schedule jobs.")
    parser.add_argument("--hermes", default="hermes", help="Hermes executable (default: hermes on PATH)")
    parser.add_argument("--profile", help="Select a Hermes profile with -p")
    parser.add_argument("--enable-backend", action="store_true", help="Set delegation.backend to quality if it is currently default")
    parser.add_argument("--copy-desktop", action="store_true", help="Copy the Desktop plugin into the default profile's desktop-plugins directory")
    parser.add_argument("--copy-weekly", action="store_true", help="Copy the weekly script into the selected profile's scripts directory without scheduling it")
    args = parser.parse_args(argv)
    if not any((args.enable_backend, args.copy_desktop, args.copy_weekly)):
        parser.print_help()
        return 0

    prefix = [args.hermes] + (["-p", args.profile] if args.profile else [])

    def cli(*command):
        completed = subprocess.run([*prefix, *command], capture_output=True, text=True, check=True)
        return completed.stdout.strip()

    def get(key):
        return json.loads(cli("config", "get", key, "--json"))

    try:
        config = Path(cli("config", "path")).expanduser()
        if not config.is_absolute() or config.name != "config.yaml":
            raise ValueError("Expected an absolute local config.yaml path from Hermes")
        home = config.parent.resolve(strict=True)
        if not (home / "plugins" / NAME / "plugin.yaml").is_file():
            raise ValueError(f"Install {NAME} in {home / 'plugins'} first")
        if args.copy_desktop and (args.profile not in (None, "default") or home.parent.name == "profiles"):
            raise ValueError("Desktop setup is available only for the default profile")

        copies = []
        if args.copy_desktop:
            copies.append((ROOT / "desktop" / "plugin.js", home / "desktop-plugins" / NAME / "plugin.js"))
        if args.copy_weekly:
            copies.append((ROOT / "weekly_openrouter.py", home / "scripts" / "weekly_openrouter.py"))
        pending = []
        for source, target in copies:
            for parent in target.relative_to(home).parents:
                path = home / parent
                if path.is_symlink() or (path.exists() and not path.is_dir()):
                    raise ValueError(f"Expected a directory, not a file or symlink: {path}")
            data = source.read_bytes()
            if target.is_symlink():
                raise ValueError(f"Refusing to overwrite {target}")
            if target.exists():
                if not target.is_file() or target.read_bytes() != data:
                    raise ValueError(f"Refusing to overwrite {target}")
                print(f"Already present: {target}")
            else:
                pending.append((target, data))

        if args.enable_backend:
            enabled = get("plugins.enabled")
            if not isinstance(enabled, list) or NAME not in enabled:
                raise ValueError(f"Enable the agent plugin for the same profile first: hermes plugins enable {NAME}")
            previous = get(KEY)
            if previous not in ("default", "quality"):
                raise ValueError(f"Refusing to replace non-default {KEY}. Change it manually if intended.")
            if previous != "quality":
                cli("config", "set", KEY, "quality")
                if get(KEY) != "quality":
                    raise ValueError(f"Hermes did not confirm {KEY}=quality. Check {config}.")
                print(f"Set {KEY} to quality for {home} (previous effective value: {previous}).")
            else:
                print(f"Already set: {KEY}=quality for {home}")
        for target, data in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(data)
            print(f"Copied: {target}")
    except subprocess.CalledProcessError as exc:
        # Do not echo CLI output: its diagnostics may contain unrelated profile configuration.
        print(f"Hermes CLI failed (exit {exc.returncode}). Run `hermes config path` and `hermes config check` for the same profile.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"Setup stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
