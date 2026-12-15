const { hashPassword } = require('../passwords');

const users = [
  { id: 1, username: 'admin', passwordHash: hashPassword('admin123') },
  { id: 2, username: 'alice', passwordHash: hashPassword('password') },
];

const findByName = (username) => users.find((user) => user.username === username);
const findById = (id) => users.find((user) => user.id === id);

module.exports = { findByName, findById };
