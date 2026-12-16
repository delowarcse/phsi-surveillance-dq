PY ?= .venv/bin/python

.PHONY: all generate build test clean

all:            ## generate data, build warehouse, run DQ + detection, write bulletin and extracts
	PYTHONPATH=src $(PY) -m phsi.pipeline all

generate:
	PYTHONPATH=src $(PY) -m phsi.pipeline generate

build:
	PYTHONPATH=src $(PY) -m phsi.pipeline build

test:
	$(PY) -m pytest -q

clean:
	rm -rf data/raw/*.csv data/raw/_ground_truth.json data/warehouse/*.db* outputs/figures/*.png outputs/reports/*.html exports/tableau/*.csv exports/public/*.csv
