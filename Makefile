PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
REPOSITORY_WORKERS ?= 4
PUBLIC_TESTS := test_central_packages test_content_hygiene test_demand test_env_run test_flow_registry_and_dag \
	test_flow_tool test_lca_gate test_module_a_safety test_module_c_execution \
	test_module_d_ops test_module_e_quality test_package_closure test_persist_card \
	test_repository test_review_preflight_launch test_setup_local test_utilities_launch \
	test_work_modes test_worker_loop_and_lanes

.PHONY: check inventory test skills doctor demand

check:
	$(PYTHON) bin/repository.py check --workers $(REPOSITORY_WORKERS)
	$(MAKE) skills test PYTHON="$(PYTHON)"

inventory:
	$(PYTHON) bin/repository.py files --workers $(REPOSITORY_WORKERS)

skills:
	$(PYTHON) bin/check_skill_lock.py

doctor:
	$(PYTHON) bin/setup_local.py --doctor

demand:
	$(PYTHON) bin/demand.py summary

test:
	PYTHONPATH=bin:tests $(PYTHON) -m unittest $(PUBLIC_TESTS)
