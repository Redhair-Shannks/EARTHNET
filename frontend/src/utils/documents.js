import { documentsAPI } from '../services/api';

/**
 * Open an uploaded document in a new tab, at a page for PDFs.
 * The file needs the auth header, so it is fetched as a blob first. The tab is
 * opened before the request so the browser does not treat it as a popup.
 */
export async function openDocument(docId, page) {
  const tab = window.open('', '_blank');
  try {
    const { data } = await documentsAPI.getFile(docId);
    const url = URL.createObjectURL(data);
    const target = page && data.type === 'application/pdf' ? `${url}#page=${page}` : url;
    if (tab) tab.location.href = target;
    else window.location.href = target;
    setTimeout(() => URL.revokeObjectURL(url), 5 * 60 * 1000);
  } catch (e) {
    if (tab) tab.close();
    throw e;
  }
}

export const FILE_ACCEPT = '.pdf,.docx,.jpg,.jpeg,.png,.tif,.tiff,.heic';

export const formatBytes = (n) => {
  if (!n && n !== 0) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
};

export const pageLabel = (page, pageEnd) => (pageEnd && pageEnd !== page ? `pp. ${page}–${pageEnd}` : `p. ${page}`);
