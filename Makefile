COMPOSE := docker compose

.PHONY: auth build init plan apply destroy trigger logs shell fmt validate

## GCP Authentication (opens browser for login)
auth:
	$(COMPOSE) run --rm infra bash -c "\
		gcloud auth login --no-launch-browser && \
		gcloud auth application-default login --no-launch-browser && \
		gcloud config set project \$$GCP_PROJECT_ID && \
		gcloud auth application-default set-quota-project \$$GCP_PROJECT_ID"

## Build and upload Cloud Functions to GCS
build:
	$(COMPOSE) run --rm infra scripts/build.sh

## Terraform initialization
init:
	$(COMPOSE) run --rm infra terraform -chdir=terraform init

## Terraform plan (infrastructure preview)
plan:
	$(COMPOSE) run --rm infra terraform -chdir=terraform plan

## Terraform apply (deploy infrastructure)
apply:
	$(COMPOSE) run --rm infra terraform -chdir=terraform apply

## Terraform destroy (remove infrastructure)
destroy:
	$(COMPOSE) run --rm infra terraform -chdir=terraform destroy

## Manually trigger Drive Sync via Cloud Scheduler
trigger:
	$(COMPOSE) run --rm infra bash -c "\
		gcloud scheduler jobs run drive-sync-schedule --location \$$GCP_REGION"

## View recent Drive Sync logs
logs:
	$(COMPOSE) run --rm infra gcloud logging read \
		'resource.type="cloud_run_revision" AND resource.labels.service_name="drive-sync"' \
		--limit=50

## Enter container shell
shell:
	$(COMPOSE) run --rm infra bash

## Terraform format
fmt:
	$(COMPOSE) run --rm infra terraform -chdir=terraform fmt

## Terraform validation
validate:
	$(COMPOSE) run --rm infra terraform -chdir=terraform validate
