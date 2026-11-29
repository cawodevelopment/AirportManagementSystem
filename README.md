# Airport Management APIs

This repository contains the authentication API and the other APIs that make
up the airport management system. All APIs run through Docker Compose behind
the Nginx reverse proxy. Do not run API containers directly. Nginx is the only
service with a host port; APIs and PostgreSQL communicate over the internal
Docker network. Nginx routes each API's base prefix to its service and strips
that prefix before forwarding; API routes define the remaining path segments.

## Project structure

Shared deployment files stay in the repository root. Each API has its own
subfolder:

```text
.
├── auth/
│   ├── Dockerfile
│   ├── app.py
│   ├── jwt_filter.py
│   ├── requirements.txt
│   ├── static/
│   └── templates/
├── documents/
├── users/
├── index/
├── compose.yaml
├── nginx.conf
├── .gitignore
└── README.md
```

## Run the application

Run the full application from PowerShell. Replace the example password and
JWT secret with the values supplied in the shared drive:

```powershell
$env:NGINX_PORT='8080'; $env:POSTGRES_DB='airport_management'; $env:POSTGRES_USER='airport_user'; $env:POSTGRES_PASSWORD='your-postgres-password'; $env:DATABASE_URL='postgresql+psycopg://airport_user:your-postgres-password@postgres:5432/airport_management'; $env:JWT_SECRET_KEY='your-jwt-secret'; docker compose up --build
```

Only Nginx publishes a host port. The API containers are available only on
the internal Docker network.

Open the authentication page at:

```text
http://localhost:8080/auth/login
```

After logging in, the authenticated index page is available at `/`.
`PASSENGER` accounts can open the documents page at `/documents/`.
All roles can open the account page at `/users/` and use `GET`, `PUT`, and
`DELETE /users/me` for their own details.
New registrations and users created by an administrator default to the
`PASSENGER` role. Administrators can assign the `AIRLINE_STAFF`, `PILOT`,
`CHECK_IN_AGENT`, and `ADMIN` roles.

Passengers can view their own baggage at `/baggage/` and filter it by booking
with `GET /baggage/booking/<booking_id>`. Admins, airline staff, pilots, and
check-in agents can also view baggage; admins and check-in agents can register
or edit records, while only admins can delete them.

Passengers can view their own check-ins at `/check-ins`, including filtering
by booking. Admins and check-in agents can view all check-ins and register,
edit, or cancel them.

The documents API uses `/documents` for its JSON and file endpoints. Uploaded
files are stored in the `documents_uploads` volume, and PostgreSQL data is
stored in the `postgres_data` volume.

The authentication API owns creation of the shared `users` table, and the
documents API owns creation of the `documents` table. The users API uses both
tables but does not create or alter them.

The users account page is available at `/users/`. Passenger account operations
use `/users/me`: `GET` returns the account, `PUT` updates
`first_name`, `last_name`, `email`, and/or `password`, and `DELETE` removes
the passenger account, its uploaded documents, and the authentication cookies.
Admins can create users with `POST /users`, list accounts with
`/users/api/users`, and manage accounts with `GET`, `PUT`, and `DELETE` at
`/users/<id>`. A pilot or airline staff member can be assigned to an airline
with `POST /users/airline`; the request contains `user_id` and `airline_id`.
Admins cannot use that endpoint for their own account.

To remove all database and uploaded-file data, stop the stack and remove its
volumes:

```powershell
docker compose down -v
```

## Add your API

Follow these steps if you are responsible for creating an API.

### 1. Fork and clone the repository

First, fork this repository on GitHub. Then clone your own fork so that your
changes are made in your copy of the project rather than directly in the main
repository. Replace `your-github-username` with your GitHub username:

```bash
git clone https://github.com/your-github-username/CMP5387---AirportManagementSystem.git
cd CMP5387---AirportManagementSystem
```

### 2. Create your API folder

Create a folder in the repository root using the name of your API. For this
example, the folder is called `your-api`:

```text
your-api/
├── Dockerfile
├── app.py
├── jwt_filter.py
├── requirements.txt
├── static/
└── templates/
```

Create these files and folders:

