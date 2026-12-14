"""Print the replayable demo counts. Document text stays in the corpus files."""

from nexus_core.demo.load import load_demo_corpus


def main() -> int:
    corpus = load_demo_corpus()
    print(f"repo={corpus.repo} github={len(corpus.github)} slack={len(corpus.slack)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
