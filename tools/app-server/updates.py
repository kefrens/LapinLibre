# SPDX-License-Identifier: MIT
"""A LapinLibre build offered to the rabbit (app_server.py --updates DIR).

DIR is a USB key's folder as build.sh makes it (out/usbkey): build_id, install.conf, zImage,
rootfs.img.gz, usr.tar.gz, autorun, ... The HTTP port then serves

    GET /updates/latest.json      {"build_id", "version", "size", "files": [{"name", "size", "md5"}]}
    GET /updates/latest.txt       the same for the rabbit's shell: "build_id ID", "version V",
                                  "size N", then one "file MD5 SIZE NAME" line per file
    GET /updates/files/<name>     one of those files

The rabbit's page offers the build when its id isn't the installed one. The rabbit (root, its
update_tick.sh) downloads the files to its USB key, checks each one's MD5 against this list, then
restarts into the key's own install, which checks install.conf's MD5s again before it writes the
flash. The key's lapinlibre.txt and install-log.txt are never offered: the rabbit's own stay.
"""

import hashlib
import re
from pathlib import Path

NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*(/[A-Za-z0-9_][A-Za-z0-9._-]*)?")
KEPT = {"lapinlibre.txt", "install-log.txt"}


class Updates:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._cache = None              # (stamp, manifest)

    def _stamp(self):
        return tuple(sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size)
                            for p in self.folder.rglob("*") if p.is_file()))

    def manifest(self):
        """The offered build, or None when the folder has no build_id."""
        build_file = self.folder / "build_id"
        if not build_file.is_file():
            return None
        stamp = self._stamp()
        if self._cache and self._cache[0] == stamp:
            return self._cache[1]
        build_id = build_file.read_text(encoding="utf-8").strip()
        version = ""
        conf = self.folder / "install.conf"
        if conf.is_file():
            for line in conf.read_text(encoding="utf-8").splitlines():
                if line.startswith("BUILD_VERSION="):
                    version = line.split("=", 1)[1].strip().strip('"')
        files = []
        for path in sorted(self.folder.rglob("*")):
            rel = path.relative_to(self.folder).as_posix()
            if not path.is_file() or rel in KEPT or not NAME_RE.fullmatch(rel):
                continue
            data = path.read_bytes()
            files.append({"name": rel, "size": len(data), "md5": hashlib.md5(data).hexdigest()})
        manifest = {"build_id": build_id, "version": version, "size": sum(f["size"] for f in files), "files": files}
        self._cache = (stamp, manifest)
        return manifest

    def text(self):
        """latest.txt: the manifest as lines the rabbit's shell reads, or None."""
        m = self.manifest()
        if m is None:
            return None
        lines = [f"build_id {m['build_id']}", f"version {m['version'] or '-'}", f"size {m['size']}"]
        lines += [f"file {f['md5']} {f['size']} {f['name']}" for f in m["files"]]
        return "\n".join(lines) + "\n"

    def path(self, name):
        """The path of an offered file, or None."""
        m = self.manifest()
        if m is None or not any(f["name"] == name for f in m["files"]):
            return None
        return self.folder / name
