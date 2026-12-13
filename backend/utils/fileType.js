/**
 * Detect a file's real type from its first bytes, never from its extension.
 */
const HEIC_BRANDS = new Set(['heic', 'heix', 'hevc', 'hevx', 'heim', 'heis', 'mif1', 'msf1']);

const FILE_TYPES = {
  pdf: { ext: '.pdf', mime: 'application/pdf' },
  docx: { ext: '.docx', mime: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' },
  jpeg: { ext: '.jpg', mime: 'image/jpeg' },
  png: { ext: '.png', mime: 'image/png' },
  tiff: { ext: '.tiff', mime: 'image/tiff' },
  heic: { ext: '.heic', mime: 'image/heic' },
};

const sniffFileType = (buffer) => {
  if (!buffer || buffer.length < 8) return null;
  const head = buffer.subarray(0, 1024);
  if (head.includes(Buffer.from('%PDF'))) return 'pdf';
  if (head.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))) return 'png';
  if (head[0] === 0xff && head[1] === 0xd8 && head[2] === 0xff) return 'jpeg';
  const first4 = head.subarray(0, 4).toString('latin1');
  if (first4 === 'II*\0' || first4 === 'MM\0*') return 'tiff';
  if (head.subarray(4, 8).toString('latin1') === 'ftyp' && HEIC_BRANDS.has(head.subarray(8, 12).toString('latin1'))) {
    return 'heic';
  }
  // DOCX is a zip whose entries include word/document.xml (names are stored uncompressed).
  if (first4 === 'PK\u0003\u0004' && buffer.includes(Buffer.from('word/document.xml'))) return 'docx';
  return null;
};

module.exports = { sniffFileType, FILE_TYPES };
