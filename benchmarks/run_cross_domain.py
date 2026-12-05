"""Run native agents on cross-domain public benchmark fixtures."""

import argparse

from . import cross_domain as suite
from . import run_usable_agents as agents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("ant-signals", "mini-swe-native", "aider-architect"))
    parser.add_argument("--case", action="append")
    args = parser.parse_args()
    names = args.case or [name for name, case in suite.cases().items()
                          if args.arm != "aider-architect" or case["benchmark"] == "infiagent-dabench"]
    if args.arm == "ant-signals":
        agents.ant(names, suite=suite)
        for name in names:
            suite.grade(args.arm, name)
    else:
        for name in names:
            (agents.mini if args.arm == "mini-swe-native" else agents.aider)(name, suite=suite)
            suite.grade(args.arm, name)


if __name__ == "__main__":
    main()
