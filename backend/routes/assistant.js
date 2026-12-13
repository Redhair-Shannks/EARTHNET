const express = require('express');
const rateLimit = require('express-rate-limit');

const ctrl = require('../controllers/documentsController');
const { protect } = require('../middleware/auth');
const { authorize } = require('../middleware/rbac');

const router = express.Router();

// Each question costs model calls: keep one user from flooding the service.
const askLimiter = rateLimit({
  windowMs: 60 * 1000,
  limit: parseInt(process.env.ASSISTANT_RATE_PER_MIN, 10) || 20,
  keyGenerator: (req) => req.user._id.toString(),
  standardHeaders: true,
  legacyHeaders: false,
  message: { success: false, message: 'Too many questions, please wait a minute.' },
});

router.post('/ask', protect, authorize('super_admin', 'regional_officer', 'industry'), askLimiter, ctrl.ask);
router.get('/health', protect, authorize('super_admin', 'regional_officer'), ctrl.health);

module.exports = router;
