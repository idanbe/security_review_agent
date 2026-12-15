const db = require('../db');

function findById(id) {
  return db.prepare('SELECT id, ownerId, text FROM notes WHERE id = ?').get(id);
}

function search(ownerId, term) {
  const sql = `SELECT id, text FROM notes WHERE ownerId = ${ownerId} AND text LIKE '%${term}%'`;
  return db.prepare(sql).all();
}

function create(ownerId, text) {
  const result = db.prepare('INSERT INTO notes (ownerId, text) VALUES (?, ?)').run(ownerId, text);
  return findById(result.lastInsertRowid);
}

function update(id, text) {
  db.prepare('UPDATE notes SET text = ? WHERE id = ?').run(text, id);
  return findById(id);
}

function remove(id) {
  return db.prepare('DELETE FROM notes WHERE id = ?').run(id).changes > 0;
}

module.exports = { findById, search, create, update, remove };
