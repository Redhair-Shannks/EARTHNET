const crypto = require('crypto');
const fs = require('fs');
const express = require('express');
const multer = require('multer');

const ctrl = require('../controllers/documentsController');
const { protect } = require('../middleware/auth');
const { authorize } = require('../middleware/rbac');

const router = express.Router();

const MAX_UPLOAD_MB = parseInt(process.env.MAX_UPLOAD_MB, 10) || 25;

const storage = multer.diskStorage({
  destination: (req, file, cb) => {
    fs.promises.mkdir(ctrl.TMP_DIR, { recursive: true }).then(() => cb(null, ctrl.TMP_DIR), cb);
  },
  // Random name: the user's file name never touches the file system.
  filename: (req, file, cb) => cb(null, `${Date.now()}-${crypto.randomBytes(12).toString('hex')}`),
});

const uploadSingle = (req, res, next) => {
  multer({ storage, limits: { fileSize: MAX_UPLOAD_MB * 1024 * 1024, files: 1 } }).single('file')(req, res, (err) => {
    if (!err) return next();
    const status = err.code === 'LIMIT_FILE_SIZE' ? 413 : 400;
    const message = err.code === 'LIMIT_FILE_SIZE' ? `File is larger than ${MAX_UPLOAD_MB} MB` : err.message;
    return res.status(status).json({ success: false, message });
  });
};

router.use(protect, authorize('super_admin', 'regional_officer', 'industry'));

router.get('/', ctrl.list);
router.post('/', uploadSingle, ctrl.upload);
router.get('/:id', ctrl.getOne);
router.get('/:id/file', ctrl.download);
router.put('/:id', uploadSingle, ctrl.replaceVersion);
router.post('/:id/reprocess', ctrl.reprocess);
router.delete('/:id', ctrl.remove);

module.exports = router;
