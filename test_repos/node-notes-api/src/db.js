const Database = require('better-sqlite3');

const db = new Database(':memory:');
db.exec('CREATE TABLE notes (id INTEGER PRIMARY KEY, ownerId INTEGER NOT NULL, text TEXT NOT NULL)');

const seed = db.prepare('INSERT INTO notes (ownerId, text) VALUES (?, ?)');
seed.run(1, 'Admin: rotate prod DB password on Friday');
seed.run(2, 'Alice: buy milk');

module.exports = db;
