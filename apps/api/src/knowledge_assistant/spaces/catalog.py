"""The fixed knowledge spaces. A user's department is one of these ids."""

from typing import Literal

SpaceId = Literal["finance", "hr", "marketing"]

SPACES: dict[str, dict[str, str]] = {
    "finance": {"name": "Finance", "description": "Finance policies, procedures and forms"},
    "hr": {"name": "HR", "description": "HR policies, benefits and onboarding"},
    "marketing": {"name": "Marketing", "description": "Brand guidelines, campaigns and playbooks"},
}
