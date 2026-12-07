# Common tasks. Everything runs from the repository root with the system python3;
# nothing needs to be installed. Pass extra arguments with ARGS, e.g.
#   make run ARGS="--port 9000"

PYTHON ?= python3
ARGS ?=

.PHONY: help test demo run top doctor app install clean

help:
	@echo "make test     run the unit tests"
	@echo "make demo     start the panel with synthetic demo data"
	@echo "make run      start the panel against your workspace (read-only)"
	@echo "make top      live summary in the terminal"
	@echo "make doctor   check sco, the workspace and the data directory"
	@echo "make app      build dist/SLAI Panel.app (macOS)"
	@echo "make install  build and install into ~/Applications (macOS)"
	@echo "make clean    remove build output and Python caches"

test:
	$(PYTHON) -m unittest discover -s tests

demo:
	$(PYTHON) -m scpanel serve --demo $(ARGS)

run:
	$(PYTHON) -m scpanel serve $(ARGS)

top:
	$(PYTHON) -m scpanel top $(ARGS)

doctor:
	$(PYTHON) -m scpanel doctor $(ARGS)

app:
	macos/build.sh

install:
	macos/install.sh

clean:
	rm -rf dist build
	find . -name .git -prune -o -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -name .git -prune -o -type f \( -name "*.pyc" -o -name "._*" -o -name .DS_Store \) -exec rm -f {} +
