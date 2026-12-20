"""Receipt checks for selected repository tasks. Never execute command text."""
import json
from pathlib import PurePosixPath
import re
import shlex


def argv(command):
    """Only recognize simple invocations, optionally wrapped by the runtime shell."""
    if not isinstance(command, str) or not command.strip() or len(command) > 4096:
        return ()
    for depth in range(2):
        if any(ch in command for ch in ("\n", "\r", "\x00", "[redacted]")):
            return ()
        try:
            words = shlex.split(command)
        except ValueError:
            return ()
        if not words:
            return ()
        exe = PurePosixPath(words[0]).name
        if not depth and exe in {"sh", "bash", "zsh"} and len(words) == 3 and words[1] in {"-lc", "-c"}:
            command = words[2]
            continue
        if re.search(r"[&;|`<>$()]", command):
            return ()
        if any(word.split("=")[0] in {"--help", "-h", "--version", "--collect-only", "--co",
                                     "--dry-run", "--list", "--listTests", "--no-run", "--skip-tests",
                                     "--passWithNoTests", "-DskipTests"} for word in words):
            return ()
        return tuple(words)
    return ()


def check_kind(words):
    if not words:
        return None
    name = PurePosixPath(words[0]).name
    args = words[1:]
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", name) and args[:2] in (("-m", "pytest"), ("-m", "unittest")):
        return "test"
    if (name in {"pytest", "pytest-3", "jest", "vitest", "mocha", "rspec", "phpunit", "tox"}
            or (name in {"go", "cargo", "swift", "dotnet", "mvn", "mvnw", "gradle", "gradlew", "flutter"}
                and args[:1] == ("test",)) or (name == "node" and "--test" in args)):
        return "test"
    if name == "npx" and args:
        target = args[1:] if args[0] == "--no-install" else args
        if target[:1] in (("jest",), ("vitest",), ("tsc",)):
            return check_kind(target)
    if name in {"npm", "pnpm", "yarn", "bun", "make", "cargo", "swift", "go", "dotnet", "gradle", "gradlew", "flutter"}:
        if args[:1] in (("run",), ("run-script",)):
            args = args[1:]
        target = args[0].split(":")[0] if args else ""
        return {"test": "test", "tests": "test", "build": "build", "lint": "lint",
                "check": "check", "verify": "check", "typecheck": "typecheck"}.get(target)
    if name in {"eslint", "flake8", "pylint"} or name == "ruff" and args[:1] == ("check",):
        return "lint"
    if name in {"mypy", "pyright"} or name == "tsc" and "--noEmit" in args:
        return "typecheck"
    if name == "xcodebuild":
        return "test" if "test" in args else "build" if "build" in args else None
    if name in {"sh", "bash"} and args and PurePosixPath(args[0]).name == "verify.sh":
        return "test"
    if name == "check.sh":
        return "check"
    if name in {"test.sh", "run_tests.sh", "verify.sh"}:
        return "test"
    return None


_PATTERNS = {
    "test": r"\b(?:tests?|testing|retest|pytest|unittest|jest|vitest|test suite)\b",
    "build": r"\b(?:build|rebuild|compile)\b",
    "lint": r"\b(?:lint|linting|eslint|flake8)\b",
    "typecheck": r"\b(?:type[- ]?check|mypy|pyright)\b",
    "check": r"\b(?:run|rerun|pass|execute)\b.{0,48}\b(?:check|checks|verification|verify\.sh)\b",
}


class Evidence:
    def __init__(self, task):
        self.passed = set()
        self.commands = set()
        self.changed = 0
        self.required = set()
        self.exact = set()
        for clause in re.split(r"[.?!;\n](?=\s|$)|,?\s+(?:but|then)\s+", task, flags=re.I):
            # Do not count a prerequisite stated as a condition as a second
            # order to test a different repository.
            clause = re.split(r"\s+(?:if|after|once|provided that)\s+", clause, 1, flags=re.I)[0]
            clause = re.sub(r"\b(?:don't|do not|skip|without|no need to)\s+(?:run |running )?"
                            r"(?:any |the )?(?:tests?|build|lint|checks?|pytest|unittest)\b", "", clause, flags=re.I)
            for command in re.findall(r"`([^`\n]{1,500})`", clause):
                tokens = argv(command)
                if check_kind(tokens):
                    self.exact.add(tokens)
                    self.required.add(check_kind(tokens))
            if not re.search(r"\b(?:run|rerun|execute|verify|validate|test|retest|build|rebuild|compile|lint|typecheck|"
                             r"pass|passed|passes|passing|confirm|check|ensure|fix|repair|implement|pytest|unittest|jest|vitest)\b",
                             clause, re.I):
                continue
            for kind, pattern in _PATTERNS.items():
                if re.search(pattern, clause, re.I):
                    self.required.add(kind)
        if len(self.required) > 1:
            self.required.discard("check")

    def invalidate(self):
        self.changed += 1
        self.passed.clear()
        self.commands.clear()

    def observe(self, command, ok, output=None):
        words = argv(command)
        kind = check_kind(words)
        if kind == "test" and isinstance(output, str) and re.search(
                r"\b(?:ran 0 tests?|0 tests? collected|no tests? (?:ran|found|collected))\b", output[-8000:], re.I):
            self.passed.discard(kind)
            self.commands.discard(words)
            return
        if words and ok:
            if kind:
                self.passed.add(kind)
            if words in self.exact:
                self.commands.add(words)
            if kind:
                self.passed.add("check")

    def summary(self):
        missing = sorted(self.required - self.passed)
        if self.exact - self.commands:
            missing.append("exact requested command")
        return {"requested_checks": sorted(self.required), "passed_checks": sorted(self.passed),
                "missing_checks": missing, "file_changes_observed": self.changed,
                "test_command_passed": "test" in self.passed, "tests_verified": False}


def may_repair(command, directory, workspace):
    from verification_loop import repeatable_check
    tokens = argv(command)
    if not tokens or not check_kind(tokens) or not repeatable_check(shlex.join(tokens)):
        return False
    if directory:
        path = PurePosixPath(directory)
        if ".." in path.parts or not path.is_relative_to(workspace):
            return False
    return True


def missing_plan_checks(step, receipts):
    """Only the local runtime emits command evidence. Tool text is untrusted."""
    description = step["title"] + ". " + step["acceptance"]
    required = Evidence(description)
    # A descriptive plan such as "build a budget" does not request a compiler.
    if not re.search(r"\b(?:run|rerun|execute|pass|passed|passes|passing|succeed|retest|pytest|unittest|verify\.sh)\b", description, re.I):
        return []
    if not required.required:
        return []
    for row in receipts:
        if row["kind"] not in ("execution", "code_projects") or row["status"] != "complete":
            continue
        try:
            value = json.loads(row["evidence"])
        except (ValueError, TypeError):
            continue
        if not isinstance(value, dict) or value.get("kind") != "tool" or value.get("phase") != "completed":
            continue
        item = value.get("item")
        if (not isinstance(item, dict) or item.get("type") != "commandExecution"
                or type(item.get("exitCode")) is not int or item["exitCode"] != 0
                or item.get("status") not in (None, "completed")):
            continue
        required.observe(item.get("command"), True, item.get("aggregatedOutput"))
    return required.summary()["missing_checks"]
