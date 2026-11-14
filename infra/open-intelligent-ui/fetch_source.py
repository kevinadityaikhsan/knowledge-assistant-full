"""Fetch OpenIntelligentUI's pinned agent design skills."""

import sys
import tarfile
import urllib.request
from pathlib import Path

REVISION = "8391a94c1c3939c679e40ddd7bfc08a9ef690e70"


def main() -> None:
    destination = Path(sys.argv[1]).resolve()
    files = {
        "apps/mcp/src/skills.ts": "src/upstream/skills.ts",
        "apps/agent/skills/master-playbook/SKILL.md": "skills/master-agent-playbook.txt",
        "apps/agent/skills/advanced-visualization/SKILL.md": "skills/agent-skills-vol2.txt",
        "apps/agent/skills/svg-diagrams/SKILL.md": "skills/svg-diagram-skill.txt",
        "LICENSE": "LICENSE.upstream",
    }
    prefix = f"OpenIntelligentUI-{REVISION}/"
    with (
        urllib.request.urlopen(
            f"https://codeload.github.com/CopilotKit/OpenIntelligentUI/tar.gz/{REVISION}",
            timeout=120,
        ) as response,
        tarfile.open(fileobj=response, mode="r|gz") as archive,
    ):
        for member in archive:
            relative = member.name.removeprefix(prefix)
            name = files.get(relative)
            if name is None or not member.isfile():
                continue
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = archive.extractfile(member).read()
            target.write_bytes(data)
    if not all((destination / name).is_file() for name in files.values()):
        raise ValueError("The upstream generative UI resources are incomplete")


if __name__ == "__main__":
    main()
