data "google_client_config" "default" {}

provider "kubernetes" {
  host                   = "https://${google_container_cluster.default.endpoint}"
  token                  = data.google_client_config.default.access_token
  cluster_ca_certificate = base64decode(google_container_cluster.default.master_auth[0].cluster_ca_certificate)

  ignore_annotations = [
    "^autopilot\\.gke\\.io\\/.*",
    "^cloud\\.google\\.com\\/.*"
  ]
}

locals {
  app-container-base = "${var.deployment-region}-docker.pkg.dev/${var.project-id}/${var.app-repo-name}/${var.app-container-name}"
  app-container-full = "${local.app-container-base}:${var.app-container-tag}"
}

resource "kubernetes_ingress_v1" "default" {
  metadata {
    name = "${var.app-name}-ingress"
    annotations = {
      "kubernetes.io/ingress.global-static-ip-name" = google_compute_global_address.default.name
      "networking.gke.io/managed-certificates" = kubernetes_manifest.managed-certificate.manifest.metadata.name
      "networking.gke.io/v1beta1.FrontendConfig" = kubernetes_manifest.frontend-config.manifest.metadata.name
    }
  }
  spec {
    default_backend {
      service {
        name = kubernetes_service_v1.default.metadata[0].name
        port {
          number = 80
        }
      }
    }

    rule {
      http {
        path {
          backend {
            service {
              name = kubernetes_service_v1.default.metadata[0].name
              port {
                number = 80
              }
            }
          }

          path = "/*"
        }

      }
    }
  }
}

#
resource "kubernetes_manifest" "managed-certificate" {
  manifest = {
    apiVersion = "networking.gke.io/v1"
    kind       = "ManagedCertificate"
    metadata = {
      name      = "${var.app-name}-managed-certificate"
      namespace = "default"
    }
    spec = {
      domains = [var.domain-name]
    }
  }
}

# FrontendConfig redirect http to https!
resource "kubernetes_manifest" "frontend-config" {
  manifest = {
    apiVersion = "networking.gke.io/v1beta1"
    kind       = "FrontendConfig"
    metadata = {
      name      = "${var.app-name}-frontend-config"
      namespace = "default"
    }
    spec = {
      redirectToHttps = {
        enabled          = true
        responseCodeName = "MOVED_PERMANENTLY_DEFAULT" # 301 redirect
      }
    }
  }
}

# dont want to expose the flask secret key, so we handle it as such
resource "kubernetes_secret_v1" "flask-secret-key" {
  metadata {
    name      = "kubernetes-secret-flask-secret-key"
    namespace = "default"
  }
  data = {
    flask-secret-key = var.flask-secret-key
  }
}

resource "kubernetes_secret_v1" "admin-seed-credentials" {
  metadata {
    name = "${var.app-name}-admin-seed-credentials"
  }

  data = {
    admin_email    = var.api-admin-seed-email
    admin_password = var.api-admin-seed-password
  }
}

resource "kubernetes_secret_v1" "semantic-scholar-api-key" {
  metadata {
    name = "${var.app-name}-semantic-scholar-api-key"
  }

  data = {
    semantic_scholar_api_key = var.semantic-scholar-api-key
  }
}

# This defines a k8s workload, i.e. container(s) that is supposed to run
# deployment ensures enough/not too many replicas of pods run
resource "kubernetes_deployment_v1" "app" {
  metadata {
    name = "${var.app-name}-app-deployment"
  }

  spec {
    selector {
      match_labels = {
        app = "${var.app-name}-app"
      }
    }

    template {
      metadata {
        labels = {
          app = "${var.app-name}-app"
        }
      }

      spec {
        service_account_name = kubernetes_service_account_v1.app-ksa.metadata[0].name
        # Container 1 our app
        container {
          image = local.app-container-full
          name  = "${var.app-name}-app"

          port {
            container_port = 5050
            name           = "${var.app-name}-svc"
          }

          env {
            # because we use the proxy its like its the same localhost
            name  = "DB_HOST"
            value = "127.0.0.1"
          }
          env {
            name  = "DB_PORT"
            value = "3306"
          }
          env {
            name = "DB_USER"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.db-user-credentials.metadata[0].name
                key  = "username"
              }
            }
          }
          env {
            name = "DB_PASS"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.db-user-credentials.metadata[0].name
                key  = "password"
              }
            }
          }
          env {
            name = "DB_DIALECT"
            value = "mysql"
          }
          env {
            name = "DB_NAME"
            value = "main"
          }
          env {
            name = "FLASK_SECRET_KEY"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.flask-secret-key.metadata[0].name
                key = "flask-secret-key"
              }
            }
          }
          env {
            name = "SEMANTIC_SCHOLAR_API_KEY"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.semantic-scholar-api-key.metadata[0].name
                key = "semantic_scholar_api_key"
              }
            }
          }
          resources {
            requests = {
              cpu    = "200m"
              memory = "256Mi"
            }
          }
          security_context {
            allow_privilege_escalation = false
            privileged                 = false
            read_only_root_filesystem  = false

            capabilities {
              add  = []
              drop = ["NET_RAW"]
            }

            seccomp_profile {
              type = "RuntimeDefault"
            }
          }

          liveness_probe {
            http_get {
              path = "/"
              port = "${var.app-name}-svc"

              http_header {
                name  = "X-Custom-Header"
                value = "Check"
              }
            }

            initial_delay_seconds = 3
            period_seconds        = 3
          }
        }
        # container 2 sql proxy as a sidecar
        container {
          name  = "cloud-sql-proxy"
          image = "gcr.io/cloud-sql-connectors/cloud-sql-proxy:2.14.1"

          args = [
            "--structured-logs",
            "--port=3306",
            google_sql_database_instance.db_instance.connection_name
          ]

          security_context {
            run_as_non_root = true
          }

          resources {
            requests = {
              cpu    = "100m"
              memory = "128Mi"
            }
            limits = {
              cpu    = "200m"
              memory = "256Mi"
            }
          }
        }
        security_context {
          run_as_non_root            = true
        }

        # Toleration is currently required to prevent perpetual diff:
        # https://github.com/hashicorp/terraform-provider-kubernetes/pull/2380
        toleration {
          effect   = "NoSchedule"
          key      = "kubernetes.io/arch"
          operator = "Equal"
          value    = "amd64"
        }
      }
    }
  }
  depends_on = [
    google_service_account_iam_member.workload_identity_binding,
    google_project_iam_member.cloudsql_client,
    kubernetes_job_v1.seed
  ]
}

