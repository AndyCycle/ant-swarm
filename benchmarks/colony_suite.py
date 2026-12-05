"""The same frozen 48 tasks, with the same original independent scoring."""

from . import dec05_suite, further_suite


def cases():
    catalog = {**{n: c for n, c in further_suite.cases().items() if not n.startswith("legacy-")},
               **dec05_suite.cases()}
    return {name: {**case, "terminal_timeout": case.get("terminal_timeout", 60)}
            for name, case in catalog.items()}


def owner(name):
    return dec05_suite if name in dec05_suite.cases() else further_suite


def start(arm, name):
    return owner(name).start(arm, name)


def grade(arm, name):
    return owner(name).grade(arm, name)
