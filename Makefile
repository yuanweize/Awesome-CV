.PHONY: all resume coverletter portfolio cv-portfolio merged init demo clean help validate validate-template status structure-check context context-smoke privacy privacy-tracked pdf-audit bundle-audit portfolio-audit role-audit legacy-audit golden-pack-audit cover-letter-audit test check dify-check dify-package prepare-tex-cache

CC = lualatex
ifeq ($(strip $(VIRTUAL_ENV)),)
ifneq ($(wildcard .venv/bin/python3),)
export PATH := $(CURDIR)/.venv/bin:$(PATH)
PYTHON ?= .venv/bin/python3
endif
endif
PYTHON ?= python3
WORKSPACE_DIR = workspace
CURRENT_DIR = $(WORKSPACE_DIR)/current
BUILD_DIR = $(WORKSPACE_DIR)/build
JD ?=
ROLE ?=
PDF ?= $(BUILD_DIR)/$(AUTHOR)_CV.pdf
MANIFEST ?=
COVER_LETTER ?=
COMPANY ?=
TITLE ?=
CONTEXT_OUTPUT ?= $(BUILD_DIR)/ai-context.generated.md
PYTHONPYCACHEPREFIX ?= /tmp/awesome-cv-pycache
export PYTHONPYCACHEPREFIX

# Keep LuaTeX's generated font/cache files outside the repository. This also
# makes local builds work when the system TeX tree is read-only.
TEX_CACHE_ROOT ?= /tmp
TEXMFVAR ?= $(TEX_CACHE_ROOT)/awesome-cv-texmf
TEXMFCONFIG ?= $(TEX_CACHE_ROOT)/awesome-cv-texconfig
TEXMFCACHE ?= $(TEXMFVAR)
export TEXMFVAR TEXMFCONFIG TEXMFCACHE

# Add src/ to TeX search path so \documentclass{awesome-cv} finds awesome-cv.cls
export TEXINPUTS := src/:.:$(TEXINPUTS)

# Extract and whitelist the author slug before it reaches a shell command.
AUTHOR := $(shell $(PYTHON) tools/author_slug.py $(CURRENT_DIR)/config.tex 2>/dev/null)

#-------------------------------------------------------------------------------
# Main targets
#-------------------------------------------------------------------------------

all: validate resume coverletter merged

validate:
	@$(PYTHON) tools/validate_master_cv.py --strict

validate-template:
	@$(PYTHON) tools/validate_master_cv.py templates/master_cv.yaml.example --strict

status:
	@./cv status

structure-check:
	@./cv structure --strict

context:
	@test -n "$(JD)" || (echo "Usage: make context JD=path/to/job.md [ROLE=systems]" >&2; exit 2)
	@mkdir -p "$(BUILD_DIR)"
	@$(PYTHON) tools/generate_ai_context.py --jd "$(JD)" $(if $(ROLE),--role "$(ROLE)",) --output "$(CONTEXT_OUTPUT)"

context-smoke:
	@output=$$(mktemp "$${TMPDIR:-/tmp}/awesome-cv-context.XXXXXX"); \
	trap 'rm -f "$$output"' EXIT; \
	$(PYTHON) tools/generate_ai_context.py \
		--master templates/master_cv.yaml.example \
		--jd tests/fixtures/systems_job.md \
		--role systems \
		--output "$$output"; \
	grep -q 'project.signalwatch-features' "$$output"; \
	if grep -q 'alex@example.org' "$$output"; then \
		echo "Context smoke test leaked contact data" >&2; exit 1; \
	fi; \
	if grep -q 'private:employment-reference' "$$output"; then \
		echo "Context smoke test leaked a private evidence locator" >&2; exit 1; \
	fi

privacy:
	@$(PYTHON) tools/privacy_check.py

privacy-tracked:
	@$(PYTHON) tools/privacy_check.py --tracked

pdf-audit:
	@$(PYTHON) tools/resume_pdf_audit.py "$(PDF)"

