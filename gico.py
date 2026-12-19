#!/usr/bin/env python3

import argparse
import copy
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

OPTION_SEPARATE_MODULE_FILE_PAIRS_BETWEEN_COMMITS = False
OPTION_STEM_MODULE_DETAILS = False
OPTION_NO_MODULE_PREFIX = False
OPTION_KEEP_EXTENSION = False

MODULE_CONTENT_STEM_SYMBOL = "*"

OPTION_FILE_MEDIATED_INPUT_EDITOR = os.environ.get(
    "VISUAL",
    os.environ.get("EDITOR", "vim")
)

OPTION_USE_COMMON_COMMIT_MESSAGE = True
COMMON_COMMIT_MESSAGE = None

OPTION_USE_COMMON_COMMIT_TYPE = True

USE_CACHE = True
OPTION_CONSIDER_FILENAME_MODULE = True
OPTION_CUSTOM_FILE_MODULE = None
OPTION_SAVE_FILE_DIRECTORY_IN_CACHE = True

OPTION_DRY_RUN = False

GIT_COMMIT_MESSAGE_WITH_META_FILE_NAME = ".commitmsg_deleteme"


# ****************************************************************************
# Logging
# ****************************************************************************

def log_debug(message):
    print(f"[DEBUG] {message}", file=sys.stderr)


def log_info(message):
    print(f"[INFO] {message}", file=sys.stderr)


def log_warning(message):
    print(f"[WARNING] {message}", file=sys.stderr)


def log_error(message):
    print(f"[ERROR] {message}", file=sys.stderr)


# ****************************************************************************
# Command Execution
# ****************************************************************************

def execute(command, check=True, capture_output=False):
    log_debug(f"Executing: {shlex.join(command)}")

    return subprocess.run(
        command,
        check=check,
        text=True,
        capture_output=capture_output
    )


def git(*args, check=True, capture_output=False):
    return execute(
        ["git", *args],
        check=check,
        capture_output=capture_output
    )


# ****************************************************************************
# User Input
# ****************************************************************************

def get_input_using_temporary_file(
    initial_content="",
    editor=None
):
    editor = editor or OPTION_FILE_MEDIATED_INPUT_EDITOR

    fd, file_path = tempfile.mkstemp(
        prefix="gicocommitmsg_",
        suffix=".txt"
    )

    try:
        with os.fdopen(fd, "w") as f:
            f.write(initial_content)

        command = shlex.split(editor)
        command.append(file_path)

        subprocess.run(command, check=True)

        return pathlib.Path(file_path).read_text().rstrip()

    finally:
        try:
            os.remove(file_path)
        except FileNotFoundError:
            pass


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


def confirm(prompt):
    while True:
        value = input(f"{prompt} [Y/n] > ").strip().lower()

        if value in ("", "y", "yes"):
            return True

        if value in ("n", "no"):
            return False


# ****************************************************************************
# Git Operations
# ****************************************************************************

_STASH_REF = None


def _git_stash_unstaged_files():
    global _STASH_REF

    if OPTION_DRY_RUN:
        return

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
        _STASH_REF = current_ref


def _git_unstash():
    if OPTION_DRY_RUN or _STASH_REF is None:
        return

    log_info("Restoring unstaged changes")

    git(
        "restore",
        f"--source={_STASH_REF}",
        "--worktree",
        "."
    )


def _git_unstage_all_files():
    if OPTION_DRY_RUN:
        return

    git("reset")


def _git_commit(commit_message):
    with open(GIT_COMMIT_MESSAGE_WITH_META_FILE_NAME, "w") as f:
        f.write(commit_message)

    if OPTION_DRY_RUN:
        return

    try:
        git(
            "commit",
            "--file",
            GIT_COMMIT_MESSAGE_WITH_META_FILE_NAME
        )
    finally:
        try:
            os.remove(GIT_COMMIT_MESSAGE_WITH_META_FILE_NAME)
        except FileNotFoundError:
            pass


