"""Generate missing local-development secrets without replacing existing credentials."""
from pathlib import Path
import secrets

SERVICES = ("CONTROL", "ORDER", "PAYMENT", "INVENTORY", "SHIPPING")
KEYS = ("POSTGRES_PASSWORD", "KEYCLOAK_PASSWORD", "KEYCLOAK_DB_PASSWORD", "TEMPORAL_PASSWORD", "MIGRATION_PASSWORD",
        *(f"{name}_DB_PASSWORD" for name in SERVICES))


def configure(path: Path) -> None:
    contents = path.read_text() if path.exists() else ""
    lines = contents.splitlines()
    for key in KEYS:
        matches = [i for i, line in enumerate(lines) if line.startswith(key + "=")]
        if not matches:
            lines.append(f"{key}={secrets.token_hex(32)}")
        elif not lines[matches[-1]].partition("=")[2]:
            lines[matches[-1]] += secrets.token_hex(32)
    output = "\n".join(lines) + "\n"
    if output != contents:
        path.write_text(output)


if __name__ == "__main__":
    configure(Path(".env"))
