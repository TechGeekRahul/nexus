# ADR 0007: Login and the workspace pages

v1 is one deployment and one organization. Sign-in is an email and a scrypt password on `login_accounts`, not a GitHub OAuth flow. Startup creates that administrator when `NEXUS_ADMIN_EMAIL` and `NEXUS_ADMIN_PASSWORD` are set and the email is new. `NEXUS_ADMIN_PRINCIPALS` is the ACL stored on the row, for example `github:repo:owner/name`.

The session cookie is httpOnly and signed with `NEXUS_SESSION_SECRET`. It names the person. Every request loads the account and uses the principals from that row. A browser post whose `Origin` is not `NEXUS_WEB_ORIGIN` is rejected. The web app calls the API with credentials so the cookie is sent. On a local deployment the page is `http://localhost:3000` and the API is `http://localhost:8000`.

`POST /ask`, `GET /decisions`, and `GET /actions` require the cookie. Decisions and answers are filtered by those principals inside the query. Pending actions belong to the account's organization. Approve and reject send only `{ "approved": true|false }`. The post uses the body already stored on the action. A client-supplied replacement is rejected. If the GitHub token is missing, the action stays `pending_approval`.

Databases that already applied `0002_schema` get the table from `0003_login`. A new database creates it with the other tables in `0002_schema`, and `0003_login` does nothing when the table is already there.
