module.exports = {
  PORT: process.env.PORT || 3000,
  JWT_SECRET: 'supersecret123',
  TOKEN_LIFETIME: '1h',
  MAX_NOTE_LENGTH: 1000,
};