- Copy [auth/jwt_filter.py](./auth/jwt_filter.py) into `your-api/jwt_filter.py`.
- Create `your-api/app.py` for your API.
- Add every library imported by your API to `your-api/requirements.txt`.
- Put HTML files in `your-api/templates/`.
- Put CSS files in `your-api/static/`.

Your API must listen on `0.0.0.0`:

```python
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5001")))
```

### 3. Protect your endpoints

Import the filter and add `@jwt_filter` to every endpoint that requires a
logged-in user:

```python
from jwt_filter import jwt_filter


@app.get("/example")
@jwt_filter
def example():
    return {"message": "This endpoint requires authentication"}
```

The authentication API stores the JWT in the `access_token_cookie` cookie.
Your API must use the same `JWT_SECRET_KEY` as the authentication API.

For protected endpoints, use these helpers to read the logged-in user:

```python
from flask_jwt_extended import get_jwt, get_jwt_identity

user_id = get_jwt_identity()
claims = get_jwt()
role = claims["role"]
```

When CSRF protection is enabled, state-changing requests must also send the
`csrf_access_token` cookie value in the `X-CSRF-TOKEN` header.

### 4. Create your Dockerfile

Copy [auth/Dockerfile](./auth/Dockerfile) into your API folder and change
`5001` to your assigned internal port if necessary:

```dockerfile
FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py jwt_filter.py ./
COPY templates ./templates
COPY static ./static

EXPOSE 5001

CMD ["python", "app.py"]
```

### 5. Add your API to `compose.yaml`

Add a service under `services:`. Replace `your-api` with your folder and
service name. Use the same internal port as your Dockerfile:

```yaml
  your-api:
    build:
      context: ./your-api
    container_name: your-api
    expose:
      - "5001"
    environment:
      JWT_SECRET_KEY: ${JWT_SECRET_KEY}
      DATABASE_URL: ${DATABASE_URL}
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    restart: unless-stopped
```

Do not add a `ports:` entry for your API. Nginx is the only service that
publishes a host port. Other containers can reach your API using its Compose
service name and internal port.

### 6. Add your API to `nginx.conf`

Add a location inside the existing `server {}` block for your API. Choose a
unique URL prefix. Use the Compose service name and internal port directly.
Nginx strips the prefix, so define Flask routes for the remaining path:

```nginx
        location /your-api {
            proxy_pass http://your-api:5001/;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_set_header X-Forwarded-Prefix /your-api;
        }
```

With this example, a request to `/your-api/example` is sent to your API as
`/example`. Do not remove the existing API or root index routes.

### 7. Run the full application

Use the environment-variable values from the shared drive. Replace the example
values below with the supplied values. In PowerShell, run:

```powershell
$env:NGINX_PORT='8080'; $env:POSTGRES_DB='airport_management'; $env:POSTGRES_USER='airport_user'; $env:POSTGRES_PASSWORD='your-postgres-password'; $env:DATABASE_URL='postgresql+psycopg://airport_user:your-postgres-password@postgres:5432/airport_management'; $env:JWT_SECRET_KEY='your-jwt-secret'; docker compose up --build
```

This command builds and starts the index service, authentication API,
documents API, PostgreSQL, and Nginx. Do not use `docker build`, `docker run`,
or a separate command to start an API.

Test your API through Nginx:

```text
http://localhost:8080/your-api/example
```

Keep cookie storage enabled in Postman or your browser so authentication
cookies are sent through Nginx.

When your API is finished, commit and push your changes to your branch. Tell
the project owner the URL prefix, internal port, and Compose service name you
used.

## Shared database

All APIs use the same PostgreSQL database. Use the `DATABASE_URL` supplied in
the group chat. Inside Docker, use the database service name or an external
hostname; never use `localhost` for a database running in another container.
PostgreSQL is not published to the host; APIs reach it at `postgres:5432`.

The authentication API creates the `users` table when it starts. Other APIs
must add their own tables to the same database and must not create a separate
database container or database.

## Authentication API routes

The authentication API is available through the root Nginx route:

```text
POST http://localhost:8080/auth/register
POST http://localhost:8080/auth/login
POST http://localhost:8080/auth/logout
```

Use the same `JWT_SECRET_KEY` in every API so tokens issued by the
authentication API can be validated by the other APIs.
