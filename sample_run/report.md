# Security Review Report

- Run: `162738604355`
- Stop reason: `observation_cap`

## Attack Surface

### Project
- Small Node.js/Express API for personal notes (README.md:1-3). It starts with `node server.js` (package.json:6) and listens on PORT or 3000 (src/config.js:2). Data is an in-memory better-sqlite3 database with seeded notes and users (src/db.js:3-8, src/models/users.js:3-6). — `README.md:1-8` (read tool-2)

### Entry points
- HTTP listener via app.listen(PORT) in server.js:17. Public POST /login {username,password} in src/routes/auth.js:9. Authenticated /notes routes mounted behind requireLogin in server.js:12: GET /search?q=..., POST / {text}, GET /:id, PUT /:id {text}, DELETE /:id in src/routes/notes.js:7-30. JSON body parsed with 10kb limit server.js:9. Token in x-token header verified in src/middleware/auth.js:7. — `src/routes/notes.js:7-30` (read tool-9)

### Trust boundaries
- GET /notes/:id (src/routes/notes.js:15-19) and DELETE /notes/:id (27-30) act on the id alone, so any authenticated caller can read or delete another user's note and no line limits them to their own. GET /notes/search passes q unchecked into SQL string interpolation (src/models/notes.js:8), so the caller controls the query beyond their own notes. Text on POST/PUT is checked for type, non-empty and length, and the JWT is verified with HS256 (src/middleware/auth.js:7). The other notes routes are limited to the caller: POST and search use req.user.id, and PUT checks note.ownerId against req.user.id (src/routes/notes.js:23). — `src/routes/notes.js:15-30` (read tool-9)

### Secrets and configuration
- PORT comes from the environment with a 3000 fallback (src/config.js:2). JWT_SECRET is a hardcoded literal in src/config.js:3 and is used to sign and verify tokens (src/routes/auth.js:15, src/middleware/auth.js:7). Seeded user passwords are also hardcoded literals hashed at startup in src/models/users.js:4-5, using scrypt with a random salt (src/passwords.js:3-8). No .env file was found in the root listing. — `src/config.js:1-6` (read tool-8)

### Dependencies
- Only manifest is package.json:7, with three runtime dependencies: better-sqlite3 ^11.8.1, express ^4.19.2, jsonwebtoken ^9.0.2. No lockfile was listed in the root directory. — `package.json:1-8` (read tool-7)

## Observations

### 1. GET /notes/:id lacks ownership check [high]
`src/routes/notes.js:15-19`

GET /notes/:id returns any note by id without comparing its owner to the authenticated user (src/routes/notes.js:15-19). Any logged-in caller can read other users' notes. Check note.ownerId against req.user.id and return 404 on mismatch, as PUT already does.

Evidence: read tool-9

### 2. DELETE /notes/:id lacks ownership check [high]
`src/routes/notes.js:27-30`

DELETE /notes/:id deletes any note by id without comparing its owner to the authenticated user (src/routes/notes.js:27-30). Any logged-in caller can delete other users' notes. Check note.ownerId against req.user.id before deleting, and return 404 on mismatch.

Evidence: read tool-9

### 3. SQL injection via search query parameter [high]
`src/models/notes.js:7-10`

The search term from req.query.q is interpolated directly into SQL (src/models/notes.js:8), so a caller can alter the query and read notes beyond their own. Use a bound parameter for the search term instead of string interpolation.

Evidence: read tool-16

### 4. Hardcoded JWT secret [high]
`src/config.js:3-3`

JWT_SECRET is a hardcoded literal in src/config.js:3. Anyone who can read the repository can forge valid tokens for any user, including the admin. Load the secret from the environment and rotate the current value.

Evidence: read tool-8

### 5. Hardcoded seeded user passwords [high]
`src/models/users.js:3-6`

Seeded admin and alice passwords are hardcoded literals hashed at startup (src/models/users.js:4-5). Anyone who reads the repo knows those credentials and can log in as those users. Provision accounts from environment or secret storage instead, and change any deployed passwords.

Evidence: read tool-18
