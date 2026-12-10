"""Record and verify the files in an HDFS dashboard release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory


CORE_FILES = {"archive_dashboard.js", "weekend_briefing.js", "strategy_forecast.js"}


def hashes(bundle):
    files = {path.name: path for path in bundle.glob("*.js")}
    if set(files) != CORE_FILES:
        raise ValueError("Dashboard release must contain the archive, briefing and forecast bundles")
    report = bundle / "strategy_report.json"
    if report.is_file():
        files[report.name] = report
    files.update({f"telemetry/{path.name}": path for path in (bundle / "telemetry").glob("*.js")})
    result = {}
    for name, path in sorted(files.items()):
        digest = sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result[name] = digest.hexdigest()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    manifest = commands.add_parser("manifest")
    manifest.add_argument("bundle", type=Path)
    for field in ("race_archive", "race_results", "weekend_archive", "weekend_results", "targets", "release"):
        manifest.add_argument(field)
    activate = commands.add_parser("activate")
    activate.add_argument("bundle", type=Path)
    activate.add_argument("release")
    args = parser.parse_args()

    path = args.bundle / "manifest.json"
    if args.command == "manifest":
        payload = vars(args).copy()
        del payload["command"], payload["bundle"]
        payload["sha256"] = hashes(args.bundle)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    else:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["release"] != args.release or payload["sha256"] != hashes(args.bundle):
            raise ValueError("Downloaded dashboard release failed verification")
        published = args.bundle.parent.parent / "published"
        with TemporaryDirectory(dir=args.bundle.parent) as backup:
            previous = Path(backup) / "published"
            if published.exists() or published.is_symlink():
                published.replace(previous)
            try:
                args.bundle.replace(published)
            except BaseException:
                if previous.exists() or previous.is_symlink():
                    previous.replace(published)
                raise
        print(f"Activated {args.release} ({len(payload['sha256'])} verified files)")


if __name__ == "__main__":
    main()
