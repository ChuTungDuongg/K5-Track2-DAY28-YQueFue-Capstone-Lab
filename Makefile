.DEFAULT_GOAL := help

MODULES := platform data gateway-models mcp agent observability
FRAGMENTS := $(foreach module,$(MODULES),modules/$(module)/compose.yaml)
AVAILABLE := $(wildcard $(FRAGMENTS))
LOCAL := $(AVAILABLE) $(wildcard modules/front-end/compose.yaml)
ifeq ($(EMBEDDING_BACKEND),modal)
LOCAL += modules/gateway-models/compose.modal.yaml
endif
export EMBEDDING_BACKEND
PROJECT ?= vin-day28
COMPOSE := docker compose -p $(PROJECT) -f compose.yaml
FULL := $(COMPOSE) $(addprefix -f ,$(FRAGMENTS))
ifneq ($(PROJECT),vin-day28)
export COMPOSE_ENV_FILES := .env.$(PROJECT)
ISOLATED := -f modules/platform/integration/compose.acceptance.yaml -f modules/platform/integration/compose.observability.yaml
FULL += $(ISOLATED)
endif

CORE := $(COMPOSE) -f modules/platform/compose.yaml $(addprefix -f ,$(wildcard modules/data/compose.yaml))

ifneq ($(wildcard modules/gateway-models/scripts/models.py),)
MODELS_COMMAND ?= python3 modules/gateway-models/scripts/models.py
BOOTSTRAP_COMMAND ?= bash modules/platform/scripts/bootstrap-data.sh
endif

export MODELS_COMMAND BOOTSTRAP_COMMAND VERIFY_COMMAND ACCEPTANCE_COMMAND LEGAL_COMMAND

.PHONY: bootstrap-data test-data-integration
bootstrap-data: init-env
	bash modules/platform/scripts/bootstrap-data.sh

test-data-integration:
	uv run --no-project --python 3.12 --with-requirements modules/platform/tests/requirements.txt python -B -m pytest modules/platform/tests/test_data_integration.py -v -s --tb=short -p no:cacheprovider

.PHONY: help init-env config config-all core-up test-core demo
help:
	@echo "make demo       Dựng Agent, dữ liệu và giao diện web"
	@echo "make acceptance-up / acceptance-stop  Dựng hoặc dừng stack nghiệm thu riêng"
	@echo "make bootstrap-data  Áp schema/quyền, không seed lại dữ liệu"
	@echo "make test-data-integration  Kiểm điểm nối Data/Platform/Gateway"
	@echo "make test-checkpoints  Kiểm CP1–CP5 phần không cần provider"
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
	python3 modules/platform/scripts/init-env.py --env-file "$${COMPOSE_ENV_FILES:-.env}"

demo: init-env
	bash modules/platform/scripts/demo.sh

.PHONY: acceptance-up acceptance-stop test-functional
acceptance-up:
	bash modules/platform/scripts/demo.sh --isolated

acceptance-stop:
	bash modules/platform/scripts/demo.sh --isolated stop

test-functional:
	ACCEPTANCE_PROJECT="$${ACCEPTANCE_PROJECT:-day28-acceptance}" bash modules/platform/scripts/run-acceptance.sh functional

config:
	@echo "Fragment còn thiếu: $(filter-out $(AVAILABLE),$(FRAGMENTS))"
	$(COMPOSE) $(addprefix -f ,$(LOCAL)) config --quiet

config-all:
	$(FULL) config --quiet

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
	@COMPOSE_PROJECT_NAME="$(PROJECT)" bash modules/platform/scripts/up.sh $(FULL)

ifeq ($(PROJECT),vin-day28)
STATUS_COMPOSE := $(COMPOSE) $(addprefix -f ,$(LOCAL))
else
STATUS_COMPOSE := $(FULL)
endif

status:
	$(STATUS_COMPOSE) ps --all

stop:
	$(STATUS_COMPOSE) stop

verify: config-all
	bash modules/platform/scripts/verify.sh $(FULL)
	python3 modules/platform/scripts/verify-runtime.py $(FULL)
	@if test -n "$$VERIFY_COMMAND"; then bash -euo pipefail -c "$$VERIFY_COMMAND"; fi

test:
	@ACCEPTANCE_PROJECT="$${ACCEPTANCE_PROJECT:-$(PROJECT)}" bash modules/platform/scripts/run-acceptance.sh

.PHONY: test-integration test-checkpoints
test-checkpoints:
	bash modules/platform/scripts/prepare-sandbox.sh
	uv run --no-project --python 3.12 --with-requirements modules/platform/integration/requirements.txt python -B -m pytest modules/platform/integration/test_checkpoints.py -v -s --tb=short -p no:cacheprovider

test-integration:
	bash modules/platform/scripts/prepare-sandbox.sh
	uv run --no-project --python 3.12 --with-requirements modules/platform/integration/requirements.txt python -B -m pytest modules/platform/integration/test_local.py -v -s --tb=short -p no:cacheprovider

.PHONY: test-legal
test-legal:
	@bash modules/platform/scripts/run-acceptance.sh legal
