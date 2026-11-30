"""Run Git for disposable source checkouts with isolated global configuration.

Public-source URLs must not be rewritten by the user's global Git config, even
during lazy blob fetches. Content filters, however, must be identical during
checkout and cleanliness checks. Keep only the global filter definitions, at
global precedence (repository-local definitions must still win).
"""
from __future__ import annotations

import os
import pathlib
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from typing import Iterator


@contextmanager
def source_git_environment(
    args: list[str], *, cwd: pathlib.Path | None = None
) -> Iterator[dict[str, str]]:
    """Isolate repository-local Git variables while retaining content filters.

    Resolve conditional includes in the target repository, honoring XDG and
    home global precedence. Serialize only the global filter settings with Git
    itself; local definitions still win and unrelated URL rewrites cannot leak.
    """
    prefix = args[:2] if args[:1] == ["-C"] else []
    query_env = dict(os.environ)
    local_vars = subprocess.check_output(
        ["git", "rev-parse", "--local-env-vars"], text=True
    ).splitlines()
    for name in local_vars:
        query_env.pop(name, None)
    query = subprocess.run(
        ["git", *prefix, "config", "--includes", "--null", "--show-scope",
         "--get-regexp", r"^filter\."],
        cwd=cwd, env=query_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if query.returncode != 0 and (query.returncode != 1 or query.stderr):
        query.check_returncode()
    env = {**query_env, "GIT_CONFIG_GLOBAL": os.devnull}
    fields = query.stdout.split(b"\0")[:-1]
    entries = [
        entry for scope, entry in zip(fields[::2], fields[1::2], strict=True)
        if scope == b"global"
    ]
    if not entries:
        yield env
        return

    with tempfile.TemporaryDirectory(prefix="source-git-config-") as directory:
        config = pathlib.Path(directory) / "config"
        for entry in entries:
            key, separator, value = entry.partition(b"\n")
            subprocess.run(
                ["git", "config", "--file", str(config), "--add",
                 os.fsdecode(key), os.fsdecode(value) if separator else "true"],
                check=True, env=query_env,
            )
        env["GIT_CONFIG_GLOBAL"] = str(config)
        yield env


def main() -> int:
    def terminate(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    args = sys.argv[1:]
    with source_git_environment(args) as env:
        return subprocess.run(["git", *args], env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
