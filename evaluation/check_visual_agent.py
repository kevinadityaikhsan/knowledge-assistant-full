"""Replays a recorded request to the visual agent alone, run in the API image with `--live`."""

import argparse
import asyncio
import json
from pathlib import Path

from check_visual_answers import REFUSALS, form, offered_ui, recording
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.settings import settings
from knowledge_assistant.visualizations import visual_agent
from knowledge_assistant.visualizations.surfaces import SurfaceRefused


async def replay(request: dict, ui: dict) -> dict:
    """The visual agent's surface for one recorded request, or its refusal, with the refusals."""
    REFUSALS.clear()
    try:
        made = await visual_agent.draw(
            request["brief"],
            ui,
            request["results"],
            request["sources"],
            request["question"],
            request["language"],
            request["current"],
        )
        operations = made.activity["content"]["operations"]
        found = {"status": "drawn", "form": form(operations), "activity": made.activity}
    except SurfaceRefused as reason:
        found = {"status": "refused", "reason": str(reason)}
    return found | {"refused": list(REFUSALS)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="A report of check_visual_answers.py.")
    parser.add_argument("case", help="The id of the case whose request is replayed.")
    parser.add_argument("--live", action="store_true", help="Run billable drawings.")
    parser.add_argument("--alias", help="Another model alias than the one draw() uses.")
    parser.add_argument("--effort", help="Another reasoning effort than the one draw() uses.")
    parser.add_argument("--ui", default="/web-tests", help="The web tests folder with the offer.")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to run billable drawings.")
    text = Path(args.report).read_text(encoding="utf-8")
    result = next(r for r in json.loads(text[text.index("{") :])["results"] if r["id"] == args.case)
    settings.llm_mode = "live"
    if args.alias or args.effort:
        chosen = {"reasoning_effort": args.effort} if args.effort else {}
        visual_agent.chat_model = lambda alias, **options: chat_model(
            args.alias or alias, **options | chosen
        )
    recording()
    ui = offered_ui(Path(args.ui))
    found = [asyncio.run(replay(request, ui)) for request in result["draws"]]
    print(json.dumps({"id": args.case, "replays": found}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
