.PHONY: install dev test clean css-build css-watch docker-build docker-up docker-down

install:
	python3 -m venv .venv
	.venv/bin/pip install -e .
	npm install

dev:
	.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8500 --reload

test:
	.venv/bin/python -m pytest tests/ -v

clean:
	rm -rf .venv __pycache__ *.pyc node_modules static/css/output.css

css-build:
	npx @tailwindcss/cli -i static/css/style.css -o static/css/output.css

css-watch:
	npx @tailwindcss/cli -i static/css/style.css -o static/css/output.css --watch

docker-build:
	docker build -t livestream-recorder .

docker-up:
	docker compose up -d

docker-down:
	docker compose down
