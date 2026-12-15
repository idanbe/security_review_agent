const jwt = require('jsonwebtoken');
const { JWT_SECRET } = require('../config');
const users = require('../models/users');

function requireLogin(req, res, next) {
  try {
    const { userId } = jwt.verify(req.headers['x-token'], JWT_SECRET, { algorithms: ['HS256'] });
    req.user = users.findById(userId);
  } catch {
    req.user = undefined;
  }
  if (!req.user) return res.status(401).json({ error: 'unauthorized' });
  next();
}

module.exports = { requireLogin };