def _git_get_staged_files():
    """
    Returns staged file paths.

    Rename operations return both the original and new paths.
    """

    result = git(
        "diff",
        "--cached",
        "--name-status",
        "-z",
        "--find-renames",
        capture_output=True
    )

    entries = result.stdout.split("\0")
    entries = [entry for entry in entries if entry]

    files = []
    index = 0

    while index < len(entries):
        status = entries[index]
        index += 1

        if status.startswith(("R", "C")):
            old_path = entries[index]
            new_path = entries[index + 1]
            index += 2

            files.append((old_path, new_path))

        else:
            file_path = entries[index]
            index += 1

            files.append((file_path, None))

    return files


# ****************************************************************************
# Data Structures
# ****************************************************************************

class File:

    def __init__(self, module, full_path, commit_type):
        self.module = module
        self.full_path = full_path
        self.commit_type = commit_type

    def get_representation(self):
        path = pathlib.Path(self.full_path)

        if OPTION_KEEP_EXTENSION:
            return path.name

        return path.stem


class Staged:

    def __init__(self):
        self._module_map = {}

    def add_file(self, module, file_path, commit_type):
        file = File(module, file_path, commit_type)

        if module not in self._module_map:
            self._module_map[module] = []

        self._module_map[module].append(file)

    def get_module_map(self):
        return self._module_map


class CommitContent:

    def __init__(self):
        self._modulemap = {}

    def add_file(self, module_name, file):
        if module_name not in self._modulemap:
            self._modulemap[module_name] = []

        self._modulemap[module_name].append(file)

    def get_module_map(self):
        return self._modulemap

    def is_empty(self):
        return len(self._modulemap) == 0


# ****************************************************************************
# Commit Message Formatting
# ****************************************************************************

class FormattingStrategy:

    def format_commit_content(self, commit_content):
        module_map = commit_content.get_module_map()

        commit_message = "["
        commit_types = set()

        for index, (module_name, files) in enumerate(module_map.items()):

            if index:
                commit_message += " "

            if not OPTION_NO_MODULE_PREFIX:
                commit_message += module_name + ":"

            if OPTION_STEM_MODULE_DETAILS:
                commit_message += MODULE_CONTENT_STEM_SYMBOL

            else:
                representations = sorted({
                    file.get_representation()
                    for file in files
                })

                separator = " " if OPTION_NO_MODULE_PREFIX else ","

                commit_message += separator.join(representations)

            commit_types.update(file.commit_type for file in files)

        commit_message += "] "
        commit_message += " ".join(sorted(commit_types))
        commit_message += " | "

        return commit_message


class StemNoGlobFormattingStrategy:

    def format_commit_content(self, commit_content):
        module_map = commit_content.get_module_map()

        commit_message = "["
        commit_types = set()

        for index, (module_name, files) in enumerate(module_map.items()):

            if index:
                commit_message += " "

            if not OPTION_NO_MODULE_PREFIX:
                commit_message += module_name

                if not OPTION_STEM_MODULE_DETAILS:
                    commit_message += ":"

            if not OPTION_STEM_MODULE_DETAILS:
                representations = sorted({
                    file.get_representation()
                    for file in files
                })

                separator = " " if OPTION_NO_MODULE_PREFIX else ","

                commit_message += separator.join(representations)

            commit_types.update(file.commit_type for file in files)

        commit_message += "] "
        commit_message += " ".join(sorted(commit_types))
        commit_message += " | "

        return commit_message


# ****************************************************************************
# Commit Execution
# ****************************************************************************

