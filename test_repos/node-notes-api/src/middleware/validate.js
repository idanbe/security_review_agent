const { MAX_NOTE_LENGTH } = require('../config');

function validateText(req, res, next) {
  const { text } = req.body;
  if (typeof text !== 'string' || !text.trim() || text.length > MAX_NOTE_LENGTH) {
    return res.status(400).json({ error: 'invalid text' });
  }
  next();
}

module.exports = { validateText };
