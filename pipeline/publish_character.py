"""Publish a Blender character and verify the exported FBX in a fresh process."""

import argparse
import json
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path


WORKER = Path(__file__).resolve().with_name("blender_publish_worker.py")


def run_stage(blender, directory, stage, *, source=None, options=()):
    command = [str(blender), "--background", "--factory-startup", "--disable-autoexec"]
    if source:
        command.append(str(source))
    command.extend(["--python-exit-code", "1", "--python", str(WORKER),
                    "--", stage, str(directory), *options])
    run = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                         timeout=300)
    output = directory / f"{stage}.json"
    if run.returncode or not output.is_file():
        raise RuntimeError(f"{stage} failed (Blender exit code {run.returncode}).\n"
                           + "\n".join((run.stdout + "\n" + run.stderr).splitlines()[-25:]))
    return json.loads(output.read_text(encoding="utf-8"))


def compare(source, received):
    source_meshes, received_meshes = source["meshes"], received["meshes"]
    received_animation = received["animation"]
    missing_meshes = sorted(source_meshes.keys() - received_meshes.keys())
    unexpected_meshes = sorted(received_meshes.keys() - source_meshes.keys())
    lost_bindings = sorted(name for name, mesh in received_meshes.items()
                           if mesh["armature"] != received["armature"])
    source_bones, received_bones = set(source["bones"]), set(received["bones"])
    return [
        {"check": "mesh_names", "passed": not (missing_meshes or unexpected_meshes),
         "missing": missing_meshes, "unexpected": unexpected_meshes},
        {"check": "armature_name", "passed": source["armature"] == received["armature"]},
        {"check": "bone_names", "passed": source_bones == received_bones,
         "missing": sorted(source_bones - received_bones),
         "unexpected": sorted(received_bones - source_bones)},
        {"check": "mesh_bindings", "passed": bool(received_meshes) and not lost_bindings,
         "meshes_without_expected_armature": lost_bindings},
        {"check": "animation", "passed": (
            bool(received_animation and received_animation["animated_channels"])
            if source["action"] else received_animation is None
        )},
    ]


def publish(blender, source, output, *, options=()):
    if not blender.is_file():
        raise ValueError(f"Blender executable not found: {blender}")
    if not source.is_file() or source.suffix.lower() != ".blend":
        raise ValueError(f"Expected an existing .blend file: {source}")
    if output.exists():
        raise ValueError(f"Publish already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        stage = Path(scratch) / "publish"
        stage.mkdir()
        exported = run_stage(blender, stage, "export", source=source, options=options)
        received = run_stage(blender, stage, "verify")
        checks = compare(exported, received)
        manifest = {
            "schema_version": 1,
            "version": output.name,
            "published_at": datetime.now(timezone.utc).isoformat(),
            "source_file": source.name,
            "status": "PASS" if all(check["passed"] for check in checks) else "FAIL",
            "files": {"fbx": "character.fbx", "verification_scene": "received.blend"},
            "checks": checks,
            "exported": exported,
            "received": received,
        }
        for filename in ("export.json", "verify.json"):
            (stage / filename).unlink()
        (stage / "publish.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if output.exists():
            raise ValueError(f"Publish already exists: {output}")
        stage.rename(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New version directory")
    parser.add_argument("--armature")
    parser.add_argument("--mesh", action="append", default=[])
    parser.add_argument("--action")
    args = parser.parse_args()
    options = []
    for flag, values in (("--armature", [args.armature]), ("--mesh", args.mesh),
                         ("--action", [args.action])):
        for value in values:
            if value:
                options.extend([flag, value])
    try:
        result = publish(args.blender.resolve(), args.source.resolve(), args.output.resolve(),
                         options=options)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")
    print(f"{result['status']} | {args.output / 'publish.json'}")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
