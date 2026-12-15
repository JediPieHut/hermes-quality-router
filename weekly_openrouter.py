"""Run as a Hermes no-agent cron script, independent of the current working directory."""

import importlib
import importlib.util
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    script = Path(__file__).resolve()
    if script.parent.name != "scripts":
        raise SystemExit("Copy this script into the target Hermes profile's scripts directory first.")
    home = script.parents[1]
    os.environ.setdefault("HERMES_HOME", str(home))
    try:
        from hermes_constants import get_hermes_home
    except ImportError:
        raise SystemExit("Run this script with the Python interpreter used by Hermes.") from None
    if Path(get_hermes_home()).resolve() != home:
        raise SystemExit("Run this script with the Hermes profile that contains it.")
    root = home / "plugins" / "quality-router"
    if not (root / "plugin.yaml").is_file():
        raise SystemExit("Install quality-router in the same profile first.")
    try:
        name = "_quality_router_weekly"
        spec = importlib.util.spec_from_file_location(
            name, root / "__init__.py", submodule_search_locations=[str(root)]
        )
        if spec is None or spec.loader is None:
            raise ImportError("Cannot load the installed quality-router package")
        package = importlib.util.module_from_spec(spec)
        sys.modules[name] = package
        spec.loader.exec_module(package)
        if not package.metered_enabled():
            raise SystemExit("Metered OpenRouter access is disabled for this profile.")
        runner = importlib.import_module(name + ".weekly")
        runner.main()
    except Exception as exc:  # noqa: BLE001 - never include provider bodies in cron alerts
        raise SystemExit("OpenRouter check stopped: " + type(exc).__name__) from None