"""Fetch the pinned Mem0 server and dashboard sources."""

import sys
import tarfile
import urllib.request
from pathlib import Path

REVISION = "f1791daa86d469249c9b002f62644d58a1eb96a0"


def main() -> None:
    destination = Path(sys.argv[1]).resolve()
    prefix = f"mem0-{REVISION}/"
    with (
        urllib.request.urlopen(
            f"https://codeload.github.com/mem0ai/mem0/tar.gz/{REVISION}", timeout=120
        ) as response,
        tarfile.open(fileobj=response, mode="r|gz") as archive,
    ):
        for member in archive:
            relative = member.name.removeprefix(prefix)
            if not member.isfile() or not (relative.startswith("server/") or relative == "LICENSE"):
                continue
            target = (destination / relative).resolve()
            if not target.is_relative_to(destination):
                raise ValueError("Invalid archive path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())


if __name__ == "__main__":
    main()
