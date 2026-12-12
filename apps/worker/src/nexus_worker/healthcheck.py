"""Exit 0 when the worker has refreshed its Redis health key recently.

Usage: ``python -m nexus_worker.healthcheck``
"""

from arq.worker import check_health

from nexus_worker.settings import worker_settings


def main() -> None:
    raise SystemExit(check_health(worker_settings()))


if __name__ == "__main__":
    main()
