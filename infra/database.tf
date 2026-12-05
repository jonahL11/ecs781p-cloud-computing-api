terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "7.23.0"
    }
  }
}
resource "google_sql_database_instance" "db_instance" {
  project = var.project-id
  name             = "db-mysql-${var.project-id}"
  region           = var.deployment-region
  database_version = var.db-version
  //root_password    = var.db-password
  settings {
    tier = "db-f1-micro"
  }
  # set `deletion_protection` to true, will ensure that one cannot accidentally delete this instance by
  # use of Terraform whereas `deletion_protection_enabled` flag protects this instance at the GCP level.
  deletion_protection = false
}

# create explicit sub db from instance
resource "google_sql_database" "main" {
  project = var.project-id
  instance = google_sql_database_instance.db_instance.name
  name     = "main"
}

# add an admin db user that can seed the database
# no app 'service' user as this resource automatically grants cloudsqlsuperuser
resource "google_sql_user" "app-admin" {
  project = var.project-id
  name     = "${var.app-name}-admin"
  host = "cloudsqlproxy~%" #allow this user to connect from all locations
  instance = google_sql_database_instance.db_instance.name
  password = var.db-admin-password
}

# creates a service account to interact with cloud sql proxy sidecar
resource "google_service_account" "cloudsql_proxy_gsa" {
  project = var.project-id
  account_id   = "cloudsql-proxy-service-account"
  display_name = "cloudsql-proxy-service-account"
}

# gives the service acc roles to interact with cloudsql resources
resource "google_project_iam_member" "cloudsql_client" {
  project = var.project-id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.cloudsql_proxy_gsa.email}"
}

# bind k8s service acc to the gcp database service acc
resource "google_service_account_iam_member" "workload_identity_binding" {
  service_account_id = google_service_account.cloudsql_proxy_gsa.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project-id}.svc.id.goog[${kubernetes_service_account_v1.app-ksa.metadata[0].namespace}/${kubernetes_service_account_v1.app-ksa.metadata[0].name}]"
}

resource "kubernetes_service_account_v1" "app-ksa" {
  metadata {
    name      = "${var.project-id}-kubernetes-service-acc"
    namespace = "default"
    annotations = {
      "iam.gke.io/gcp-service-account" = google_service_account.cloudsql_proxy_gsa.email
    }
  }
}

locals {
  # dynamic username that can be passed to both app deployment and seeding jobs
  db-app-user = "${var.app-name}-user"
}
# make db creds availale for kubernetes service account
resource "kubernetes_secret_v1" "db-user-credentials" {
  metadata {
    name      = "kubernetes-secret-db-user-credentials"
    namespace = "default"
  }
  data = {
    username = local.db-app-user
    password = var.db-user-password
    database = google_sql_database.main.name
  }
}

resource "kubernetes_secret_v1" "db-admin-credentials" {
  metadata {
    name      = "kubernetes-secret-db-admin-credentials"
    namespace = "default"
  }
  data = {
    username = google_sql_user.app-admin.name
    password = var.db-admin-password
    database = google_sql_database.main.name
  }
}
