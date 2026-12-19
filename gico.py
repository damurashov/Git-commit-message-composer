#!/usr/bin/env python3

import argparse
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile


# ****************************************************************************
# Configuration
# ****************************************************************************

COMMIT_MESSAGE_EDITOR = os.environ.get(
    "VISUAL",
    os.environ.get("EDITOR", "vim")
)

UPDATE_CACHE = False


# ****************************************************************************
# Git
# ****************************************************************************

def git(*args, check=True, capture_output=False):
    return subprocess.run(
        ["git", *args],
        check=check,
        text=True,
        capture_output=capture_output
    )


def get_git_root():
    result = git(
        "rev-parse",
        "--show-toplevel",
        capture_output=True
    )

    return pathlib.Path(result.stdout.strip())


def get_staged_files():
    result = git(
        "diff",
        "--cached",
        "--name-only",
        "-z",
        capture_output=True
    )

    return [
        pathlib.Path(path)
        for path in result.stdout.split("\0")
        if path
    ]


def stash_unstaged():
    previous = git(
        "rev-parse",
        "--verify",
        "refs/stash",
        check=False,
        capture_output=True
    )

    previous_ref = previous.stdout.strip() if previous.returncode == 0 else None

    git("stash", "push", "--keep-index")

    current = git(
        "rev-parse",
        "--verify",
        "refs/stash",
        check=False,
        capture_output=True
    )

    current_ref = current.stdout.strip() if current.returncode == 0 else None

    if current_ref != previous_ref:
        return current_ref

    return None


def restore_worktree(stash_ref):
    if stash_ref is None:
        return

    git(
        "restore",
        f"--source={stash_ref}",
        "--worktree",
        "."
    )


# ****************************************************************************
# User Interface
# ****************************************************************************

def select(options, prompt, option_shortcuts=None):
    if not options:
        raise ValueError("Cannot select from an empty list")

    if option_shortcuts is not None:
        if len(option_shortcuts) != len(options):
            raise ValueError(
                "Number of shortcuts must match number of options"
            )

        shortcuts = {
            shortcut.lower(): index
            for index, shortcut in enumerate(option_shortcuts)
        }

    print(f"\n{prompt}")

    for index, option in enumerate(options):
        if option_shortcuts is None:
            print(f"  [{index}] {option}")
        else:
            print(f"  [{option_shortcuts[index]}] {option}")

    while True:
        value = input("> ").strip()

        if not value:
            continue

        if option_shortcuts is None:
            try:
                index = int(value)

                if 0 <= index < len(options):
                    return index
            except ValueError:
                pass

        else:
            index = shortcuts.get(value.lower())

            if index is not None:
                return index

        print("Invalid selection. Try again.")


def edit_commit_message(initial_message):
    fd, file_path = tempfile.mkstemp(
        prefix="gicocommitmsg_",
        suffix=".txt"
    )

    try:
        with os.fdopen(fd, "w") as f:
            f.write(initial_message)

        subprocess.run(
            [*shlex.split(COMMIT_MESSAGE_EDITOR), file_path],
            check=True
        )

        return pathlib.Path(file_path).read_text().rstrip()

    finally:
        try:
            os.remove(file_path)
        except FileNotFoundError:
            pass


# ****************************************************************************
# Module Cache
# ****************************************************************************

def get_config_directory():
    if sys.platform == "win32":
        base = pathlib.Path(
            os.environ.get("APPDATA", pathlib.Path.home())
        )

    elif sys.platform == "darwin":
        base = pathlib.Path.home() / "Library" / "Application Support"

    else:
        base = pathlib.Path(
            os.environ.get(
                "XDG_CONFIG_HOME",
                pathlib.Path.home() / ".config"
            )
        )

    path = base / "gico"
    path.mkdir(parents=True, exist_ok=True)

    return path


class ModuleCache:

    def __init__(self):
        self.path = get_config_directory() / ".modulecache"
        self.data = {}

        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text())
            except (json.JSONDecodeError, OSError):
                print("Warning: could not load module cache")

    def get(self, path):
        path = pathlib.Path(path).resolve()

        return (
            self.data.get(str(path))
            or self.data.get(str(path.parent))
        )

    def save(self, path, module):
        path = pathlib.Path(path).resolve()

        self.data[str(path)] = module
        self.data[str(path.parent)] = module

        self.path.write_text(
            json.dumps(self.data, indent=4)
        )


# ****************************************************************************
# Module Inference
# ****************************************************************************

def get_file_module(file_path, cache):
    path = pathlib.Path(file_path)

    cached_module = cache.get(path)

    if not UPDATE_CACHE and cached_module is not None:
        return cached_module

    options = list(path.parts)

    if options:
        options[-1] = path.stem

    options = [option for option in options if option]

    if not options:
        module = "core"

    else:
        print(f"\n{path}")

        if cached_module is not None:
            print(f"  [0] {cached_module} (cached)")

        for index, option in enumerate(options, start=1):
            print(f"  [{index}] {option}")

        while True:
            value = input("> ").strip()

            try:
                selected = int(value)

                if selected == 0 and cached_module is not None:
                    module = cached_module
                    break

                if 1 <= selected <= len(options):
                    module = options[selected - 1]
                    break

                print("Invalid selection.")

            except ValueError:
                if value:
                    module = value
                    break

    cache.save(path, module)

    return module


def infer_modules(files):
    cache = ModuleCache()
    modules = set()

    for file_path in files:
        module = get_file_module(file_path, cache)
        modules.add(module)

    return sorted(modules)


# ****************************************************************************
# Commit Type
# ****************************************************************************

def get_commit_type():
    commit_types = [
        "Bug",
        "Impl",
        "Enh",
        "Ref",
        "Prj",
        "Doc",
    ]

    shortcuts = ["b", "i", "e", "r", "p", "d"]

    index = select(
        commit_types,
        "Select commit type",
        option_shortcuts=shortcuts
    )

    return commit_types[index]


# ****************************************************************************
# Commit
# ****************************************************************************

def commit(files, modules, commit_type):
    if not files:
        print("No staged files. Nothing to commit.")
        return

    prefix = f"[{' '.join(modules)}] {commit_type} | "

    message = edit_commit_message(prefix)

    subprocess.run(
        ["git", "commit", "-F", "-"],
        input=message,
        text=True,
        check=True
    )


# ****************************************************************************
# Main
# ****************************************************************************

def main():
    global UPDATE_CACHE

    parser = argparse.ArgumentParser(
        description="Interactive Git commit generator"
    )

    parser.add_argument(
        "--update-cache",
        "-u",
        action="store_true",
        help="Force module selection and update the module cache"
    )

    args = parser.parse_args()
    UPDATE_CACHE = args.update_cache

    root = get_git_root()
    os.chdir(root)

    files = get_staged_files()

    if not files:
        print("No staged files. Nothing to commit.")
        return

    stash_ref = stash_unstaged()

    try:
        # Infer modules from staged files.
        modules = infer_modules(files)

        # One commit type for the entire commit.
        commit_type = get_commit_type()

        # Unstage everything; stage only the selected files.
        git("reset")

        for file_path in files:
            git("add", "--", str(file_path))

        # Generate prefix and let the user edit the complete message.
        commit(files, modules, commit_type)

    finally:
        restore_worktree(stash_ref)


if __name__ == "__main__":
    main()
