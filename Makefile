.PHONY: install dev test clean

install:
	python3 -m venv .venv
	.venv/bin/pip install -e .

dev:
	.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8500 --reload

test:
	.venv/bin/python -m pytest tests/ -v

clean:
	rm -rf .venv __pycache__ *.pyc