class Execution:
    """
    Executes sequential commits.
    """

    def __init__(self, staged):
        self._module_map = staged.get_module_map()
        self._commit_queue = []

        self._formatting_strategy = StemNoGlobFormattingStrategy()

    def _add_commit(self, commit_content):
        self._commit_queue.append(copy.copy(commit_content))

    def execute_commit(self, commit_content):
        if commit_content.is_empty():
            log_warning("Empty commit, skipping")
            return

        commit_message = self._formatting_strategy.format_commit_content(
            commit_content
        )

        for files in commit_content.get_module_map().values():
            for file in files:

                if OPTION_DRY_RUN:
                    continue

                log_debug(f"Adding file {file.full_path}")

                git("add", "--", file.full_path)

        if OPTION_USE_COMMON_COMMIT_MESSAGE:
            _git_commit(
                f"{commit_message}{COMMON_COMMIT_MESSAGE}"
            )

        else:
            message = get_input_using_temporary_file(
                initial_content=commit_message
            )

            if not OPTION_DRY_RUN:
                _git_commit(message)

    def _build_commit_queue(self):
        log_info("Building commit queue")

        commit_content = CommitContent()

        should_commit_after_file = (
            OPTION_SEPARATE_MODULE_FILE_PAIRS_BETWEEN_COMMITS
            and not OPTION_STEM_MODULE_DETAILS
        )

        should_commit_after_module = (
            OPTION_SEPARATE_MODULE_FILE_PAIRS_BETWEEN_COMMITS
            and OPTION_STEM_MODULE_DETAILS
        )

        for module_name in self._module_map:

            for file in self._module_map[module_name]:

                commit_content.add_file(module_name, file)

                if should_commit_after_file:
                    self._add_commit(commit_content)
                    commit_content = CommitContent()

            if should_commit_after_module and not commit_content.is_empty():
                self._add_commit(commit_content)
                commit_content = CommitContent()

        self._add_commit(commit_content)

    def _execute_commit_queue(self):
        log_info("Executing commit queue")

        for commit_content in self._commit_queue:
            self.execute_commit(commit_content)

    def run(self):
        self._build_commit_queue()
        self._execute_commit_queue()


# ****************************************************************************
# Module Cache
# ****************************************************************************

def get_config_directory():
    """
    Returns the platform-specific configuration directory.
    """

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
        self._path = get_config_directory() / ".modulecache"
        self._data = {}

        if self._path.exists():
            try:
                self._data = json.loads(self._path.read_text())
            except (json.JSONDecodeError, OSError):
                log_warning("Could not load module cache")

    def get_field(self, key):
        return self._data.get(key)

    def set_field(self, key, value):
        self._data[key] = value

    def sync(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)

        self._path.write_text(
            json.dumps(self._data, indent=4)
        )

    def try_get_entry(self, path):
        path = pathlib.Path(path).resolve()

        entry = self.get_field(str(path))

        if entry is None:
            entry = self.get_field(str(path.parent))

        return entry

    def save_entry(self, path, value):
        path = pathlib.Path(path).resolve()

        self.set_field(str(path), value)

        if OPTION_SAVE_FILE_DIRECTORY_IN_CACHE:
            self.set_field(str(path.parent), value)

        self.sync()


# ****************************************************************************
# Module Selection
# ****************************************************************************

def _cli_get_file_module(file_path):
    options = list(pathlib.Path(file_path).parts)

    cache = ModuleCache()

    if OPTION_CUSTOM_FILE_MODULE is not None:
        value = OPTION_CUSTOM_FILE_MODULE
        cache.save_entry(file_path, value)
        return value

    if USE_CACHE:
        value = cache.try_get_entry(file_path)

        if value is not None:
            return value

    if not OPTION_CONSIDER_FILENAME_MODULE:
        options = options[:-1]

    else:
        options[-1] = options[-1].split(".")[0]

    options = list(filter(len, options))

    if not options:
        selected_option = "core"

    else:
        options.append("CUSTOM")

        option_id = select(options, file_path)

        if option_id == len(options) - 1:

            while True:
                selected_option = input("enter module name > ").strip()

                if not selected_option:
                    continue

                if confirm(f'the name is "{selected_option}"'):
                    break

        else:
            selected_option = options[option_id]

    cache.save_entry(file_path, selected_option)

    return selected_option


# ****************************************************************************
# Commit Type Selection
# ****************************************************************************

