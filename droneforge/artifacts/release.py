"""Release packaging: versioned ZIP bundle with manifest and integrity verification.

A release package is the final deliverable — everything a design review or
manufacturing handoff needs in one self-contained, checksummed archive.
"""

from __future__ import annotations

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from droneforge.core.hashing import file_hash


def build_release_zip(
    project: Path,
    out_zip: Path | None = None,
) -> Path:
    """Create a release ZIP containing all artifacts, design files, and a manifest.

    The archive layout mirrors the project directory:
        design.json, design.lock, mission.yaml, requirements.json,
        gates.json, waivers.json (if any), testlog.json (if any),
        gate_history.jsonl (if any), candidates.json (if any),
        out/  (entire artifact tree),
        RELEASE_MANIFEST.json  (added inside the archive).
    """
    design_path = project / "design.json"
    lock_path = project / "design.lock"
    if not design_path.exists():
        raise FileNotFoundError(f"no design.json in {project}")
    if not lock_path.exists():
        raise FileNotFoundError(f"no design.lock in {project}")

    from droneforge.core.design import Design, DesignLock

    design = Design.model_validate_json(design_path.read_text())
    lock = DesignLock.model_validate_json(lock_path.read_text())

    out_dir = project / "out"
    if not out_dir.exists():
        raise FileNotFoundError(
            f"no out/ directory in {project} — run `df artifacts` first"
        )

    short_hash = design.design_hash().replace("sha256:", "")[:12]
    if out_zip is None:
        out_zip = project / f"{project.name}-{short_hash}.zip"

    project_files: list[Path] = []
    for name in (
        "design.json", "design.lock", "mission.yaml", "requirements.json",
        "gates.json", "waivers.json", "testlog.json", "gate_history.jsonl",
        "candidates.json",
    ):
        p = project / name
        if p.exists():
            project_files.append(p)

    artifact_files: list[Path] = sorted(
        f for f in out_dir.rglob("*") if f.is_file()
    )

    file_hashes: dict[str, str] = {}
    for f in project_files + artifact_files:
        rel = str(f.relative_to(project))
        file_hashes[rel] = file_hash(f)

    manifest = {
        "droneforge_release": "1.0",
        "project": project.name,
        "design_hash": design.design_hash(),
        "generator": design.generator,
        "lock_design_hash": lock.design_hash,
        "db_snapshot": lock.db_snapshot,
        "compiled_utc": lock.created_utc,
        "packaged_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "file_count": len(file_hashes),
        "files": file_hashes,
    }

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    prefix = project.name
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in project_files + artifact_files:
            arcname = f"{prefix}/{f.relative_to(project)}"
            zf.write(f, arcname)
        zf.writestr(
            f"{prefix}/RELEASE_MANIFEST.json",
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )

    return out_zip


def verify_release_zip(zip_path: Path) -> list[str]:
    """Verify a release ZIP: check that every file matches its manifest hash.

    Returns a list of issues (empty = all good).
    """
    issues: list[str] = []
    import hashlib
    import io

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        manifest_names = [n for n in names if n.endswith("RELEASE_MANIFEST.json")]
        if not manifest_names:
            return ["RELEASE_MANIFEST.json not found in archive"]
        manifest_name = manifest_names[0]
        prefix = manifest_name.rsplit("/", 1)[0] + "/"

        manifest = json.loads(zf.read(manifest_name))
        file_hashes = manifest.get("files", {})

        for rel_path, expected_hash in file_hashes.items():
            arcname = prefix + rel_path
            if arcname not in names:
                issues.append(f"missing: {rel_path}")
                continue
            data = zf.read(arcname)
            actual = "sha256:" + hashlib.sha256(data).hexdigest()
            if actual != expected_hash:
                issues.append(f"hash mismatch: {rel_path}")

        archive_files = {
            n[len(prefix):] for n in names
            if n.startswith(prefix) and not n.endswith("/")
            and n != manifest_name
        }
        manifest_files = set(file_hashes.keys())
        for extra in sorted(archive_files - manifest_files):
            issues.append(f"extra file not in manifest: {extra}")

    return issues
