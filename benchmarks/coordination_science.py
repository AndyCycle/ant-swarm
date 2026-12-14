"""Run inside the pinned ScienceWorld image, before any model sees a new variation."""

import json
import sys

from scienceworld import ScienceWorldEnv


def validate(task, variation):
    env = ScienceWorldEnv(envStepLimit=200)
    try:
        env.load(task, variation, "", generateGoldPath=True)
        actions = env.get_gold_action_sequence()
    finally:
        env.close()
    trials = []
    for _ in range(2):
        env = ScienceWorldEnv(envStepLimit=200)
        try:
            env.load(task, variation, "", generateGoldPath=False)
            env.reset()
            instruction = env.taskdescription()
            for action in actions[:200]:
                _, _, done, _ = env.step(action)
                if done:
                    break
            trials.append(bool(env.server.getCompleted()) and float(env.server.getScore()) == 1.0)
        finally:
            env.close()
    return dict(instruction=instruction, passed=all(trials), reference_runs=trials)


if __name__ == "__main__":
    print("VALIDATION=" + json.dumps(validate(sys.argv[1], int(sys.argv[2]))), flush=True)