def _cli_get_commit_type(file_name=""):

    commit_types = [
        "Bug",
        "Impl",
        "Enh",
        "Ref",
        "Prj",
        "Doc",
    ]

    selected_id = select(
        commit_types,
        f"Select commit type {file_name}",
        option_shortcuts=["b", "i", "e", "r", "p", "d"]
    )

    return commit_types[selected_id][4:]


# ****************************************************************************
# Argument Parsing
# ****************************************************************************

def _parse_arguments():

    global OPTION_SEPARATE_MODULE_FILE_PAIRS_BETWEEN_COMMITS
    global OPTION_STEM_MODULE_DETAILS
    global OPTION_NO_MODULE_PREFIX
    global OPTION_KEEP_EXTENSION
    global OPTION_USE_COMMON_COMMIT_MESSAGE
    global OPTION_USE_COMMON_COMMIT_TYPE
    global USE_CACHE
    global OPTION_CUSTOM_FILE_MODULE
    global OPTION_DRY_RUN

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--sep",
        action="store_true",
        help="Push each dir:module pair as a separate commit under the same name"
    )

    parser.add_argument(
        "--nostem",
        action="store_true",
        help="Enumerate module components instead of using a stem"
    )

    parser.add_argument(
        "--ext",
        action="store_true",
        help="Keep file extensions"
    )

    parser.add_argument(
        "--nop",
        action="store_true",
        help="Do not use module prefixes"
    )

    parser.add_argument(
        "--mes",
        action="store_false",
        help="Use a separate commit message for each commit"
    )

    parser.add_argument(
        "--typ",
        action="store_false",
        help="Use an individual commit type for each file"
    )

    parser.add_argument(
        "--nomodcache",
        "-n",
        action="store_true",
        help="Do not use cache when determining a file's module"
    )

    parser.add_argument(
        "--mod",
        "-m",
        type=str,
        default=None,
        help="Custom module name"
    )

    parser.add_argument(
        "--dry",
        "-d",
        action="store_true",
        help="Do not change index or commit"
    )

    args = parser.parse_args()

    OPTION_SEPARATE_MODULE_FILE_PAIRS_BETWEEN_COMMITS = args.sep
    OPTION_STEM_MODULE_DETAILS = not args.nostem
    OPTION_KEEP_EXTENSION = args.ext

    OPTION_USE_COMMON_COMMIT_MESSAGE = args.mes
    OPTION_USE_COMMON_COMMIT_TYPE = args.typ

    OPTION_NO_MODULE_PREFIX = args.nop

    USE_CACHE = not args.nomodcache
    OPTION_CUSTOM_FILE_MODULE = args.mod

    OPTION_DRY_RUN = args.dry

    return args


# ****************************************************************************
# Main
# ****************************************************************************

def main():

    global COMMON_COMMIT_MESSAGE

    _parse_arguments()

    # Find repository root.
    result = git(
        "rev-parse",
        "--show-toplevel",
        capture_output=True
    )

    os.chdir(result.stdout.strip())

    # Stash unstaged changes, preserving the index.
    _git_stash_unstaged_files()

    try:

        staged = Staged()

        if OPTION_USE_COMMON_COMMIT_TYPE:
            commit_type = _cli_get_commit_type()

        if OPTION_USE_COMMON_COMMIT_MESSAGE:
            COMMON_COMMIT_MESSAGE = get_input_using_temporary_file(
                initial_content="Erase this, and type in your commit message"
            )

        staged_files = _git_get_staged_files()

        log_debug(f"Staged files: {staged_files}")

        for file_path, new_path in staged_files:

            if not OPTION_USE_COMMON_COMMIT_TYPE:
                commit_type = _cli_get_commit_type(file_path)

            module = _cli_get_file_module(file_path)

            staged.add_file(
                module,
                file_path,
                commit_type
            )

            if new_path:
                staged.add_file(
                    module,
                    new_path,
                    commit_type
                )

        # Each file will be staged separately during commit execution.
        _git_unstage_all_files()

        execution = Execution(staged)
        execution.run()

    finally:

        _git_unstash()

        try:
            os.remove(GIT_COMMIT_MESSAGE_WITH_META_FILE_NAME)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main()
