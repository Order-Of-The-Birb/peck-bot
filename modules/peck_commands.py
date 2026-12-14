"""Read-only help for the member-facing slash commands loaded by Peck Bot."""

import json

from discord import app_commands

# Use Discord's description unless the cog leaves it blank or the form needs
# more context. A name here never makes an unloaded command available.
_MEMBER_COMMANDS = {
    "apply": "Apply to PECK with your War Thunder username and optional UTC offset. Ask an officer about alts.",
    "clips upload": "Select a user in the form and attach an MP4, MOV or WebM clip or paste a Medal share link.",
    "convert_to_gif": "Convert an image attachment to a GIF.",
    "download medal": None,
    "ge_to_gjn": "Estimate the GJN value of Golden Eagles.",
    "info": "Show bot latency, uptime and memory usage.",
    "report": "Report a squadron member in a form with their War Thunder name, category and replay URL.",
    "role get": "Request a role. Old timer requires a year in the squadron and a recorded join date.",
    "role remove": "Stop receiving SQB pings.",
    "sqb brackets": None,
    "sqb current_br": None,
    "squad create": "Create a squad voice channel if there are no empty ones.",
    "squad delete": None,
    "top_members": None,
}


def get_peck_commands(tree: app_commands.CommandTree | None) -> dict:
    """List registered commands without invoking callbacks or evaluating user permissions."""
    if tree is None:
        return {"status": "unavailable"}

    commands = []
    for command in tree.walk_commands():
        if not isinstance(command, app_commands.Command) or command.qualified_name not in _MEMBER_COMMANDS:
            continue
        if command.checks or command.default_permissions is not None:
            continue
        if command.parent is not None and command.parent.default_permissions is not None:
            continue

        name = command.qualified_name
        entry: dict = {"name": f"/{name}", "description": _MEMBER_COMMANDS[name] or command.description}
        required = {
            option.display_name: [choice.name for choice in option.choices] or option.type.name
            for option in command.parameters if option.required
        }
        if required:
            entry["required_options"] = required
        # Keep the prompt bounded if a command gains many options or choices.
        if len(json.dumps(entry, ensure_ascii=False)) <= 512:
            commands.append(entry)
    return {"status": "ok", "commands": commands} if commands else {"status": "unavailable"}