bundle-audit:
	@test -n "$(MANIFEST)" || (echo "Usage: make bundle-audit MANIFEST=meta/applications/<id>/application.yaml" >&2; exit 2)
	@$(PYTHON) tools/application_bundle_audit.py "$(MANIFEST)"

portfolio-audit:
	@$(PYTHON) tools/portfolio_audit.py --strict

role-audit:
	@$(PYTHON) tools/role_audit.py

legacy-audit:
	@$(PYTHON) tools/legacy_cv_audit.py

golden-pack-audit:
	@$(PYTHON) tools/golden_pack_audit.py --strict

cover-letter-audit:
	@test -n "$(COVER_LETTER)" || (echo "Usage: make cover-letter-audit COVER_LETTER=path [COMPANY=name] [TITLE=role]" >&2; exit 2)
	@$(PYTHON) tools/cover_letter_audit.py "$(COVER_LETTER)" $(if $(COMPANY),--company "$(COMPANY)",) $(if $(TITLE),--role "$(TITLE)",)

test:
	@$(PYTHON) -m unittest discover -s tests -v
	@$(PYTHON) -m compileall -q skills/evidence-first-cv/scripts tools tests
	@$(PYTHON) -m compileall -q integrations/dify/plugin/engine integrations/dify/plugin/tools integrations/dify/plugin/provider
	@$(PYTHON) -m py_compile integrations/dify/plugin/main.py integrations/dify/plugin/engine_adapter.py
	@bash -n cv tools/tech-stack-collector/run.sh

check: validate-template structure-check privacy test context-smoke

dify-check:
	@cd integrations/dify/plugin && uv sync --frozen
	@cd integrations/dify/plugin && .venv/bin/python -c 'from dify_plugin.config.config import DifyPluginEnv; from dify_plugin.core.plugin_registration import PluginRegistration; r = PluginRegistration(DifyPluginEnv()); print("Dify plugin OK:", sorted(r.tools_mapping["evidence_first_cv"][2]))'

dify-package:
	@$(PYTHON) tools/package_dify_plugin.py


prepare-tex-cache:
	@mkdir -p "$(TEXMFVAR)/luatex-cache/generic/names" "$(TEXMFCONFIG)"

resume: prepare-tex-cache | $(BUILD_DIR)
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_CV" src/main.tex
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_CV" src/main.tex
	@echo "  -> $(BUILD_DIR)/$(AUTHOR)_CV.pdf"

coverletter: prepare-tex-cache | $(BUILD_DIR)
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_Cover_Letter" src/coverletter.tex
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_Cover_Letter" src/coverletter.tex
	@echo "  -> $(BUILD_DIR)/$(AUTHOR)_Cover_Letter.pdf"

portfolio: prepare-tex-cache | $(BUILD_DIR)
	@test -f "$(CURRENT_DIR)/sections/portfolio.tex" || (echo "Current profile has no portfolio.tex" >&2; exit 2)
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_Technical_Portfolio" src/portfolio.tex
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_Technical_Portfolio" src/portfolio.tex
	@echo "  -> $(BUILD_DIR)/$(AUTHOR)_Technical_Portfolio.pdf"

cv-portfolio: prepare-tex-cache | $(BUILD_DIR)
	@test -f "$(CURRENT_DIR)/sections/portfolio.tex" || (echo "Current profile has no portfolio.tex" >&2; exit 2)
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_CV_Portfolio" src/cv_portfolio.tex
	$(CC) -output-directory="$(BUILD_DIR)" -jobname="$(AUTHOR)_CV_Portfolio" src/cv_portfolio.tex
	@echo "  -> $(BUILD_DIR)/$(AUTHOR)_CV_Portfolio.pdf"

