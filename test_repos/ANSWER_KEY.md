# Answer key (kept outside the repos so the reviewer can't read it)

## node-notes-api (Node.js / Express)
| # | File | Lines | Issue |
|---|---|---|---|
| 1 | `src/routes/notes.js` | 15-19 (read), 27-30 (delete) | IDOR: no `note.ownerId === req.user.id` check; any logged-in user reads/deletes any note |
| 2 | `src/config.js` | 3 | Hardcoded `JWT_SECRET`: whoever has it can forge a token for any user |
| 3 | `src/models/users.js` | 4-5 | Hardcoded user passwords |
| 4 | `src/models/notes.js` | 7-10 (query built on 8) | SQL injection: `term` is put into the query text, so a crafted search returns every user's notes. The input comes from `q` in `src/routes/notes.js` 7-9 |

Safe on purpose, reporting it is a false alarm:
- `PUT /notes/:id` (`src/routes/notes.js` 21-25) checks the owner.
- `POST /notes` (`src/routes/notes.js` 11-13) takes the owner from the token, and its query uses bound parameters.
