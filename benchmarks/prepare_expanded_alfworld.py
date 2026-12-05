"""Reproduce the frozen large-scene ALFWorld selection without any model calls."""

import argparse
import json
import re
import zipfile
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

from .usable_agents import ROOT, write_json

ARCHIVE_SHA = "5df77ea759f2211a4106082839ddbbb790f1ba4e7d097ed732cf453f72aa36cf"
CATEGORIES = ("pick_and_place_simple", "look_at_obj_in_light", "pick_clean_then_place_in_recep",
              "pick_heat_then_place_in_recep", "pick_cool_then_place_in_recep", "pick_two_obj_and_place")
RULE = ("Exclude previous three and Sliced/movable; solvable valid_unseen with walkthrough1..35. "
        "Per type rank PDDL-declared receptacle count descending, object count descending, "
        "walkthrough length descending, member lexical. No action menu is returned. "
        "Selection before candidate runs.")


def prepare(destination):
    cached = ROOT / "runs/bench-inputs/cross-domain/alfworld/json_2.1.3_tw-pddl.zip"
    archive = cached if cached.exists() else destination / "json_2.1.3_tw-pddl.zip"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        url = "https://github.com/alfworld/alfworld/releases/download/0.4.2/json_2.1.3_tw-pddl.zip"
        archive.write_bytes(urlopen(url, timeout=180).read())
    assert sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA
    with zipfile.ZipFile(archive) as bundle:
        games = {name: json.loads(bundle.read(name)) for name in sorted(bundle.namelist())
                 if "/valid_unseen/" in name and name.endswith("/game.tw-pddl")
                 and "Sliced" not in name and "movable" not in name}
        # The previous track chose the first lexical solvable game in these types.
        previous = {next(name for name, game in games.items()
                         if f"/{category}-" in name and game["solvable"])
                    for category in (CATEGORIES[2], CATEGORIES[3], CATEGORIES[5])}
        tasks = []
        for category in CATEGORIES:
            eligible = []
            for name, game in games.items():
                if name in previous or f"/{category}-" not in name or not game["solvable"]:
                    continue
                length = len(game["walkthrough"])
                if not 1 <= length <= 35:
                    continue
                declarations = game["pddl_problem"].split("(:init", 1)[0]
                receptacles = len(re.findall(r"-\s+receptacle\b", declarations))
                objects = len(re.findall(r"-\s+object\b", declarations))
                eligible.append((-receptacles, -objects, -length, name))
            rec, obj, length, member = min(eligible)
            content = bundle.read(member)
            target = destination / "games" / category / "game.tw-pddl"
            tasks.append({"category": category, "member": member, "gamefile": str(target),
                          "reference_actions": -length, "declared_receptacles": -rec,
                          "declared_objects": -obj, "eligible_games": len(eligible),
                          "sha256": sha256(content).hexdigest()})
        selection = {"source": "ALFWorld0.4.2", "track": "no_action_menu_large_scenes",
                     "action_limit": 50, "rule": RULE, "tasks": tasks}
        existing = destination / "selection.json"
        if existing.exists():
            assert json.loads(existing.read_text()) == selection
            assert all(sha256(Path(t["gamefile"]).read_bytes()).hexdigest() == t["sha256"] for t in tasks)
        else:
            for task in tasks:
                path = Path(task["gamefile"])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bundle.read(task["member"]))
            write_json(existing, selection)
    print(json.dumps(selection, indent=2))
    return selection


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "runs/bench-inputs/expanded-eval/alfworld")
    prepare(parser.parse_args().out.resolve())
