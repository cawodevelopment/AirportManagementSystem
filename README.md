# Airport Management System

This project runs as a set of Docker containers. You do not need to install
Python, Flask, or PostgreSQL separately.

## 1. Install Docker

Install Docker for your operating system, then start Docker:

- [Windows and macOS: Docker Desktop](https://docs.docker.com/desktop/)
- [Linux: Docker Engine](https://docs.docker.com/engine/install/)

On Linux, make sure the Docker Compose plugin is installed as well. Check the
installation in a terminal:

```sh
docker --version
docker compose version
```

Both commands should print a version. Docker Desktop must be running before
starting the project.

## 2. Prepare the project

Extract the project ZIP and open a terminal in the folder containing
`compose.yaml`.

Create your local environment file from the provided template:

**macOS/Linux**

```sh
cp .env.example .env
```

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

The template is configured for local assessment use. It sets the web port to
`8080` and JWT access-token lifetime to 60 minutes. The `.env` file is local
configuration and should not be shared; `.env.example` is safe to include in a
project ZIP.

## 3. Start the application

From the project folder, run:

```sh
docker compose up --build -d
```

The first start may take several minutes while Docker downloads the base images
and builds the application containers. Check that the services are running:

```sh
docker compose ps
```

Open the application at <http://localhost:8080>. The login page is at
<http://localhost:8080/auth/login>; registration is available at
<http://localhost:8080/auth/register>.

Newly registered accounts have the Passenger role. Admin-only features require
an account with the Admin role.

### Demo accounts

The included demo database has these role-specific login email addresses:

| Role | Login email |
| --- | --- |
| Admin | `admin@example.test` |
| Airline staff | `staff@example.test` |
| Pilot | `pilot@example.test` |
| Check-in agent | `agent@example.test` |
| Passenger | `passenger@example.test` |

Shared password : `uvNot3Z2TapHi7-ZtCb06w7b`

## 4. Stop the application

Run this from the project folder:

```sh
docker compose down
```

The SQLite database is stored in `data/airport.db` and persists when containers
are stopped. Keep the `data` folder with the project when moving or submitting
it. Docker Compose also starts the PostgreSQL service defined in the compose
file; the application services currently use the SQLite database.

## Troubleshooting

- **Docker daemon/engine is unavailable:** Start Docker Desktop, or start the
  Docker service on Linux, then rerun the `docker compose` command.
- **Port 8080 is already in use:** Change `NGINX_PORT` in `.env` to an available
  port, recreate the services with `docker compose up --build -d`, and use that
  port in the browser URL.
- **A service does not start:** View its logs with
  `docker compose logs -f`. Press `Ctrl+C` to stop following the logs.
