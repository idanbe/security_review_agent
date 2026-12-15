const express = require('express');
const { PORT } = require('./src/config');
const authRoutes = require('./src/routes/auth');
const notesRoutes = require('./src/routes/notes');
const { requireLogin } = require('./src/middleware/auth');
const { notFound, handleError } = require('./src/middleware/errors');

const app = express();
app.use(express.json({ limit: '10kb' }));

app.use('/', authRoutes);
app.use('/notes', requireLogin, notesRoutes);

app.use(notFound);
app.use(handleError);

app.listen(PORT, () => console.log(`notes api on :${PORT}`));
