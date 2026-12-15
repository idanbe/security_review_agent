const express = require('express');
const jwt = require('jsonwebtoken');
const { JWT_SECRET, TOKEN_LIFETIME } = require('../config');
const users = require('../models/users');
const { passwordMatches } = require('../passwords');

const router = express.Router();

router.post('/login', (req, res) => {
  const { username, password } = req.body;
  const user = users.findByName(username);
  if (!user || !passwordMatches(String(password), user.passwordHash)) {
    return res.status(401).json({ error: 'bad credentials' });
  }
  res.json({ token: jwt.sign({ userId: user.id }, JWT_SECRET, { expiresIn: TOKEN_LIFETIME }) });
});

module.exports = router;
