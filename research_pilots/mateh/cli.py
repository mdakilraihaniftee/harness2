"""MATE-H stage 1 entrypoint dispatch."""

import argparse
import importlib


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "command",
        choices=("audit", "cohort", "collect", "classify", "measure", "analyze", "control"),
    )
    a, rest = p.parse_known_args()
    return importlib.import_module(f"research_pilots.mateh.{a.command}").main(rest)


if __name__ == "__main__":
    raise SystemExit(main())