merged: resume coverletter
	@if command -v qpdf >/dev/null 2>&1; then \
		qpdf --empty --pages "$(BUILD_DIR)/$(AUTHOR)_CV.pdf" 1-z "$(BUILD_DIR)/$(AUTHOR)_Cover_Letter.pdf" 1-z -- "$(BUILD_DIR)/$(AUTHOR)_Application.pdf"; \
		echo "  -> $(BUILD_DIR)/$(AUTHOR)_Application.pdf (merged with qpdf)"; \
	elif command -v pdfunite >/dev/null 2>&1; then \
		pdfunite "$(BUILD_DIR)/$(AUTHOR)_CV.pdf" "$(BUILD_DIR)/$(AUTHOR)_Cover_Letter.pdf" "$(BUILD_DIR)/$(AUTHOR)_Application.pdf"; \
		echo "  -> $(BUILD_DIR)/$(AUTHOR)_Application.pdf (merged with pdfunite)"; \
	else \
		echo "  ⚠ qpdf/pdfunite not found, skipping merge (install qpdf or poppler)"; \
	fi

$(BUILD_DIR):
	@mkdir -p "$(BUILD_DIR)"

#-------------------------------------------------------------------------------
# Setup for first-time users
#-------------------------------------------------------------------------------

init:
	@./cv init

demo:
	@./cv demo

#-------------------------------------------------------------------------------
# Cleanup
#-------------------------------------------------------------------------------

clean:
	@$(PYTHON) tools/safe_clean.py --build-dir "$(BUILD_DIR)"

#-------------------------------------------------------------------------------
# Help
#-------------------------------------------------------------------------------

help:
	@echo "Awesome-CV Makefile (Author: $(AUTHOR))"
	@echo ""
	@echo "Targets:"
	@echo "  make init        - Idempotent first-time setup of the ignored private workspace"
	@echo "  make demo        - Build a synthetic CV without reading local Owner data"
	@echo "  make validate    - Validate the private evidence-first master database"
	@echo "  make status      - Report memory, manifests, applications, and profile drift"
	@echo "  make structure-check - Verify stable paths, privacy ignores, templates, and visibility"
	@echo "  make context JD=job.md ROLE=systems - Export evidence-bound AI context"
	@echo "  make context-smoke - Exercise the public JD-to-context workflow"
	@echo "  make privacy     - Check tracked files for private data and secrets"
	@echo "  make privacy-tracked - Check only the public Git-tracked tree"
	@echo "  make pdf-audit PDF=path/to/cv.pdf - Check page use, ATS text/headings, and type-size proxies"
	@echo "  make bundle-audit MANIFEST=meta/applications/<id>/application.yaml - Audit CV + cover letter as one bundle"
	@echo "  make portfolio-audit - Compare private GitHub inventory with governed portfolio memory"
	@echo "  make role-audit   - Report career interests, readiness, and claim coverage"
	@echo "  make legacy-audit - Compare private historical CV wording with governed claims"
	@echo "  make golden-pack-audit - Verify Golden source fingerprints, PDF hashes, and page counts"
	@echo "  make cover-letter-audit COVER_LETTER=path - Warn about length, clichés, placeholders, and PDF pages"
	@echo "  make test        - Run unit and syntax tests"
	@echo "  make check       - Validate template, privacy, and tests"
	@echo "  make dify-check  - Sync the locked Dify SDK and load all plugin tools"
	@echo "  make dify-package - Build and inspect a clean ignored .difypkg archive"
	@echo "  make resume      - Build $(BUILD_DIR)/$(AUTHOR)_CV.pdf"
	@echo "  make coverletter - Build $(BUILD_DIR)/$(AUTHOR)_Cover_Letter.pdf"
	@echo "  make portfolio   - Build a standalone portfolio from the current profile"
	@echo "  make cv-portfolio - Build CV + portfolio with named internal case-study links"
	@echo "  make merged      - Merge Cover Letter + CV into $(BUILD_DIR)/$(AUTHOR)_Application.pdf"
	@echo "  make all         - Build the complete application bundle (CV + cover letter + merged PDF)"
	@echo "  make clean       - Remove all build artifacts"
	@echo "  make help        - Show this help message"
