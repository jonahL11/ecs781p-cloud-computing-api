# reserve global STATIC ip for load balancing
resource "google_compute_global_address" "default" {
  project = var.project-id
  name = "global-${var.app-name}-ip"
}
# output IP so that it can be added to DNS service
output "load_balancer_ip" {
  value       = google_compute_global_address.default.address
  description = "IP required for DNS"
}

resource "google_compute_network" "default" {
  project = var.project-id
  name = "${var.project-id}-network"
  auto_create_subnetworks  = false
  enable_ula_internal_ipv6 = true
}

resource "google_compute_subnetwork" "default" {
  project = var.project-id
  name = "${var.project-id}-subnetwork"

  ip_cidr_range = "10.0.0.0/16"
  region        = var.deployment-region

  stack_type       = "IPV4_IPV6"
  ipv6_access_type = "EXTERNAL" # we want to manage traffic from the outside

  network = google_compute_network.default.id
  secondary_ip_range {
    range_name    = "services-range"
    ip_cidr_range = "192.168.0.0/24"
  }

  secondary_ip_range {
    range_name    = "pod-ranges"
    ip_cidr_range = "192.168.1.0/24"
  }
}

resource "google_container_cluster" "default" {
  project = var.project-id
  name = "${var.project-id}-autopilot-cluster"

  location                 = var.deployment-region
  enable_autopilot         = true
  enable_l4_ilb_subsetting = true

  network    = google_compute_network.default.id
  subnetwork = google_compute_subnetwork.default.id

  ip_allocation_policy {
    stack_type                    = "IPV4_IPV6"
    services_secondary_range_name = google_compute_subnetwork.default.secondary_ip_range[0].range_name
    cluster_secondary_range_name  = google_compute_subnetwork.default.secondary_ip_range[1].range_name
  }

  # block terraform destroys
  deletion_protection = false
}

# autopilot in GKE is only node replication; HPA is used for pod replication
resource "kubernetes_horizontal_pod_autoscaler_v2" "app-hpa" {
  metadata {
    name = var.app-name
    namespace = kubernetes_deployment_v1.app.metadata[0].namespace
  }

  spec {
    min_replicas = 2
    max_replicas = 3

    scale_target_ref {
      api_version = "apps/v1"
      kind = "Deployment"
      name = kubernetes_deployment_v1.app.metadata[0].name
    }

    metric {
      type = "Resource"
      resource {
        name = "cpu"
        target {
          type = "Utilization"
          average_utilization = 50
        }
      }
    }

  }
}
