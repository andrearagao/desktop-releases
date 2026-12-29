#!/usr/bin/env python3
"""Publish one or both native architectures without replacing existing binary assets."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile


REPOSITORY = "andrearagao/desktop-releases"
SYSTEMS = ("aarch64-linux", "x86_64-linux")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", choices=("folio", "vereda", "vitals"))
    parser.add_argument("version")
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--system", choices=SYSTEMS, help="publish only this architecture")
    args = parser.parse_args()
    tag = f"{args.app}-v{args.version}"
    if args.system:
        selected_systems = [args.system]
    else:
        selected_systems = [
            system
            for system in SYSTEMS
            if (args.dist / f"{args.app}-{args.version}-{system}.tar.gz").is_file()
        ]
        if not selected_systems:
            parser.error(f"no {args.app} {args.version} archives found in {args.dist}")
    assets = []
    manifests = []
    checksums = {}
    for system in selected_systems:
        name = f"{args.app}-{args.version}-{system}"
        archive = args.dist / f"{name}.tar.gz"
        with tarfile.open(archive) as tar:
            manifest = json.load(tar.extractfile(f"{name}/share/release.json"))
        for key, expected in (("application", args.app), ("version", args.version), ("system", system)):
            if manifest[key] != expected:
                parser.error(f"unexpected {key} in {archive}")
        manifests.append(manifest)
        assets.append(str(archive))
        checksums[archive.name] = hashlib.sha256(archive.read_bytes()).hexdigest()
    revisions = {manifest["sourceRevision"] for manifest in manifests}
    if len(revisions) != 1:
        parser.error("architectures were built from different source revisions")
    source_revision = next(iter(revisions))
    release_dir = args.dist / tag
    release_dir.mkdir(exist_ok=True)
    checksum_file = release_dir / "SHA256SUMS"
    metadata_file = release_dir / "release.json"
    existing = subprocess.run(
        ["gh", "release", "view", tag, "--repo", REPOSITORY, "--json", "assets"],
        capture_output=True,
        text=True,
    )
    if existing.returncode == 0:
        existing_assets = {asset["name"] for asset in json.loads(existing.stdout)["assets"]}
        for archive_path in assets:
            archive_name = Path(archive_path).name
            if archive_name in existing_assets:
                parser.error(f"asset {archive_name} already exists in {tag}; publish a new version instead")
        with tempfile.TemporaryDirectory() as temp:
            temp_dir = Path(temp)
            subprocess.run(
                [
                    "gh",
                    "release",
                    "download",
                    tag,
                    "--repo",
                    REPOSITORY,
                    "-p",
                    "release.json",
                    "-p",
                    "SHA256SUMS",
                    "-D",
                    str(temp_dir),
                ],
                check=True,
            )
            existing_manifests = json.loads((temp_dir / "release.json").read_text())
            existing_revisions = {manifest["sourceRevision"] for manifest in existing_manifests}
            if existing_revisions and existing_revisions != {source_revision}:
                parser.error("new architecture was built from a different sourceRevision than the existing release")
            merged_manifests = {manifest["system"]: manifest for manifest in existing_manifests}
            for manifest in manifests:
                merged_manifests[manifest["system"]] = manifest
            manifests = [merged_manifests[system] for system in sorted(merged_manifests)]
            merged_sums = {}
            for line in (temp_dir / "SHA256SUMS").read_text().splitlines():
                if not line.strip():
                    continue
                digest, filename = line.split()
                merged_sums[filename] = digest
            merged_sums.update(checksums)
            checksums = merged_sums
        checksum_file.write_text("".join(f"{checksums[name]}  {name}\n" for name in sorted(checksums)))
        metadata_file.write_text(json.dumps(manifests, indent=2) + "\n")
        subprocess.run(["gh", "release", "upload", tag, "--repo", REPOSITORY, *assets], check=True)
        subprocess.run(
            ["gh", "release", "upload", tag, "--repo", REPOSITORY, "--clobber", str(checksum_file), str(metadata_file)],
            check=True,
        )
    else:
        manifests = sorted(manifests, key=lambda manifest: manifest["system"])
        checksum_file.write_text("".join(f"{checksums[name]}  {name}\n" for name in sorted(checksums)))
        metadata_file.write_text(json.dumps(manifests, indent=2) + "\n")
        arch_labels = ", ".join("ARM64" if m["system"] == "aarch64-linux" else "x86-64" for m in manifests)
        notes = release_dir / "notes.md"
        notes.write_text(f"{args.app.title()} {args.version} for {arch_labels} NixOS.\n\n"
                         f"Source revision: `{source_revision}`. Application source remains private. "
                         "Nix supplies runtime libraries and patches the ELF interpreter. "
                         "These archives are not standalone installers for other distributions.\n")
        subprocess.run(["gh", "release", "create", tag, "--repo", REPOSITORY, "--draft",
                        "--title", f"{args.app.title()} {args.version}", "--notes-file", str(notes),
                        *assets, str(checksum_file), str(metadata_file)], check=True)
        subprocess.run(["gh", "release", "edit", tag, "--repo", REPOSITORY, "--draft=false"], check=True)
    subprocess.run(["gh", "release", "view", tag, "--repo", REPOSITORY,
                    "--json", "url,isDraft,assets"], check=True)


if __name__ == "__main__":
    main()
