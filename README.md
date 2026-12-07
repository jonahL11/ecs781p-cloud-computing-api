# Paper Query

Paper Query is a cloud web app for finding and saving research papers, similar to Google Scholar.
Users sign up, search millions of papers through the Semantic Scholar API, and save papers to a
personal library. Admins can manage user accounts. It runs as a Flask app on Google Kubernetes
Engine (GKE), behind an HTTPS load balancer, with a Cloud SQL (MySQL) database.

**Contents**
1. [How we met each marking criterion](#how-we-met-each-marking-criterion)
2. [Architecture](#architecture)
3. [Endpoint map: what each page and button calls](#endpoint-map-what-each-page-and-button-calls)
4. [REST API reference](#rest-api-reference)
5. [Code layout](#code-layout)
6. [Infrastructure and deployment](#infrastructure)
7. [Running locally](#running-locally)

---

## How we met each marking criterion

### Base application

| Criterion | How we did it | Where |
|---|---|---|
| **REST API with CRUD and REST response codes** (6) | JSON API under `/api`. Create: `POST /api/signup`, `PUT /api/favorites`. Read: `GET /api/search`, `GET /api/favorites`, `GET /api/users`. Update: `PUT /api/users/<id>`. Delete: `DELETE /api/favorites/<id>`, `DELETE /api/users/<id>`. Status codes follow REST conventions: `200` OK, `201` Created, `204` No Content, `400` bad input, `401` not logged in, `403` not allowed, `404` not found, `409` conflict, `502` upstream service failed. | `src/app/auth.py`, `src/app/search.py`, `src/app/favourites.py`, `src/app/users.py` |
| **External REST service** (6) | `GET /api/search` calls the **Semantic Scholar** REST API from our server, authenticated with an API key stored as a Kubernetes Secret (`SEMANTIC_SCHOLAR_API_KEY`). The browser never calls Semantic Scholar directly. Results are cached for 10 minutes, and the dashboard searches when you press Enter, to stay within Semantic Scholar's rate limit; errors from it are returned as `502`. | `src/app/search.py`, `infra/k8s.tf` |
| **Cloud database** (5) | **Cloud SQL for MySQL**, provisioned with Terraform. The app reaches it through the Cloud SQL Auth Proxy sidecar. Tables (users, roles, papers, authors, favourites) are defined as SQLAlchemy models; a Kubernetes Job creates the schema and seeds roles and the first admin on deployment. | `infra/database.tf`, `infra/k8s.tf` (seed job), `src/app/models.py`, `src/app/seed.py` |
| **Documentation** (1) | This README, plus a docstring at the top of each code file and on each route explaining what it does and which status codes it returns. | everywhere |

### Extra tasks

| Criterion | How we did it | Where |
|---|---|---|
| **Load balancing and scaling** (10) | A GKE **Ingress** (Google Cloud HTTP(S) load balancer) spreads requests across the app's pods. A **HorizontalPodAutoscaler** keeps between 2 and 4 pods running, adding pods when average CPU passes 50%. **Demo:** `GET /api/health` returns `served_by`, the name of the pod that answered, and the dashboard footer shows it ("Served by …"), so you can see different pods answering. | `infra/k8s.tf` (deployment, service, ingress), `infra/cluster.tf` (autoscaler), `src/app/routes.py` (`/api/health`) |
| **Serving over HTTPS** (3) | A Google-managed TLS certificate for our Duck DNS domain, attached to the Ingress. A `FrontendConfig` redirects all HTTP traffic to HTTPS with a `301`. | `infra/k8s.tf` (`ManagedCertificate`, `FrontendConfig`) |
| **Hash-based authentication** (3) | Passwords are never stored: `generate_password_hash` stores a salted **scrypt** hash, and login checks it with `check_password_hash`. After login the server issues a signed **JWT** (HS256, 2-hour expiry), which the browser sends as `Authorization: Bearer <token>`. | `src/app/auth.py` |
| **User accounts and access management** (3) | Sign up, log in, log out, edit your own account and change your password. Each user has a role (`user` or `admin`). The `needs_token` decorator protects every private route (`401` without a valid token); admin-only routes return `403` to normal users. The admin-only **Users** tab is hidden in the UI, but the server enforces the rule too. | `src/app/auth.py`, `src/app/users.py`, `src/app/static/js/app.js` |
| **Database secured with role-based policies** (3) | The database has two separate MySQL users. An **admin** user is used only by the seed job to create tables. The app runs as a limited **app user** that is granted only `SELECT, INSERT, UPDATE, DELETE` on our database, so it cannot drop or alter tables. Credentials are stored in Kubernetes Secrets. | `infra/database.tf`, `src/app/seed.py` (`create_app_user`) |

---

## Architecture

```mermaid
flowchart LR
    B[Browser<br/>HTML + JavaScript] -- HTTPS --> LB[GKE Ingress<br/>load balancer]
    LB --> P1[Pod 1<br/>Flask]
    LB --> P2[Pod 2<br/>Flask]
    LB -.autoscaled.-> P3[Pod 3-4<br/>Flask]
    P1 & P2 & P3 -- Cloud SQL Proxy --> DB[(Cloud SQL<br/>MySQL)]
    P1 & P2 & P3 -- REST --> S2[Semantic Scholar API]
```

The server sends **HTML pages** (`/`, `/login`, `/signup`, `/dashboard`) as empty shells. JavaScript
in the browser then calls the **JSON API** (everything under `/api`) to log in, search and load data.
Rule of thumb: **URLs without `/api` return HTML; URLs under `/api` always return JSON.**

---

## Endpoint map: what each page and button calls

The diagram shows every page and button, the API endpoint it calls, and what happens next. Dotted lines show which endpoints read or write the database.

```mermaid
flowchart LR
    subgraph PAGES["Pages and buttons (HTML + JavaScript)"]
        SU["<b>/signup</b><br/>Sign up button"]
        LI["<b>/login</b><br/>Log in button"]
        TOP["<b>/dashboard</b> top bar<br/>Log out button"]
        S["<b>/dashboard</b> Search tab<br/>pressing Enter in the search box"]
        SAVE["<b>/dashboard</b> any paper<br/>☆ save / ★ unsave"]
        L["<b>/dashboard</b> My library tab<br/>opening the tab"]
        A["<b>/dashboard</b> My account tab<br/>open / save details / change password"]
        U["<b>/dashboard</b> Users tab (admin)<br/>open / Edit / Delete"]
        F["<b>/dashboard</b> footer<br/>every page load"]
    end

    subgraph API["JSON API (/api), Flask"]
        P_SIGNUP["POST /api/signup"]
        P_LOGIN["POST /api/login"]
        P_LOGOUT["POST /api/logout"]
        G_SEARCH["GET /api/search?q="]
        FAV["PUT /api/favorites<br/>DELETE /api/favorites/:paperId"]
        G_FAV["GET /api/favorites"]
        ME["GET · PUT /api/users/:myId"]
        USERS["GET /api/users<br/>GET · PUT · DELETE /api/users/:id"]
        HEALTH["GET /api/health"]
    end

    subgraph RESULT["What happens next"]
        GO_DASH["201 / 200 + token<br/>→ go to /dashboard"]
        GO_LOGIN["204<br/>→ go to /login"]
        EXT[("Semantic Scholar API")]
        DB[("Cloud SQL<br/>MySQL")]
        POD["shows 'Served by &lt;pod&gt;'<br/>(load-balancing demo)"]
    end

    SU --> P_SIGNUP
    LI --> P_LOGIN
    TOP --> P_LOGOUT
    S --> G_SEARCH
    SAVE --> FAV
    L --> G_FAV
    A --> ME
    U --> USERS
    F --> HEALTH

    P_SIGNUP --> GO_DASH
    P_LOGIN --> GO_DASH
    P_LOGOUT --> GO_LOGIN
    G_SEARCH -- "REST call" --> EXT
    P_SIGNUP & P_LOGIN & FAV & G_FAV & ME & USERS -.-> DB
    HEALTH --> POD

    classDef page fill:#eef3fe,stroke:#2563eb,color:#1d1c1a
    classDef api fill:#ffffff,stroke:#6b6860,color:#1d1c1a
    classDef out fill:#f6f5f1,stroke:#a19e95,color:#1d1c1a
    classDef ext fill:#fff7e6,stroke:#d4a017,color:#1d1c1a
    class SU,LI,TOP,S,SAVE,L,A,U,F page
    class P_SIGNUP,P_LOGIN,P_LOGOUT,G_SEARCH,FAV,G_FAV,ME,USERS,HEALTH api
    class GO_DASH,GO_LOGIN,POD out
    class EXT,DB ext
    style PAGES fill:#fafafa,stroke:#d0d0d0
    style API fill:#fafafa,stroke:#d0d0d0
    style RESULT fill:#fafafa,stroke:#d0d0d0
```

### Pages (HTML)

| URL | Page | Defined in |
|---|---|---|
| `GET /` | Landing page (shows the sign-up form). Also used by Kubernetes as the liveness check. | `routes.py` |
| `GET /signup` | Sign-up form | `auth.py` |
| `GET /login` | Log-in form | `auth.py` |
| `GET /dashboard` | The app after logging in: Search, My library, My account, Users (admin) | `routes.py` |

### User actions and the API calls they make

| Where | User action | Request sent | On success | Code |
|---|---|---|---|---|
| Sign-up page | Clicks **Sign up** | `POST /api/signup` `{username, email, password}` | `201` + token, then go to `/dashboard` | `auth.js` |
| Log-in page | Clicks **Log in** | `POST /api/login` `{email, password}` | `200` + token, then go to `/dashboard` | `auth.js` |
| Log-in / sign-up page | Opens the page while already logged in | *(no request)* | Redirect to `/dashboard` | `auth.js` |
| Dashboard | Opens the page while not logged in | *(no request)* | Redirect to `/login` | `app.js` |
| Dashboard, any tab | Page loads | `GET /api/health` | Footer shows "Served by &lt;pod&gt;" | `app.js` |
| Dashboard, top bar | Clicks **Log out** | `POST /api/logout` | `204`, token deleted, go to `/login` | `app.js` |
| Search tab | Types a query and presses **Enter** | `GET /api/search?q=<text>` | `200` `{items, total, source}` | `app.js` |
| Search / My library | Clicks **☆** to save a paper | `PUT /api/favorites` `{paperId, title, authors, year, venue, url, …}` | `201` (or `200` if already saved) | `app.js` |
| Search / My library | Clicks **★** to unsave a paper | `DELETE /api/favorites/<paperId>` | `204` | `app.js` |
| My library tab | Opens the tab | `GET /api/favorites` | `200` `{items}` | `app.js` |
| My account tab | Opens the tab | `GET /api/users/<my id>` | `200` user | `app.js` |
| My account tab | Saves username/email | `PUT /api/users/<my id>` `{username, email}` | `200` updated user | `app.js` |
| My account tab | Changes password | `PUT /api/users/<my id>` `{current_password, password}` | `200` | `app.js` |
| Users tab (admin) | Opens the tab | `GET /api/users` | `200` `{items}` | `app.js` |
| Users tab (admin) | Clicks **Edit**, then **Save** | `GET /api/users/<id>`, then `PUT /api/users/<id>` | `200` | `app.js` |
| Users tab (admin) | Clicks **Delete** and confirms | `DELETE /api/users/<id>` | `204` | `app.js` |
| Any request | Token expired or invalid (`401`) | *(handled in `api.js`)* | Token cleared, go to `/login` | `api.js` |

Every request after login sends the header `Authorization: Bearer <token>`.

---

## REST API reference

| Method and URL | Body | Success | Errors | Access |
|---|---|---|---|---|
| `POST /api/signup` | `{username, email, password}` | `201 {token, user}` | `400` invalid input, `409` username or email already taken | anyone |
| `POST /api/login` | `{email, password}` | `200 {token, user}` | `400` missing fields, `401` wrong details | anyone |
| `POST /api/logout` | none | `204` | | anyone |
| `GET /api/health` | none | `200 {status, served_by}` | | anyone |
| `GET /api/search?q=&limit=` | none | `200 {items, total, source}` | `400` no query, `401`, `502` Semantic Scholar failed | logged in |
| `GET /api/favorites` | none | `200 {items}` | `401` | logged in |
| `PUT /api/favorites` | paper `{paperId, title, …}` | `201` saved, `200` already saved | `400`, `401` | logged in |
| `DELETE /api/favorites/<paperId>` | none | `204` | `401`, `404` | logged in |
| `GET /api/users` | none | `200 {items}` | `401`, `403` | admin |
| `GET /api/users/<id>` | none | `200` user | `401`, `403`, `404` | admin, or yourself |
| `PUT /api/users/<id>` | any of `{username, email, password, current_password, role}` | `200` user | `400`, `401`, `403`, `404`, `409` taken | admin, or yourself (role: admin only) |
| `DELETE /api/users/<id>` | none | `204` | `400` deleting yourself, `401`, `403`, `404` | admin |

`user` objects look like `{id, username, email, role}`. Errors always look like `{"error": "message"}`.

---

## Code layout

```
src/
  run.py                    starts the Flask app (port 5050)
  config.py                 settings from environment variables (database, secret key)
  app/
    __init__.py             create_app(): registers blueprints and the seed command
    routes.py               pages / and /dashboard, plus GET /api/health
    auth.py                 /signup, /login pages; signup, login, logout API; JWT + needs_token
    search.py               GET /api/search (Semantic Scholar)
    favourites.py           /api/favorites (save, list, remove papers)
    users.py                /api/users (accounts, roles, admin management)
    models.py               database tables (SQLAlchemy)
    seed.py                 `flask seed`: creates tables, the app DB user, roles and the first admin
    templates/              base.html, login.html, signup.html, app_dashboard.html
    static/css/app.css      all styles (colours in :root, dark mode automatic)
    static/js/api.js        session storage, fetch helper, shared form validation
    static/js/auth.js       login and sign-up forms
    static/js/app.js        dashboard: tabs, search, library, account, users
    static/img/logo.svg     logo and favicon
infra/                      Terraform for GKE, Cloud SQL, HTTPS, autoscaling
Dockerfile                  container image for the app
```

---

## Infrastructure

Infra is setup using [Terraform](https://developer.hashicorp.com/terraform). IaC helps in keeping setups homogeneous and reproducible. The Google Cloud SDK `gcloud` is used for authentication and CLI interactions with infrastructure.

### Infrastructure Prerequisites

The following instructions and pre-requisites have only been tested on MacOs machines. Linux should work similarly. However Windows machines require different syntax for environment variables.

#### GCP & Docker

-   have `terraform` CLI installed ([Link](https://developer.hashicorp.com/terraform/install))

-   have `gcloud` CLI installed ([Link](https://docs.cloud.google.com/sdk/docs/install-sdk?hl=en))

-   have `docker` CLI & daemon installed and running ([Link](https://docs.docker.com/get-docker/desktop/))

-   have a GCP project setup and set as default project context in `gcloud`

    ```bash
    gcloud init
    # OR
    gcloud auth login # for devices with browser
    export PROJECT_ID="<your-gcp-project-id>"
    gcloud config set project ${PROJECT_ID}
    ```

-   have GCP artifact registry (AR) enabled, including an existing docker repo

    ```bash
    export GCP_REGION="<your-gcp-region>" #like europe-west2

    # Enable API for database interactions
    # Enable artifact registry in your project
    # Enable certificate management required for SSL certs
    # Enable google kubernetes engine API
    gcloud services enable artifactregistry.googleapis.com sqladmin.googleapis.com certificatemanager.googleapis.com container.googleapis.com


    # implements an authentication helper for image push
    gcloud auth configure-docker ${GCP_REGION}-docker.pkg.dev

    # create AR repo
    export REPO_NAME="<your-repo-name>"
    gcloud artifacts repositories create ${REPO_NAME} --repository-format=docker --location=${GCP_REGION} --description="<your-description>"
    ```

-   have a docker image pushed to AR

    ```bash
    # Build image locally (must have same OS as deployment OS)
    export IMAGE_NAME="<your-app-name>"
    export IMAGE_TAG="<your-app-image-version>"

    docker build . --platform linux/amd64 --tag=${IMAGE_NAME}:${IMAGE_TAG}

    # Tag local image with AR compliant name
    docker tag ${IMAGE_NAME}:${IMAGE_TAG} ${GCP_REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${IMAGE_NAME}:${IMAGE_TAG}

    # Push local image to remote AR
    docker push ${GCP_REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${IMAGE_NAME}:${IMAGE_TAG}
    ```

-   make image pullable by project service account during deployment

    ```bash
    # project number can be retrieved with `gcloud projects list`
    gcloud artifacts repositories add-iam-policy-binding ${REPO_NAME} --location=${GCP_REGION} --project=${PROJECT_ID} --member="serviceAccount:<your-project-number>-compute@developer.gserviceaccount.com" --role="roles/artifactregistry.reader"
    ```


#### Domain

In order for HTTPS to work, a SSL certificate needs to be provisioned and signed by a certificate authority (CA). You'll also need a DNS service, that can point visitors of your domain to the app's external IP address. There are many such services available (Cloudflare Registrar & DNS, Squarespace, ...).

Duck DNS (DDNS, [Link](https://www.duckdns.org/)) provides free subdomains (`*.duckdns.org`) and DNS services. DDNS will also return fully signed certificates from CAs, allowing it to be used as a free option to run HTTPS based apps. Of course, a fully owned domain makes more sense in production/customer facing apps. The only thing to change is the terraform variable to point it to the correct domain, when an upgrade is in order.

### Applying deployment

The next step is deployment of the computational resources to run the app, using terraform.

1.  First step is to duplicate and rename the `tfvars.example` file. In here you configure basic, reusable information about the deployment. You fill out the respective variables with their correct values. When naming the new file like `*.auto.tfvars` (**RECOMMENDED**) terraform uses them implicitly. Do not add secrets here and do not commit a filled out `*.tfvars` file.

2.  Now duplicate `secret.tfvars.example`, enter the correct values, and remove the `.example` suffix. These files are **never ever** intended to commit!

3.  Now you need to initialize the terraform project to download all providers.

    ```bash
    terraform init
    ```

4.  You will need a GKE cluster first, for the ingress configuration to be applicable

    ```bash
    terraform apply -target="google_container_cluster.default" -target="google_compute_subnetwork.default" -target="google_compute_network.default" -var-file="secret.tfvars"
    ```

5.  Now you can create a deployment plan

    ```bash
    terraform plan -out plan.tfplan -var-file=secret.tfvars
    ```

6.  Now apply the FULL plan

    ```bash
    terraform apply "plan.tfplan"
    ```

7.  Step `6)` will print a static IP address which is used by the k8s ingress mechanism. This is the address your DNS needs to know. In Duck DNS you can just edit the default IP and paste it in.

    ```bash
    # check provisioning status with `gcloud` managed component `kubectl`
    kubectl describe managedcertificate
    ```

    `kubectl` in `gcloud` setup docs here: [https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cluster-access-for-kubectl)


During initial deployment the certificate will have to be provisioned. This can take a while (up to hours, ~30-60 mins usual). In this time, because we enforce HTTPS traffic, the app will NOT be reachable, despite being deployed w/o errors. This will change as soon as the certificate is fully provisioned.

8.  If you want to delete deployed resources, you can destroy them via terraform

    ```bash
    terraform destroy -var-file=secret.tfvars
    ```


---

## Running locally

Uses [uv](https://docs.astral.sh/uv/) for Python and packages, and SQLite instead of MySQL.

```bash
uv sync                       # install Python 3.14 and all packages
cd src

# First time only: create the local database, roles and an admin account
ADMIN_SEED_EMAIL=admin@example.com ADMIN_SEED_PASSWORD='AdminPass!1' \
DB_SERVICE_USER_NAME=app DB_SERVICE_USER_PASSWORD=app DB_NAME=database \
uv run flask seed

uv run python run.py          # then open http://localhost:5050
```

Log in as `admin@example.com` / `AdminPass!1`, or sign up a normal user.
Locally a development secret key is used automatically; on the cluster `FLASK_SECRET_KEY` comes from a Kubernetes Secret.
Set `SEMANTIC_SCHOLAR_API_KEY` (in your shell or a `.env` file in `src`) to use the team's Semantic Scholar key; without it, searches may hit the shared anonymous rate limit.

On macOS, port 5000 is taken by AirPlay Receiver, which is why the app uses 5050.
