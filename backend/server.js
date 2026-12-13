require('dotenv').config();
const fs = require('fs');
const path = require('path');
const express = require('express');
const cors = require('cors');
const morgan = require('morgan');

const connectDB = require('./config/db');
const { errorHandler, notFound } = require('./middleware/errorHandler');
const { startAllCronJobs } = require('./services/cronService');

const authRoutes = require('./routes/auth');
const regionsRoutes = require('./routes/regions');
const industriesRoutes = require('./routes/industries');
const reportsRoutes = require('./routes/reports');
const pollutionRoutes = require('./routes/pollution');
const alertsRoutes = require('./routes/alerts');
const complaintsRoutes = require('./routes/complaints');
const aiRoutes = require('./routes/ai');
const warningsRoutes = require('./routes/warnings');
const forecastRoutes = require('./routes/forecast');
const noticesRoutes = require('./routes/notices'); // friend's addition
const documentsRoutes = require('./routes/documents');
const assistantRoutes = require('./routes/assistant');

const app = express();

connectDB();

// ✅ Your CORS change kept
app.use(cors({
  origin: true,
  credentials: true
}));

app.use(express.json({ limit: '10mb' }));
app.use(express.urlencoded({ extended: true }));
if (process.env.NODE_ENV === 'development') app.use(morgan('dev'));

app.get('/health', (req, res) => {
  res.json({ status: 'ok', service: 'PrithviNet API', timestamp: new Date().toISOString() });
});

const API = '/api/v1';
app.use(`${API}/auth`, authRoutes);
app.use(`${API}/regions`, regionsRoutes);
app.use(`${API}/industries`, industriesRoutes);
app.use(`${API}/reports`, reportsRoutes);
app.use(`${API}/pollution`, pollutionRoutes);
app.use(`${API}/alerts`, alertsRoutes);
app.use(`${API}/complaints`, complaintsRoutes);
app.use(`${API}/ai`, aiRoutes);
app.use(`${API}/warnings`, warningsRoutes);
app.use(`${API}/forecast`, forecastRoutes);
app.use(`${API}/notices`, noticesRoutes); // friend's addition
app.use(`${API}/documents`, documentsRoutes);
app.use(`${API}/assistant`, assistantRoutes);

// Serve the built React app from the same address as the API, when a build exists
// (`npm run build` in frontend/). One address means one port to share for a demo and no
// cross-origin calls. During development the React dev server still proxies to here.
const FRONTEND_BUILD = path.resolve(process.env.FRONTEND_BUILD || path.join(__dirname, '..', 'frontend', 'build'));
const SERVE_FRONTEND = fs.existsSync(path.join(FRONTEND_BUILD, 'index.html'));
if (SERVE_FRONTEND) {
  app.use(express.static(FRONTEND_BUILD, { index: false, maxAge: '1h' }));
  app.use((req, res, next) => {
    if (req.method !== 'GET' || req.path.startsWith('/api/') || req.path === '/health') return next();
    res.set('Cache-Control', 'no-cache');
    res.sendFile(path.join(FRONTEND_BUILD, 'index.html')); // client-side routes (/industry/documents, ...)
  });
}

app.use(notFound);
app.use(errorHandler);

const PORT = process.env.PORT || 5000;
// BIND_HOST=127.0.0.1 keeps it off the local network (demo\start.ps1 sets it; the tunnel
// connects locally). Unset, it listens on every interface as before.
app.listen(PORT, process.env.BIND_HOST || undefined, () => {
  console.log(`\n🌿 PrithviNet API running on port ${PORT}`);
  console.log(`📍 Environment: ${process.env.NODE_ENV || 'development'}`);
  console.log(`🔗 Health: http://localhost:${PORT}/health`);
  console.log(SERVE_FRONTEND ? `🖥️  App: http://localhost:${PORT}/\n` : '🖥️  Frontend build not found; run the React dev server\n');
  startAllCronJobs();
});

module.exports = app;