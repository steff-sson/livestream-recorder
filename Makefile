.PHONY: install dev test clean theme docker-build docker-up docker-down

THEME_URL := https://github.com/steff-sson/weitzelnet-ui/archive/refs/heads/dist.tar.gz

install: theme
	python3 -m venv .venv
	.venv/bin/pip install -e .

dev: theme
	.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8500 --reload

test: theme
	.venv/bin/python -m pytest tests/ -v

# weitzelnet-ui Templates holen (Branch dist, nur v1/templates/*) → theme/weitzelnet/
# theme/ ist gitignored und wird beim Build neu geholt, nicht als npm-Paket.
theme:
	rm -rf theme
	mkdir -p theme/weitzelnet theme/dl
	curl -fsSL $(THEME_URL) -o theme/dist.tar.gz
	tar -xzf theme/dist.tar.gz -C theme/dl
	cp theme/dl/*/v1/templates/*.html theme/weitzelnet/
	rm -rf theme/dl theme/dist.tar.gz
	test -f theme/weitzelnet/base.html && test -f theme/weitzelnet/_components.html

clean:
	rm -rf .venv __pycache__ *.pyc theme

docker-build:
	docker build -t livestream-recorder .

docker-up:
	docker compose up -d

docker-down:
	docker compose down
