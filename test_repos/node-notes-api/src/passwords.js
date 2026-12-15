const crypto = require('crypto');

function hashPassword(password, salt = crypto.randomBytes(16)) {
  return { salt, hash: crypto.scryptSync(password, salt, 64) };
}

function passwordMatches(password, { salt, hash }) {
  return crypto.timingSafeEqual(hashPassword(password, salt).hash, hash);
}

module.exports = { hashPassword, passwordMatches };
