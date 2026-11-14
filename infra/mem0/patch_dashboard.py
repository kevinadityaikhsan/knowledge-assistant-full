"""Connect the pinned dashboard's authentication controls to the local services."""

from pathlib import Path


def main() -> None:
    path = Path("src/utils/api.ts")
    text = path.read_text()
    old = "if (error.response?.status === 401) {"
    new = 'if (error.response?.status === 401 && !error.config?.url?.startsWith("/auth/")) {'
    if text.count(old) != 1:
        raise RuntimeError("Unexpected dashboard authentication handler")
    path.write_text(text.replace(old, new))
    path = Path("src/app/(auth)/login/login-form.tsx")
    text = path.read_text()
    old = "make reset-admin-password EMAIL=<your-email> PASSWORD=<new-password>"
    new = (
        "docker compose exec -e EMAIL=<your-email> -e PASSWORD=<new-password> "
        "mem0 python scripts/reset_admin_password.py"
    )
    if text.count(old) != 1:
        raise RuntimeError("Unexpected dashboard password reset command")
    path.write_text(text.replace(old, new))
    path = Path("src/app/(root)/dashboard/memories/page.tsx")
    text = path.read_text()
    start = text.index("          <pre className=")
    end = text.index("        </EmptyState>", start)
    text = text[:start] + text[end:]
    text = text.replace('  const apiUrl = process.env.NEXT_PUBLIC_API_URL || "";\n', "")
    text = text.replace(
        "Create your first memory by sending a POST /memories request.",
        "Save memories on Knowledge Assistant's Saved memories page or through chat.",
    ).replace(
        "This memory will be permanently removed. This cannot be undone.",
        "This memory will no longer be recalled. Chat text and internal history remain stored.",
    )
    path.write_text(text)


if __name__ == "__main__":
    main()
