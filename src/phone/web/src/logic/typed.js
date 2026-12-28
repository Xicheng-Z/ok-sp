/** What people really type: with http:// in front, the port behind, or the full stops of a Chinese keyboard. */
export const cleanAddress = typed => typed.trim().replace(/[。．，,]/g, '.').replace(/^https?:\/\//i, '').replace(/[:/].*$/, '').replace(/\s/g, '');
export const cleanCode = typed => typed.normalize('NFKC').replace(/\D/g, '');
