"""Local configuration preserves credentials and is repeatable."""

import os
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from configure_env import configure


def main() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        path, template = root / ".env", root / ".env.example"
        template.write_text(
            "OPENAI_API_KEY=\nJWT_SECRET=\nLITELLM_KEY_API=\nCOOKIE_SECURE=false\n"
        )
        path.write_text("OPENAI_API_KEY=existing-key\nJWT_SECRET=  \n# keep comment\n")
        configure(path, template)
        first = path.read_text()
        assert "OPENAI_API_KEY=existing-key\n" in first
        assert "# keep comment\n" in first
        assert "COOKIE_SECURE=false\n" in first
        secret = next(
            line.split("=", 1)[1]
            for line in first.splitlines()
            if line.startswith("JWT_")
        )
        assert len(secret) == 48
        key = next(line for line in first.splitlines() if line.startswith("LITELLM_"))
        assert key.startswith("LITELLM_KEY_API=sk-") and len(key) == 19 + 48
        configure(path, template)
        assert path.read_text() == first
        if os.name == "posix":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
        path.write_text('JWT_SECRET=""\n')
        configure(path, template)
        assert 'JWT_SECRET=""' not in path.read_text()
    print("Local configuration checks passed.")


if __name__ == "__main__":
    main()
