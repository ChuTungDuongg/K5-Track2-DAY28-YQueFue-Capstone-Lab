MODULES := platform data gateway-models mcp agent observability
FRAGMENTS := $(foreach module,$(MODULES),modules/$(module)/compose.yaml)
AVAILABLE := $(wildcard $(FRAGMENTS))
LOCAL := $(AVAILABLE) $(wildcard modules/front-end/compose.yaml)
ifeq ($(EMBEDDING_BACKEND),modal)
LOCAL += modules/gateway-models/compose.modal.yaml
endif
export EMBEDDING_BACKEND
COMPOSE := docker compose -p vin-day28 -f compose.yaml
FULL := $(COMPOSE) $(addprefix -f ,$(FRAGMENTS))

export MODELS_COMMAND BOOTSTRAP_COMMAND VERIFY_COMMAND ACCEPTANCE_COMMAND LEGAL_COMMAND

CORE := $(COMPOSE) -f modules/platform/compose.yaml

.PHONY: help init-env config config-all core-up test-core demo
help:
	@echo "make demo       Dựng Agent, dữ liệu và giao diện web"
	@echo "make test-integration  Kiểm A/C/F trên project riêng"
	@echo "make sandbox-up / test-sandbox  Dựng hoặc kiểm sandbox độc lập"
	@echo "make models / up / verify / test  Cần lệnh module ghi trong README"
	@echo "make status / stop  Xem trạng thái hoặc dừng, giữ dữ liệu"
	@echo "make core-up     Khởi động Postgres, MinIO và Qdrant"
	@echo "make test-core   Kiểm tra P1 trên project tạm"
	@echo "make init-env    Tạo hoặc bổ sung secret cục bộ"
	@echo "make config      Kiểm tra Compose với các module hiện có"
	@echo "make config-all  Kiểm tra đủ sáu fragment"

init-env:
	python3 modules/platform/scripts/init-env.py

demo: init-env
	bash modules/platform/scripts/demo.sh

config:
	@echo "Fragment còn thiếu: $(filter-out $(AVAILABLE),$(FRAGMENTS))"
	$(COMPOSE) $(addprefix -f ,$(LOCAL)) config --quiet

config-all:
	$(COMPOSE) $(addprefix -f ,$(FRAGMENTS)) config --quiet

core-up: init-env
	$(CORE) up -d --build --wait --wait-timeout 120 postgres minio qdrant
	$(CORE) exec -T minio sh -e < modules/platform/scripts/init-buckets.sh

test-core:
	@bash modules/platform/tests/test-core.sh

.PHONY: sandbox-up test-sandbox models up status stop verify test
sandbox-up: init-env
	bash modules/platform/scripts/prepare-sandbox.sh
	$(CORE) up -d --build --wait --wait-timeout 90 sandbox-runner

test-sandbox:
	bash modules/platform/scripts/prepare-sandbox.sh
	uv run --no-project --python 3.12 --with-requirements modules/platform/sandbox/requirements.txt --with-requirements modules/platform/tests/requirements.txt python -B -m pytest modules/platform/tests/test_sandbox.py -v -p no:cacheprovider

models:
	@test -n "$$MODELS_COMMAND" || { echo "D cần bàn giao MODELS_COMMAND"; exit 2; }
	@bash -euo pipefail -c "$$MODELS_COMMAND"

up: init-env config-all
	@bash modules/platform/scripts/up.sh

status:
	$(COMPOSE) $(addprefix -f ,$(LOCAL)) ps --all

stop:
	$(COMPOSE) $(addprefix -f ,$(LOCAL)) stop

verify: config-all
	@test -n "$$VERIFY_COMMAND" || { echo "Cần VERIFY_COMMAND kiểm CP1–CP6 của các module"; exit 2; }
	bash modules/platform/scripts/verify.sh $(FULL)
	@bash -euo pipefail -c "$$VERIFY_COMMAND"

test:
	@bash modules/platform/scripts/run-acceptance.sh

.PHONY: test-integration
test-integration:
	bash modules/platform/scripts/prepare-sandbox.sh
	uv run --no-project --python 3.12 --with-requirements modules/platform/integration/requirements.txt python -B -m pytest modules/platform/integration/test_local.py -v -s --tb=short -p no:cacheprovider

.PHONY: test-legal
test-legal:
	@bash modules/platform/scripts/run-acceptance.sh legal