# This defines how our loadbalancer is configured
resource "kubernetes_service_v1" "default" {
  metadata {
    name = "${var.app-name}-app-node-port"
  }

  spec {
    selector = {
      app = kubernetes_deployment_v1.app.spec[0].selector[0].match_labels.app
    }

    ip_family_policy = "RequireDualStack"

    port {
      port        = 80
      target_port = kubernetes_deployment_v1.app.spec[0].template[0].spec[0].container[0].port[0].name
    }

    type = "NodePort"
  }

  depends_on = [time_sleep.wait_service_cleanup]
}

# Provide time for Service cleanup
resource "time_sleep" "wait_service_cleanup" {
  depends_on = [google_container_cluster.default]

  destroy_duration = "180s"
}

# job to seed the database on infra provisioning
resource "kubernetes_job_v1" "seed" {
  count = var.enable_admin_seed_job ? 1 : 0

  metadata {
    name = "${var.app-name}-seed"
  }

  spec {
    backoff_limit = 2

    template {
      metadata {
        labels = {
          app = "${var.app-name}-seed"
        }
      }

      spec {
        service_account_name = kubernetes_service_account_v1.app-ksa.metadata[0].name
        restart_policy       = "Never"

        init_container {
          name           = "cloud-sql-proxy"
          image          = "gcr.io/cloud-sql-connectors/cloud-sql-proxy:2.14.1"
          restart_policy = "Always"

          args = [
            "--structured-logs",
            "--port=3306",
            google_sql_database_instance.db_instance.connection_name
          ]

          security_context {
            run_as_non_root = true
          }

          resources {
            requests = {
              cpu    = "100m"
              memory = "128Mi"
            }
            limits = {
              cpu    = "200m"
              memory = "256Mi"
            }
          }
        }

        container {
          image   = local.app-container-full
          name    = "${var.app-name}-seed"
          command = ["uv", "run", "--no-sync", "flask", "seed"]

          env {
            name  = "DB_HOST"
            value = "127.0.0.1"
          }
          env {
            name  = "DB_PORT"
            value = "3306"
          }
          env {
            name = "DB_USER"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.db-admin-credentials.metadata[0].name
                key  = "username"
              }
            }
          }
          env {
            name = "DB_PASS"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.db-admin-credentials.metadata[0].name
                key  = "password"
              }
            }
          }
          env {
            name  = "DB_DIALECT"
            value = "mysql"
          }
          env {
            name  = "DB_NAME"
            value = "main"
          }
          env {
            name = "FLASK_SECRET_KEY"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.flask-secret-key.metadata[0].name
                key  = "flask-secret-key"
              }
            }
          }
          env {
            name = "ADMIN_SEED_EMAIL"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.admin-seed-credentials.metadata[0].name
                key  = "admin_email"
              }
            }
          }
          env {
            name = "ADMIN_SEED_PASSWORD"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.admin-seed-credentials.metadata[0].name
                key  = "admin_password"
              }
            }
          }
          # required by seeding to create least priviliges app user
          env {
            name = "DB_SERVICE_USER_NAME"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.db-user-credentials.metadata[0].name
                key  = "username"
              }
            }
          }
          env {
            name = "DB_SERVICE_USER_PASSWORD"
            value_from {
              secret_key_ref {
                name = kubernetes_secret_v1.db-user-credentials.metadata[0].name
                key  = "password"
              }
            }
          }

          security_context {
            allow_privilege_escalation = false
            privileged                 = false
            read_only_root_filesystem  = false

            capabilities {
              add  = []
              drop = ["NET_RAW"]
            }

            seccomp_profile {
              type = "RuntimeDefault"
            }
          }
        }

        security_context {
          run_as_non_root = true
        }

        toleration {
          effect   = "NoSchedule"
          key      = "kubernetes.io/arch"
          operator = "Equal"
          value    = "amd64"
        }
      }
    }
  }
  # we don't want any intermittent states to occur when app is deployed
  # should ensure that the app user has least privileges
  wait_for_completion = true

  lifecycle {
    replace_triggered_by = [kubernetes_secret_v1.db-user-credentials]
  }

  timeouts {
    create = "10m"
    update = "10m"
  }

  depends_on = [
    google_service_account_iam_member.workload_identity_binding,
    google_project_iam_member.cloudsql_client,
    kubernetes_secret_v1.db-user-credentials,
    kubernetes_secret_v1.db-admin-credentials,
    kubernetes_secret_v1.flask-secret-key,
    kubernetes_secret_v1.admin-seed-credentials
  ]
}
