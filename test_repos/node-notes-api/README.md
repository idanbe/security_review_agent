# node-notes-api

Small Express API for personal notes.

```bash
npm install
npm start
```

- `POST /login` `{username, password}` -> `{token}`, valid for 1 hour

All `/notes` routes need the token in the `x-token` header:

- `GET /notes/search?q=...` search your notes
- `POST /notes` `{text}`
- `GET /notes/:id`
- `PUT /notes/:id` `{text}`
- `DELETE /notes/:id`

## Layout

- `server.js` starts the app
- `src/routes` HTTP routes
- `src/middleware` login check, input validation, errors
- `src/models` users and notes
