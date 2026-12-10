SHELL := /bin/bash

-include .env
export

TF_LOCAL := aprovisionamiento/local
TF_NUBE  := aprovisionamiento/nube
ANSIBLE  := configuracion
RAIZ_TEST_PYTHON ?= python3

.PHONY: help init up up-local up-nube config respaldos-config test down down-nube

help:
	@echo "Comandos disponibles:"
	@echo "  make init       - Inicializa proveedores de OpenTofu y colecciones de Ansible"
	@echo "  make up         - Despliega laboratorio KVM, nube Azure y configura servicios"
	@echo "  make up-local   - Crea unicamente las VMs locales en KVM"
	@echo "  make up-nube    - Crea unicamente los recursos en Azure"
	@echo "  make config     - Ejecuta configuracion idempotente con Ansible"
	@echo "  make respaldos-config - Configura NAS y Azure Blob y renueva el permiso de carga"
	@echo "  make test       - Mide consultas y altas HTTPS; limpia los lotes de prueba"
	@echo "  make down-nube  - Destruye recursos de Azure (evidencia de cierre)"
	@echo "  make down       - Destruye toda la infraestructura (nube + local)"

init:
	tofu -chdir=$(TF_LOCAL) init
	tofu -chdir=$(TF_NUBE) init
	ansible-galaxy collection install -r $(ANSIBLE)/requirements.yml

up-local:
	tofu -chdir=$(TF_LOCAL) apply -auto-approve

up-nube:
	tofu -chdir=$(TF_NUBE) apply -auto-approve

respaldos-config: CONFIG_ANSIBLE_ARGS := --tags respaldos_nas --limit xalapa,coatepec

config respaldos-config:
	@set -eu -o pipefail; \
	storage_connection=$$(tofu -chdir=$(TF_NUBE) output -raw storage_connection_string); \
	RAIZ_BLOB_ACCOUNT=$$(printf '%s\n' "$$storage_connection" | tr ';' '\n' | sed -n 's/^AccountName=//p'); \
	RAIZ_BLOB_SAS=$$(AZURE_STORAGE_CONNECTION_STRING="$$storage_connection" az storage container generate-sas \
		--name respaldos-trazabilidad --permissions c --expiry "$$(date -u -d '+6 days' '+%Y-%m-%dT%H:%MZ')" \
		--https-only --auth-mode key --only-show-errors -o tsv); \
	unset storage_connection; \
	test -n "$$RAIZ_BLOB_SAS"; \
	NUBE_PUBLIC_IP=$$(tofu -chdir=$(TF_NUBE) output -raw nube_public_ip) \
	RAIZ_BLOB_ACCOUNT="$$RAIZ_BLOB_ACCOUNT" RAIZ_BLOB_SAS="$$RAIZ_BLOB_SAS" \
	ANSIBLE_HOST_KEY_CHECKING=False ansible-playbook \
		-i $(ANSIBLE)/inventories/hosts.ini $(ANSIBLE)/site.yml \
		--vault-password-file $${VAULT_PASS_FILE:-.vault_pass} $(CONFIG_ANSIBLE_ARGS)

up: init up-local up-nube config

test:
	@set -eu; \
	NUBE_IP=$$(tofu -chdir=$(TF_NUBE) output -raw nube_public_ip); \
	"$(RAIZ_TEST_PYTHON)" pruebas/ejecutar_rendimiento.py --nube "$$NUBE_IP" \
		--salida "docs/rendimiento/locust-$$(date -u +%Y%m%dT%H%M%SZ).json"

down-nube:
	tofu -chdir=$(TF_NUBE) destroy -auto-approve

down: down-nube
	tofu -chdir=$(TF_LOCAL) destroy -auto-approve
