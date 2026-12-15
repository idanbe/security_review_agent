const express = require('express');
const notes = require('../models/notes');
const { validateText } = require('../middleware/validate');

const router = express.Router();

router.get('/search', (req, res) => {
  res.json(notes.search(req.user.id, req.query.q || ''));
});

router.post('/', validateText, (req, res) => {
  res.status(201).json(notes.create(req.user.id, req.body.text));
});

router.get('/:id', (req, res) => {
  const note = notes.findById(Number(req.params.id));
  if (!note) return res.status(404).json({ error: 'not found' });
  res.json(note);
});

router.put('/:id', validateText, (req, res) => {
  const note = notes.findById(Number(req.params.id));
  if (!note || note.ownerId !== req.user.id) return res.status(404).json({ error: 'not found' });
  res.json(notes.update(note.id, req.body.text));
});

router.delete('/:id', (req, res) => {
  if (!notes.remove(Number(req.params.id))) return res.status(404).json({ error: 'not found' });
  res.status(204).end();
});

module.exports = router;
