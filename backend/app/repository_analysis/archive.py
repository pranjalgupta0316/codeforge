"""Safe, in-memory reading of GitHub tarballs.

Files are never written to disk and nothing is executed, so path traversal,
symlink tricks and executable content are irrelevant. Size/count limits bound memory use.
"""

import io
import tarfile
from dataclasses import dataclass

from app.repository_analysis.languages import is_ignored


@dataclass
class ArchiveContents:
    files: dict[str, bytes]
    skipped: int
    truncated: bool


def read_tarball(data: bytes, max_files: int, max_total_bytes: int, max_file_bytes: int) -> ArchiveContents:
    files: dict[str, bytes] = {}
    skipped = 0
    truncated = False
    total = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        for member in archive:
            if not member.isreg():  # skip symlinks, hardlinks, devices, directories
                continue
            # GitHub wraps everything in "<owner>-<repo>-<sha>/"
            parts = member.name.split("/", 1)
            if len(parts) != 2 or not parts[1]:
                continue
            path = parts[1]
            if ".." in path.split("/") or path.startswith("/"):
                skipped += 1
                continue
            if is_ignored(path):
                skipped += 1
                continue
            if member.size > max_file_bytes:
                skipped += 1
                continue
            if len(files) >= max_files or total + member.size > max_total_bytes:
                truncated = True
                break
            handle = archive.extractfile(member)
            if handle is None:
                continue
            content = handle.read(max_file_bytes + 1)
            total += len(content)
            files[path] = content
    return ArchiveContents(files=files, skipped=skipped, truncated=truncated)
