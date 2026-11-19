PYTHON ?= python3.11
VENV ?= .venv
PIP := $(VENV)/bin/pip
PY := $(VENV)/bin/python

.PHONY: install install-dev test coverage lint format format-check typecheck swift-check dependency-drift source-hygiene desktop-js check ci run-runtime run-api cli install-global install-global-path install-global-force install-global-force-path verify-global uninstall-global verify-live verify-voice

install:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install -e .

install-dev:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install -e '.[dev]' -c constraints-dev.txt

test:
	$(PY) -m pytest

coverage:
	$(PY) -m pytest --cov=april_common --cov=services --cov=agents --cov=skills --cov=apps --cov-report=term-missing --cov-fail-under=85

lint:
	$(PY) -m ruff check .

format:
	$(PY) -m ruff format .

format-check:
	$(PY) -m ruff format --check .

typecheck:
	$(PY) -m mypy april_common apps services agents skills

swift-check:
	@if [ "$$(uname -s)" != "Darwin" ]; then \
		echo "Skipping Swift typecheck: macOS with xcrun is required."; \
	else \
		cache="$$(mktemp -d)"; \
		trap 'rm -rf "$$cache"' EXIT; \
		xcrun swiftc -typecheck -module-cache-path "$$cache" -O \
			-target "$$(uname -m)-apple-macosx13.0" \
			-framework AVFoundation -framework Speech \
			apps/desktop/APRILWakeHelper.swift; \
	fi

verify-live:
	APRIL_VERIFY_BRANCH=$$(git branch --show-current) APRIL_VERIFY_VOICE=$(VOICE) $(PY) scripts/verify_live.py

verify-voice:
	APRIL_VERIFY_VOICE=1 $(PY) scripts/verify_live.py --voice-only

dependency-drift:
	$(PYTHON) scripts/check_dependency_drift.py

source-hygiene:
	$(PYTHON) scripts/check_source_hygiene.py

desktop-js:
	@set -e; \
	if command -v node >/dev/null 2>&1; then \
		node tests/js/desktop_token_bridge.test.cjs; \
		node tests/js/desktop_dashboard.test.cjs; \
		node tests/js/desktop_adapters.test.cjs; \
		node tests/js/assistant_shell.test.cjs; \
		node tests/js/native_desktop.test.cjs; \
		node tests/js/airpods_handsfree.test.cjs; \
		node tests/js/voice_commands.test.cjs; \
		node tests/js/conversation_controller.test.cjs; \
		node tests/js/speech_stream.test.cjs; \
		node tests/js/chatgpt_model_settings.test.cjs; \
		node tests/js/brain_settings.test.cjs; \
		node tests/js/brain_projects_usage.test.cjs; \
		node tests/js/github_settings.test.cjs; \
		node tests/js/brain_run_card.test.cjs; \
		node tests/js/workflow_ui.test.cjs; \
		node --check apps/desktop/web/classic/app.js; \
		node --check apps/desktop/web/classic/developer.js; \
		for f in apps/desktop/web/*.js apps/cloud_web/*.js; do node --check "$$f"; done; \
	else \
		echo "Skipping desktop JS checks: node not found."; \
	fi

# Mirror the important CI quality gates: lint, format check, type check, tests.
check: lint format-check typecheck test

# Full CI-equivalent gate, including compile, regular pytest, coverage threshold,
# ResourceWarning-visible pytest, config validation, fake verification, and
# desktop static checks when Node is available locally.
ci: dependency-drift source-hygiene lint format-check typecheck desktop-js
	$(PY) -m compileall -q april_common apps services agents skills tests
	$(PY) -m pytest -q -ra
	$(PY) -m pytest --cov=april_common --cov=apps --cov=services --cov=agents --cov=skills --cov-report=term-missing --cov-fail-under=85
	$(PY) -W default::ResourceWarning -m pytest -q -ra
	$(PY) -m apps.runner.main april config validate
	APRIL_RUNTIME_BACKEND=fake $(PY) -m apps.runner.main april verify --fake --development-unsandboxed-override

run-runtime:
	$(PY) -m services.april_runtime.server

run-api:
	$(PY) -m services.api.server

cli:
	$(PY) -m apps.cli.main

install-global:
	bash scripts/install_run_april.sh

install-global-path:
	bash scripts/install_run_april.sh --add-to-path

install-global-force:
	bash scripts/install_run_april.sh --force

install-global-force-path:
	bash scripts/install_run_april.sh --force --add-to-path

verify-global:
	"$(HOME)/.local/bin/run" april status

uninstall-global:
	bash scripts/uninstall_run_april.sh
