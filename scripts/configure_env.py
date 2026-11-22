"""Fill missing local settings and generate secrets without printing credentials."""

import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET_NAMES = {
    "JWT_SECRET",
    "FIRST_ADMIN_PASSWORD",
    "MONGO_ROOT_PASSWORD",
    "MONGO_TRINO_PASSWORD",
    "NEO4J_PASSWORD",
    "RUSTFS_SECRET_KEY",
    "POSTGRES_PASSWORD",
    "POSTGRES_LITELLM_PASSWORD",
    "POSTGRES_MLFLOW_PASSWORD",
    "POSTGRES_MEM0_PASSWORD",
    "POSTGRES_SUPERSET_PASSWORD",
    "POSTGRES_SUPERSET_READER_PASSWORD",
    "POSTGRES_TRINO_PASSWORD",
    "GRAFANA_ADMIN_PASSWORD",
    "SUPERSET_SECRET_KEY",
    "SUPERSET_ADMIN_PASSWORD",
    "MLFLOW_CRYPTO_KEK_PASSPHRASE",
    "QDRANT_API_KEY",
    "MEM0_API_KEY",
    "MEM0_JWT_SECRET",
    "MEM0_ADMIN_PASSWORD",
}
# LiteLLM accepts keys that start with sk- only.
KEY_NAMES = {
    "LITELLM_MASTER_KEY",
    "LITELLM_KEY_API",
    "LITELLM_KEY_WORKER",
    "LITELLM_KEY_EVALUATION",
    "LITELLM_KEY_MLFLOW",
}


def generated(name: str) -> str:
    return ("sk-" if name in KEY_NAMES else "") + secrets.token_hex(24)


def configure(path: Path, template: Path) -> None:
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    names = set(re.findall(r"(?m)^([A-Z_][A-Z_0-9]*)=", text))
    lines = []
    for line in template.read_text(encoding="utf-8").splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        name, default = line.split("=", 1)
        if name not in names:
            value = generated(name) if name in SECRET_NAMES | KEY_NAMES else default
            lines.append(f"{name}={value}")
        elif name in SECRET_NAMES | KEY_NAMES:
            text = re.sub(
                rf"(?m)^{name}=[ \t]*(?:\"\"|'')?[ \t]*$",
                f"{name}={generated(name)}",
                text,
            )
    # Credentials stay readable by their owner only, from before the file holds any.
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text("\n".join([text.rstrip(), *lines]).lstrip("\n") + "\n", encoding="utf-8")


if __name__ == "__main__":
    configure(ROOT / ".env", ROOT / ".env.example")
    print("Local configuration ready. Credentials are stored in .env.")
