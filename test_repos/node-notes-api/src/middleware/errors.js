function notFound(req, res) {
  res.status(404).json({ error: 'not found' });
}

function handleError(err, req, res, next) {
  console.error(err.message);
  res.status(err.status || 500).json({ error: 'request failed' });
}

module.exports = { notFound, handleError };
