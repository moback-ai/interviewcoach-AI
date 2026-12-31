/** User-facing copy when a PDF is empty or unreadable by PyPDF2 (legacy error text). */
export const EMPTY_UPLOAD_READABLE_MESSAGE =
  'This file looks empty. Upload a valid resume.';

export const CORRUPT_UPLOAD_READABLE_MESSAGE =
  'This file is corrupted or unreadable. Try another file.';

export function mapEmptyUploadFileError(message) {
  if (typeof message !== 'string') return message;
  if (/cannot read an empty file/i.test(message)) {
    return EMPTY_UPLOAD_READABLE_MESSAGE;
  }
  if (/eof marker not found|pdfreaderror|invalid pdf|corrupted? or unreadable/i.test(message)) {
    return CORRUPT_UPLOAD_READABLE_MESSAGE;
  }
  return message;
}
